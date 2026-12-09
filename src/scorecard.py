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


# The non-n/m values of one per-year metric over the window.
def window_values(metric_set, key):
    return [m.value for m in metric_set.series(key) if m.value is not None]


PCT = "{:.1f}%"


# ---------------------------------------------------------------------------
# Pillars
# ---------------------------------------------------------------------------


# Growth: revenue and net profit CAGR over the window (percent).
# When the window starts in an abnormal year the 3-year CAGRs are used, because
# a 5-year CAGR from a COVID trough flatters every company that had one.
def growth_pillar(metric_set, settings, weight, window=5, abnormal_base=False):
    years = 3 if abnormal_base else window
    items = []
    for key, name in ((f"revenue_cagr_{years}y", f"Revenue CAGR {years}y"),
                      (f"profit_cagr_{years}y", f"Net profit CAGR {years}y")):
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
        notes.append(f"3-year CAGRs used: the {window}-year window starts in an "
                     "abnormal year (growth_base_year_is_normal warned)")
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


# Reverse-DCF realism: the price held against what the company has actually
# done, over the long run (the full-file revenue CAGR). The average of:
#   * growth: implied 10-year average growth - long-run CAGR, in points;
#     a price no growth in range reaches scores `unreachable_above`, one the
#     bottom of the range already exceeds scores `unreachable_below`;
#   * runway: years needed at the long-run pace / years the company has
#     actually sustained it (the file's span); no runway scores `no_runway`.
def reverse_dcf_realism(metric_set, valuation, settings):
    subs = []
    record = metric_set.get("revenue_cagr_full")
    if record is None or record.value is None:
        return ScoredItem(key="reverse_dcf", name="Reverse-DCF realism",
                          basis="dropped: no long-run revenue CAGR to compare "
                                "the price with")
    pace = record.value
    span = record.inputs.get("years_elapsed") or 0.0

    # Growth sub-score
    if valuation.implied_average_growth is not None:
        implied = valuation.implied_average_growth * 100.0
        gap = implied - pace
        sub = scored("implied_growth_gap", "Implied growth vs achieved", gap,
                     settings["implied_growth_gap"], "{:+.1f} pts", "{:+.1f}")
        sub.basis = (f"the price needs {implied:.1f}% a year for 10 years; the "
                     f"company managed {pace:.1f}% over {record.period}: "
                     + sub.basis)
        subs.append(sub)
    elif valuation.implied_growth_outside in ("above", "below"):
        side = valuation.implied_growth_outside
        score = settings["unreachable_above" if side == "above"
                         else "unreachable_below"]
        subs.append(ScoredItem(
            key="implied_growth_gap", name="Implied growth vs achieved",
            display=f"out of range ({side})", score=float(score),
            basis=(f"no growth rate in range explains the price ({side} the "
                   f"range): {valuation.implied_growth_note} -> {score}")))
    else:
        subs.append(ScoredItem(key="implied_growth_gap",
                               name="Implied growth vs achieved",
                               basis=f"dropped: {valuation.implied_growth_note}"))

    # Runway sub-score
    runway = next((r for r in valuation.runways
                   if r.label.startswith("long-run")), None)
    if runway is None:
        subs.append(ScoredItem(key="runway_ratio", name="Runway needed vs achieved",
                               basis="dropped: no long-run runway computed"))
    elif runway.years is None:
        score = settings["no_runway"]
        subs.append(ScoredItem(
            key="runway_ratio", name="Runway needed vs achieved",
            display="no runway reaches the price", score=float(score),
            basis=(f"no number of years at {runway.growth:.1%} reaches the "
                   f"price (value tops out near {runway.ceiling:,.0f} a share)"
                   f" -> {score}")))
    elif span <= 0:
        subs.append(ScoredItem(key="runway_ratio", name="Runway needed vs achieved",
                               basis="dropped: the file's span is unknown"))
    else:
        ratio = runway.years / span
        sub = scored("runway_ratio", "Runway needed vs achieved", ratio,
                     settings["runway_ratio"], "{:.2f}x", "{:.1f}")
        sub.basis = (f"the price needs {runway.years:.1f} years at "
                     f"{runway.growth:.1%}; the company sustained it for "
                     f"{span:.1f} ({record.period}): ratio " + sub.basis)
        subs.append(sub)

    score = mean_score(subs)
    return ScoredItem(
        key="reverse_dcf", name="Reverse-DCF realism",
        score=score, display="-" if score is None else f"{score:.1f}",
        basis=("average of the sub-scores present" if score is not None
               else "dropped: neither sub-score could be computed"),
        sub_items=subs)


# Valuation: the four signals agreed in NOTES.md, each scored and shown with
# its share of the pillar. A missing signal drops out of the average.
#   1. DCF gap = fair value / price - 1 (for L&T, the sum of the parts)
#   2. reverse-DCF realism (above)
#   3. P/E / own window-average P/E - 1
#   4. P/E / peer median P/E - 1
def valuation_pillar(metric_set, valuation, settings, weight, upside=None,
                     upside_source=""):
    items = []
    item = scored("dcf_gap", "DCF gap (upside to base fair value)", upside,
                  settings["dcf_gap"], "{:+.0%}",
                  missing="no base-case fair value or no price")
    if upside is not None and upside_source:
        item.basis += f" ({upside_source})"
    items.append(item)

    items.append(reverse_dcf_realism(metric_set, valuation, settings))

    own_pe = metric_set.get("pe")
    history = window_values(metric_set, "historical_pe")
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
        item.basis = (f"P/E {own_pe.value:.1f}x against a {len(history)}-year "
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
        item.basis = (f"P/E {peers.own_pe:.1f}x against a median of "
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


# The verdict, PLAN 5.3, checked in this order:
#   any high-severity flag, or overall < avoid_below      -> Avoid / Sell
#   overall >= buy_at_least and upside >= min_upside      -> Buy
#   anything else                                        -> Hold
# Returns (verdict, rule that fired, reason).
def decide_verdict(overall, upside, flags, settings):
    high = [f for f in flags if f.triggered and f.severity == "high"]
    if high:
        return ("Avoid / Sell", "high-severity red flag",
                "High-severity red flag: " + "; ".join(
                    f"{f.name} - {f.reason}" for f in high))
    if overall is None:
        return ("Hold", "no score",
                "No pillar could be scored, so no score-based verdict; Hold by "
                "default until the data is fixed")
    if overall < settings["avoid_below"]:
        return ("Avoid / Sell", f"overall < {settings['avoid_below']:g}",
                f"Overall score {overall:.2f} is below "
                f"{settings['avoid_below']:g}")
    upside_text = "unknown" if upside is None else f"{upside:+.0%}"
    if overall >= settings["buy_at_least"]:
        if upside is not None and upside >= settings["min_upside"]:
            return ("Buy", f"overall >= {settings['buy_at_least']:g} and "
                           f"upside >= {settings['min_upside']:.0%}",
                    f"Overall score {overall:.2f} with {upside_text} upside to "
                    "base fair value")
        return ("Hold", f"overall >= {settings['buy_at_least']:g} but upside < "
                        f"{settings['min_upside']:.0%}",
                f"Overall score {overall:.2f} is Buy territory, but upside to "
                f"base fair value is {upside_text}, short of the "
                f"{settings['min_upside']:.0%} a Buy needs")
    return ("Hold", f"{settings['avoid_below']:g} <= overall < "
                    f"{settings['buy_at_least']:g}",
            f"Overall score {overall:.2f}, between {settings['avoid_below']:g} "
            f"and {settings['buy_at_least']:g}, with no high-severity flag")


# Builds the whole scorecard for one company.
#
# `upside` overrides the valuation's own upside_to_base() - used for L&T, whose
# headline fair value is the sum of the parts - and `upside_source` says where
# it came from. `abnormal_base` is True when the growth_base_year_is_normal
# check warned.
def build_scorecard(metric_set, valuation, assumptions, abnormal_base=False,
                    upside=None, upside_source=None, computed_on=None):
    card = assumptions["scorecard"]
    weights = card["weights"]
    window = assumptions["data"]["window_years"]

    if upside is None:
        upside = valuation.upside_to_base()
        upside_source = "consolidated DCF, base case"

    flags = rules.evaluate_all(metric_set, valuation, assumptions, abnormal_base)
    pillars = [
        growth_pillar(metric_set, card["growth"], weights["growth"], window,
                      abnormal_base),
        quality_pillar(metric_set, card["quality"], weights["quality"]),
        balance_sheet_pillar(metric_set, card["balance_sheet"],
                             weights["balance_sheet"]),
        valuation_pillar(metric_set, valuation, card["valuation"],
                         weights["valuation"], upside, upside_source),
        red_flag_pillar(flags, card["red_flags"], weights["red_flags"]),
    ]
    overall, weights_used = overall_score(pillars)
    verdict, rule, reason = decide_verdict(overall, upside, flags,
                                           card["verdict"])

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
        flags=flags,
        pillars=pillars,
        weights_used=weights_used,
        overall=overall,
        verdict=verdict,
        verdict_rule=rule,
        verdict_reason=reason,
        notes=notes,
    )
