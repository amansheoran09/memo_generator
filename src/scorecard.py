"""
Five-pillar scorecard and verdict (Step 5.2 and 5.3).

Every metric is scored 0-10 on fixed bands from config/assumptions.yaml, the
scores are averaged within each pillar, and the pillars are weighted into one
overall score. Every ScoredItem keeps the value, the band that scored it and
the reason, so each point of the result can be traced.

Missing data DROPS OUT. A metric or signal that cannot be computed is left out
of its pillar's average rather than scored zero, because missing data is not
evidence of a bad company. A pillar left with nothing drops out of the overall
score and the other weights are scaled back up to 100%.
"""

import datetime as dt
import statistics

from src import rules
from src.schema import Pillar, Scorecard, ScoredItem


# ---------------------------------------------------------------------------
# Bands
# ---------------------------------------------------------------------------


# Scores one value on a band spec from config:
#     {higher_is_better: true,  bands: [[15, 10], [10, 7], [5, 4]], otherwise: 1}
# reads as: value >= 15 -> 10, >= 10 -> 7, >= 5 -> 4, else 1. With
# higher_is_better false each threshold is a ceiling (value <= threshold).
# The first band that matches wins. `fmt` formats the value for the sentence.
# Returns (score, basis sentence).
def score_band(value, spec, fmt="{:.1f}"):
    higher = spec["higher_is_better"]
    shown = fmt.format(value)
    # Rounded so a computed ratio that lands exactly on a threshold (a premium
    # of 1.3 / 1.0 - 1) is not pushed across it by floating point error.
    exact = round(value, 9)
    for threshold, score in spec["bands"]:
        if (exact >= threshold) if higher else (exact <= threshold):
            word = "at least" if higher else "at most"
            return float(score), (f"{shown} is {word} {fmt.format(threshold)}"
                                  f" -> {score}")
    last = spec["bands"][-1][0]
    word = "below" if higher else "above"
    return float(spec["otherwise"]), (f"{shown} is {word} {fmt.format(last)} "
                                      f"-> {spec['otherwise']}")


# A scored item from a value, or a dropped one with the reason it is missing.
def scored(key, name, value, spec, display_fmt, band_fmt=None, missing=None):
    if value is None:
        return ScoredItem(key=key, name=name, basis=f"dropped: {missing}")
    score, basis = score_band(value, spec, band_fmt or display_fmt)
    return ScoredItem(key=key, name=name, value=value,
                      display=display_fmt.format(value), score=score,
                      basis=basis)


# The plain mean of the scores that are present, or None if none are.
def mean_score(items):
    scores = [item.score for item in items if item.score is not None]
    return statistics.fmean(scores) if scores else None


# The trailing P/E every P/E-based signal uses: excluding exceptional items
# (pe_clean), falling back to reported P/E for a metric set computed before
# the clean multiple existed. Returns the Metric or None.
def clean_pe(metric_set):
    return metric_set.get("pe_clean") or metric_set.get("pe")


# "P/E 48.1x excl. exceptionals (reported 35.2x)", or just "P/E 16.8x" when
# the two are the same.
def pe_text(metric_set):
    clean, reported = clean_pe(metric_set), metric_set.get("pe")
    if clean is None or clean.value is None:
        return "no P/E"
    if (reported is None or reported.value is None
            or abs(reported.value - clean.value) < 0.05):
        return f"P/E {clean.value:.1f}x"
    return (f"P/E {clean.value:.1f}x excl. exceptionals (reported "
            f"{reported.value:.1f}x)")


# The non-n/m values of one per-year metric over the window.
def window_values(metric_set, key):
    return [m.value for m in metric_set.series(key) if m.value is not None]


PCT = "{:.1f}%"


# ---------------------------------------------------------------------------
# Pillars
# ---------------------------------------------------------------------------


# Growth: revenue and net profit CAGR over the window (percent).
# When the window starts in an abnormal year the full-file CAGRs are used,
# because a 5-year CAGR from a COVID trough flatters every company that had one
# and the full file is the longest record that does not start there.
def growth_pillar(metric_set, settings, weight, window=5, abnormal_base=False):
    if abnormal_base:
        keys = (("revenue_cagr_full", "Revenue CAGR, full file"),
                ("profit_cagr_full", "Net profit CAGR, full file"))
    else:
        keys = ((f"revenue_cagr_{window}y", f"Revenue CAGR {window}y"),
                (f"profit_cagr_{window}y", f"Net profit CAGR {window}y"))
    items = []
    for key, name in keys:
        found = metric_set.get(key)
        value = found.value if found else None
        item = scored(key, name, value, settings["cagr"], PCT,
                      missing=(found.note if found and found.note
                               else "not computed"))
        if found and value is not None:
            item.name = f"{name} ({found.period})"
        items.append(item)
    notes = []
    if abnormal_base:
        notes.append(f"full-file CAGRs used: the {window}-year window starts "
                     "in an abnormal year (growth_base_year_is_normal warned)")
    return Pillar(key="growth", name="Growth", weight=weight,
                  score=mean_score(items), items=items, notes=notes)


# Quality: average ROE and ROCE over the window (percent), and EBITDA margin
# stability = population standard deviation of the margin over the window, in
# points. Stability needs at least 3 years to mean anything.
def quality_pillar(metric_set, settings, weight):
    items = []
    for key, name in (("roe", "ROE, window average"),
                      ("roce", "ROCE, window average")):
        values = window_values(metric_set, key)
        average = statistics.fmean(values) if values else None
        items.append(scored(f"{key}_average", name, average, settings[key], PCT,
                            missing=f"no {key.upper()} in any year"))

    margins = window_values(metric_set, "ebitda_margin")
    spread = statistics.pstdev(margins) if len(margins) >= 3 else None
    item = scored("margin_stability", "EBITDA margin stability (std dev)",
                  spread, settings["margin_stability"], "{:.2f} pts", "{:.1f}",
                  missing=f"only {len(margins)} years of EBITDA margin")
    if spread is not None:
        item.basis += (f" (margins {min(margins):.1f}%-{max(margins):.1f}% "
                       f"over {len(margins)} years)")
    items.append(item)

    notes = []
    roce = metric_set.series("roce")
    if roce and roce[-1].note and "overstated" in roce[-1].note:
        notes.append("ROCE is overstated in some years: minority interest is "
                     "not supplied for them")
    return Pillar(key="quality", name="Quality", weight=weight,
                  score=mean_score(items), items=items, notes=notes)


# Balance sheet: latest debt / equity, latest interest coverage (no interest
# cost scores `no_interest_score`), and average cash conversion over the window.
def balance_sheet_pillar(metric_set, settings, weight):
    items = []

    de = metric_set.series("debt_to_equity")
    latest_de = de[-1] if de else None
    item = scored("debt_to_equity", "Debt / equity, latest",
                  latest_de.value if latest_de else None,
                  settings["debt_to_equity"], "{:.2f}x", "{:.2f}",
                  missing="debt / equity is n/m")
    if latest_de and latest_de.value is not None:
        item.name = f"Debt / equity, {latest_de.period}"
    items.append(item)

    cover = metric_set.series("interest_coverage")
    latest_cover = cover[-1] if cover else None
    if (latest_cover is not None and latest_cover.value is None
            and latest_cover.inputs.get("interest") == 0):
        items.append(ScoredItem(
            key="interest_coverage", name=f"Interest coverage, {latest_cover.period}",
            display="no interest", score=float(settings["no_interest_score"]),
            basis=f"no interest cost, so cover is unbounded -> "
                  f"{settings['no_interest_score']}"))
    else:
        item = scored("interest_coverage", "Interest coverage, latest",
                      latest_cover.value if latest_cover else None,
                      settings["interest_coverage"], "{:.1f}x", "{:.1f}",
                      missing="interest coverage is n/m")
        if latest_cover and latest_cover.value is not None:
            item.name = f"Interest coverage, {latest_cover.period}"
        items.append(item)

    conversion = window_values(metric_set, "cash_conversion")
    items.append(scored("cash_conversion_average",
                        "Cash conversion, window average",
                        statistics.fmean(conversion) if conversion else None,
                        settings["cash_conversion"], "{:.2f}x", "{:.2f}",
                        missing="cash conversion is n/m in every year"))
    return Pillar(key="balance_sheet", name="Balance sheet", weight=weight,
                  score=mean_score(items), items=items)


# The growth rate today's P/E implies, from the value driver formula
#     P/E = (1 - g / ROE) / (r - g)
# solved for g:
#     g = (P/E x r - 1) / (P/E - 1 / ROE)
# All three inputs as fractions or multiples. It needs no cash-flow margin, so
# it does not inherit the DCF's assumptions. None when P/E is not above 1/ROE:
# at or below that multiple no growth rate explains the price (the company
# would have to retain more than all of its profit).
def value_driver_growth(pe, r, roe):
    if pe is None or r is None or not roe or roe <= 0:
        return None
    denominator = pe - 1.0 / roe
    if denominator <= 0:
        return None
    return (pe * r - 1.0) / denominator


# Implied growth signal: g_implied from value_driver_growth, using trailing
# P/E, the base-case cost of equity and the window-average ROE capped at
# `roe_cap` (the same cap as RONIC). Scored on
#     g_implied - full-file revenue CAGR   (percentage points)
# well below what the company has achieved is cheap, well above is dear.
def implied_growth_signal(metric_set, valuation, settings, roe_cap):
    key, name = "implied_growth", "Implied growth (value driver) vs achieved"
    pe = clean_pe(metric_set)
    base = valuation.base() if valuation else None
    roes = window_values(metric_set, "roe")
    record = metric_set.get("revenue_cagr_full")
    missing = None
    if pe is None or pe.value is None:
        missing = "no trailing P/E"
    elif base is None:
        missing = "no cost of equity"
    elif not roes:
        missing = "no ROE"
    elif record is None or record.value is None:
        missing = "no full-file revenue CAGR to compare with"
    if missing:
        return ScoredItem(key=key, name=name, basis=f"dropped: {missing}")

    average_roe = statistics.fmean(roes) / 100.0
    roe = min(average_roe, roe_cap)
    r = base.discount_rate
    g = value_driver_growth(pe.value, r, roe)
    capped = (f", capped at {roe_cap:.0%} from {average_roe:.1%}"
              if average_roe > roe_cap else "")
    inputs = (f"{pe_text(metric_set)}, r {r:.1%}, ROE {roe:.1%} "
              f"({len(roes)}-year average{capped})")
    if g is None:
        return ScoredItem(key=key, name=name,
                          basis=(f"dropped: P/E is not above 1/ROE "
                                 f"({1 / roe:.1f}x), so no growth rate "
                                 f"explains it ({inputs})"))
    gap = g * 100.0 - record.value
    item = scored(key, name, gap, settings["implied_growth_gap"],
                  "{:+.1f} pts", "{:+.1f}")
    item.display = f"g {g:.1%} ({gap:+.1f} pts)"
    item.extra = {"g_implied": g, "pe": pe.value, "cost_of_equity": r,
                  "roe_used": roe, "roe_window_average": average_roe,
                  "achieved_growth": record.value / 100.0,
                  "achieved_period": record.period}
    item.basis = (f"g_implied = (P/E x r - 1) / (P/E - 1/ROE) = {g:.1%} from "
                  f"{inputs}; achieved {record.value:.1f}% over "
                  f"{record.period}: gap " + item.basis)
    return item


# Valuation: the four signals agreed in NOTES.md, each scored and shown with
# its share of the pillar. A missing signal drops out of the average.
#   1. DCF gap = fair value / price - 1 (for L&T, the sum of the parts)
#   2. implied growth from the value driver formula vs achieved (above)
#   3. P/E / own window-average P/E - 1
#   4. P/E / peer median P/E - 1
def valuation_pillar(metric_set, valuation, settings, weight, upside=None,
                     upside_source="", roe_cap=0.25):
    items = []
    item = scored("dcf_gap", "DCF gap (upside to base fair value)", upside,
                  settings["dcf_gap"], "{:+.0%}",
                  missing="no base-case fair value or no price")
    if upside is not None and upside_source:
        item.basis += f" ({upside_source})"
    items.append(item)

    items.append(implied_growth_signal(metric_set, valuation, settings,
                                       roe_cap))

    own_pe = clean_pe(metric_set)
    history = window_values(metric_set, "historical_pe_clean"
                            if metric_set.series("historical_pe_clean")
                            else "historical_pe")
    own_premium = None
    missing = "no current P/E" if not own_pe or own_pe.value is None else \
        "no year-end P/E history"
    if own_pe and own_pe.value is not None and history:
        average = statistics.fmean(history)
        own_premium = own_pe.value / average - 1.0
    item = scored("pe_vs_own_history", "P/E vs own window average",
                  own_premium, settings["pe_premium"], "{:+.0%}",
                  missing=missing)
    if own_premium is not None:
        item.basis = (f"{pe_text(metric_set)} against a {len(history)}-year "
                      f"average of {average:.1f}x: " + item.basis)
    items.append(item)

    peers = valuation.peers
    peer_premium = peers.premium_to_peer_pe if peers else None
    item = scored("pe_vs_peers", "P/E vs peer median", peer_premium,
                  settings["pe_premium"], "{:+.0%}",
                  missing=("no peer median P/E (fewer than the minimum number "
                           "of peers with data)"))
    if peer_premium is not None:
        names = ", ".join(p.ticker for p in peers.peers if p.pe is not None)
        item.basis = (f"{pe_text(metric_set)} against a median of "
                      f"{peers.median_pe:.1f}x ({names}): " + item.basis)
    items.append(item)

    present = [i for i in items if i.score is not None]
    notes = [f"{len(present)} of 4 signals scored; each counts for 1/"
             f"{len(present)} of the pillar" if present
             else "no signal could be scored"]
    return Pillar(key="valuation", name="Valuation", weight=weight,
                  score=mean_score(items), items=items, notes=notes)


# Red flags: start at `start`, minus `per_high` for each high-severity flag and
# `per_medium` for each medium one, never below `floor`.
def red_flag_pillar(flags, settings, weight):
    items = []
    score = float(settings["start"])
    for flag in flags:
        if not flag.triggered:
            continue
        penalty = settings[f"per_{flag.severity}"]
        score -= penalty
        items.append(ScoredItem(key=flag.rule, name=flag.name,
                                display=flag.severity, score=-float(penalty),
                                basis=f"{flag.severity} flag -> -{penalty}: "
                                      f"{flag.reason}"))
    score = max(float(settings["floor"]), score)
    unchecked = [f.name for f in flags if f.status == "not_evaluated"]
    notes = [f"starts at {settings['start']}"]
    if unchecked:
        notes.append(f"not evaluated (no penalty, no credit): "
                     f"{', '.join(unchecked)}")
    return Pillar(key="red_flags", name="Red flags", weight=weight, score=score,
                  items=items, notes=notes)


# ---------------------------------------------------------------------------
# Overall and verdict
# ---------------------------------------------------------------------------


# Overall = sum(weight_i x pillar_i) / sum(weight_i) over the pillars that have
# a score. With every pillar present the denominator is 1 and this is PLAN's
# formula exactly; with one missing the others are scaled back up to 100%.
# Returns (overall, weights_used).
def overall_score(pillars):
    present = [p for p in pillars if p.score is not None]
    total = sum(p.weight for p in present)
    if not present or total == 0:
        return None, {}
    weights = {p.key: p.weight / total for p in present}
    return sum(weights[p.key] * p.score for p in present), weights


# The verdict. Replaces PLAN 5.3 (revised 9 Dec after the first run; see
# NOTES.md). Checked in this order, first match wins:
#   Avoid / Sell  overall < avoid_below
#                 or any high-severity flag
#                 or (valuation <= avoid_valuation_at_most
#                     and quality <= avoid_quality_at_most)
#   Buy           overall >= buy_overall_at_least
#                 and valuation >= buy_valuation_at_least
#   Hold          everything else
# `valuation` and `quality` are the two pillar scores (None if unscored, which
# can satisfy neither the Buy test nor the combined Avoid test). There is no
# DCF-upside gate: the DCF gap reaches the verdict only through the valuation
# pillar. Returns (verdict, rule that fired, reason).
def decide_verdict(overall, valuation, quality, flags, settings):
    if overall is None:
        return ("Hold", "no score",
                "No pillar could be scored, so no score-based verdict; Hold by "
                "default until the data is fixed")
    reasons = []
    if overall < settings["avoid_below"]:
        reasons.append((f"overall < {settings['avoid_below']:g}",
                        f"overall score {overall:.2f} is below "
                        f"{settings['avoid_below']:g}"))
    high = [f for f in flags if f.triggered and f.severity == "high"]
    if high:
        reasons.append(("high-severity red flag",
                        "high-severity red flag: " + "; ".join(
                            f"{f.name} - {f.reason}" for f in high)))
    if (valuation is not None and quality is not None
            and valuation <= settings["avoid_valuation_at_most"]
            and quality <= settings["avoid_quality_at_most"]):
        reasons.append((f"valuation <= {settings['avoid_valuation_at_most']:g} "
                        f"and quality <= {settings['avoid_quality_at_most']:g}",
                        f"valuation pillar {valuation:.1f} and quality pillar "
                        f"{quality:.1f}: expensive without the quality to "
                        "justify it"))
    if reasons:
        return ("Avoid / Sell", "; ".join(r for r, _ in reasons),
                "; ".join(text for _, text in reasons).capitalize())

    buy_overall = settings["buy_overall_at_least"]
    buy_value = settings["buy_valuation_at_least"]
    if overall >= buy_overall and valuation is not None and valuation >= buy_value:
        return ("Buy", f"overall >= {buy_overall:g} and valuation >= "
                       f"{buy_value:g}",
                f"Overall score {overall:.2f} with a valuation pillar of "
                f"{valuation:.1f}")

    # Hold: say which Buy test was missed, so the reader sees how close it was.
    missed = []
    if overall < buy_overall:
        missed.append(f"overall {overall:.2f} is below {buy_overall:g}")
    if valuation is None:
        missed.append("the valuation pillar could not be scored")
    elif valuation < buy_value:
        missed.append(f"valuation pillar {valuation:.1f} is below {buy_value:g}")
    return ("Hold", "neither Buy nor Avoid",
            f"Overall score {overall:.2f}, no Avoid test met; not a Buy "
            f"because {' and '.join(missed)}")


# Builds the whole scorecard for one company.
#
# `upside` overrides the valuation's own upside_to_base() - used for L&T, whose
# headline fair value is the sum of the parts - and `upside_source` says where
# it came from. `abnormal_base` is True when the growth_base_year_is_normal
# check warned.
#
# `fundamentals` is the metric set the quality, balance sheet and red-flag
# pillars read, when it is not the consolidated one: for L&T, the core
# (standalone, ex-investments) figures, because the consolidated debt and ROCE
# carry L&T Finance's lending book, which the sum of the parts already values
# at market. Growth and valuation always read the consolidated `metric_set`,
# since the share price is a price for the whole group.
def build_scorecard(metric_set, valuation, assumptions, abnormal_base=False,
                    upside=None, upside_source=None, computed_on=None,
                    fundamentals=None, fundamentals_label=None):
    card = assumptions["scorecard"]
    weights = card["weights"]
    window = assumptions["data"]["window_years"]
    base_set = fundamentals or metric_set

    if upside is None:
        upside = valuation.upside_to_base()
        upside_source = "consolidated DCF, base case"

    flags = rules.evaluate_all(base_set, valuation, assumptions, abnormal_base)
    pillars = [
        growth_pillar(metric_set, card["growth"], weights["growth"], window,
                      abnormal_base),
        quality_pillar(base_set, card["quality"], weights["quality"]),
        balance_sheet_pillar(base_set, card["balance_sheet"],
                             weights["balance_sheet"]),
        valuation_pillar(metric_set, valuation, card["valuation"],
                         weights["valuation"], upside, upside_source,
                         assumptions["valuation"]["ronic_cap"]),
        red_flag_pillar(flags, card["red_flags"], weights["red_flags"]),
    ]
    if fundamentals is not None:
        label = fundamentals_label or "separate fundamentals"
        for pillar in pillars:
            if pillar.key in ("quality", "balance_sheet", "red_flags"):
                pillar.notes.insert(0, f"scored on {label}")
    overall, weights_used = overall_score(pillars)
    scores = {p.key: p.score for p in pillars}
    verdict, rule, reason = decide_verdict(
        overall, scores["valuation"], scores["quality"], flags, card["verdict"])

    implied = next(i for i in pillars[3].items if i.key == "implied_growth")
    notes = []
    dropped = [p.name for p in pillars if p.score is None]
    if dropped:
        notes.append(f"No score for {', '.join(dropped)}; the other weights are "
                     "scaled up to 100%")

    return Scorecard(
        ticker=metric_set.ticker,
        company_name=metric_set.company_name,
        computed_on=computed_on or dt.date.today(),
        current_price=valuation.current_price,
        upside=upside,
        upside_source=upside_source or "",
        implied_growth=implied_growth_value(implied),
        pe_reported=(metric_set.get("pe").value if metric_set.get("pe")
                     else None),
        pe_clean=clean_pe(metric_set).value if clean_pe(metric_set) else None,
        flags=flags,
        pillars=pillars,
        weights_used=weights_used,
        overall=overall,
        verdict=verdict,
        verdict_rule=rule,
        verdict_reason=reason,
        notes=notes,
    )


# g_implied as a fraction, read back from the scored item's working, or None.
def implied_growth_value(item):
    return item.extra.get("g_implied") if item.extra else None
