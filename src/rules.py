"""
Red-flag rules: eight rules reading the metrics and the valuation, with
thresholds under `red_flags` in config/assumptions.yaml. Each returns a RedFlag
(triggered, clear or not evaluated), its severity, numbers and one sentence.

A rule with missing inputs is NOT EVALUATED, never clear: "could not check" is
not "checked and fine".
"""

import statistics

from src.schema import RedFlag


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# (period, value) pairs of one per-year metric, oldest first; n/m stays None.
def series(metric_set, key):
    return [(m.period, m.value) for m in metric_set.series(key)]


# ((period, value) `years` before the latest, (period, value) latest), or None
# if the series is too short.
def latest_and_earlier(pairs, years):
    if len(pairs) < years + 1:
        return None
    return pairs[-(years + 1)], pairs[-1]


def not_evaluated(rule, name, severity, why, numbers=None):
    return RedFlag(rule=rule, name=name, status="not_evaluated",
                   severity=severity, reason=f"Not evaluated: {why}.",
                   numbers=numbers or {})


def answer(rule, name, triggered, severity, reason, numbers):
    return RedFlag(rule=rule, name=name,
                   status="triggered" if triggered else "clear",
                   severity=severity, reason=reason, numbers=numbers)


# ---------------------------------------------------------------------------
# The eight rules
# ---------------------------------------------------------------------------


# Profit without cash, pooled over the last `years` years:
#     sum(Operating Cash Flow) / sum(Net Profit) < max_cash_conversion
# Pooled, so a timing blip averages out but one good year cannot hide two weak
# ones.
def profit_without_cash(metric_set, settings):
    rule, name = "profit_without_cash", "Profit without cash"
    limit, years, severity = (settings["max_cash_conversion"], settings["years"],
                              settings["severity"])
    found = metric_set.series("cash_conversion")[-years:]
    numbers = {m.period: None if m.value is None else round(m.value, 2)
               for m in found}
    if len(found) < years:
        return not_evaluated(rule, name, severity,
                             f"only {len(found)} years of cash conversion, "
                             f"{years} needed", numbers)
    cash = [m.inputs.get("operating_cash_flow") for m in found]
    profit = [m.inputs.get("net_profit") for m in found]
    if any(v is None for v in cash + profit):
        return not_evaluated(rule, name, severity,
                             "operating cash flow or net profit is missing in "
                             "one of the years", numbers)
    total_cash, total_profit = sum(cash), sum(profit)
    numbers.update(ocf_sum=round(total_cash, 2),
                   net_profit_sum=round(total_profit, 2))
    span = f"{found[0].period}-{found[-1].period}"
    if total_profit <= 0:
        return not_evaluated(rule, name, severity,
                             f"net profit summed over {span} is not positive, "
                             "so the ratio says nothing", numbers)

    pooled = total_cash / total_profit
    numbers["pooled_conversion"] = round(pooled, 3)
    shown = ", ".join(f"{'n/m' if m.value is None else f'{m.value:.2f}x'} "
                      f"({m.period})" for m in found)
    reason = (f"Operating cash flow of Rs {total_cash:,.0f} cr against net "
              f"profit of Rs {total_profit:,.0f} cr over {span}, "
              f"{pooled:.2f}x (by year: {shown}); the limit is "
              f"{limit:.2f}x.")
    return answer(rule, name, round(pooled, 9) < limit, severity, reason,
                  numbers)


# Rising debt: two triggers.
#   * level: Debt / Equity > max_debt_to_equity             -> level_severity
#   * trend: D/E now / D/E `rise_years` ago - 1 > max_rise,
#     with D/E now at least min_debt_to_equity_for_rise     -> rise_severity
# The floor stops a little lease debt from "doubling" a debt-free company's
# leverage.
def rising_debt(metric_set, settings):
    rule, name = "rising_debt", "Rising debt"
    found = metric_set.series("debt_to_equity")
    if not found or found[-1].value is None:
        return not_evaluated(rule, name, settings["level_severity"],
                             "debt / equity is n/m in the latest year "
                             "(equity is zero or negative)")
    period, latest = found[-1].period, found[-1].value
    numbers = {f"debt_to_equity_{period}": round(latest, 3)}

    if latest > settings["max_debt_to_equity"]:
        return answer(rule, name, True, settings["level_severity"],
                      f"Debt is {latest:.2f}x equity in {period}, above the "
                      f"{settings['max_debt_to_equity']:.1f}x limit.", numbers)

    years = settings["rise_years"]
    if len(found) < years + 1 or found[-(years + 1)].value is None:
        return not_evaluated(rule, name, settings["rise_severity"],
                             f"no debt / equity figure {years} years before "
                             f"{period} to measure the trend from", numbers)
    start_metric = found[-(years + 1)]
    start_period = start_metric.period
    start, latest, basis_note = same_basis(start_metric, found[-1])
    if start is None:
        return not_evaluated(rule, name, settings["rise_severity"],
                             f"{start_period} and {period} debt / equity are on "
                             "different bases and cannot be put on the same "
                             "one, so the trend is not measured", numbers)
    numbers[f"debt_to_equity_{start_period}"] = round(start, 3)
    if basis_note:
        numbers[f"debt_to_equity_{period}_same_basis"] = round(latest, 3)
    basis = f" ({basis_note})" if basis_note else ""
    floor = settings["min_debt_to_equity_for_rise"]

    if latest < floor:
        return answer(rule, name, False, settings["rise_severity"],
                      f"Debt / equity is {latest:.2f}x in {period}, from "
                      f"{start:.2f}x in {start_period}{basis}; below the "
                      f"{floor:.2f}x level at which a rise is worth flagging.",
                      numbers)

    rise = None if start == 0 else latest / start - 1.0
    numbers["rise"] = None if rise is None else round(rise, 3)
    triggered = rise is None or rise > settings["max_rise"]
    change = "from nil" if rise is None else f"{rise:+.0%}"
    reason = (f"Debt / equity went from {start:.2f}x in {start_period} to "
              f"{latest:.2f}x in {period} ({change}){basis}; the limit is a "
              f"{settings['max_rise']:.0%} rise in {years} years.")
    return answer(rule, name, triggered, settings["rise_severity"], reason,
                  numbers)


# Two D/E figures on the same basis for a trend: L&T's core D/E nets cash-like
# items only in the split year, so when `cash_like` differs both are recomputed:
#     (Debt - Cash) / core equity
# Returns (start, latest, note); start is None if they cannot be recomputed.
def same_basis(start_metric, latest_metric):
    a, b = start_metric.inputs, latest_metric.inputs
    if (a.get("cash_like") or 0.0) == (b.get("cash_like") or 0.0):
        return start_metric.value, latest_metric.value, None
    needed = ("total_debt", "cash", "core_equity")
    if not all(a.get(k) is not None and b.get(k) is not None for k in needed):
        return None, None, None
    if a["core_equity"] <= 0 or b["core_equity"] <= 0:
        return None, None, None

    def cash_only(inputs):
        return (inputs["total_debt"] - inputs["cash"]) / inputs["core_equity"]
    return (cash_only(a), cash_only(b),
            "both years net of cash only, so they compare like for like; "
            f"{latest_metric.period} net of treasury as well is "
            f"{latest_metric.value:.2f}x")


# Weak interest cover: latest EBIT / Interest < min_coverage.
# No interest cost cannot trigger it.
def weak_interest_cover(metric_set, settings):
    rule, name, severity = ("weak_interest_cover", "Weak interest cover",
                            settings["severity"])
    found = metric_set.series("interest_coverage")
    if not found:
        return not_evaluated(rule, name, severity, "no interest coverage figure")
    latest = found[-1]
    if latest.value is None:
        if latest.inputs.get("interest") == 0:
            return answer(rule, name, False, severity,
                          f"No interest cost in {latest.period}, so cover is "
                          "unbounded.", {"interest": 0.0})
        return not_evaluated(rule, name, severity,
                             f"interest coverage is n/m in {latest.period}")
    limit = settings["min_coverage"]
    triggered = latest.value < limit
    reason = (f"EBIT covers interest {latest.value:.1f}x in {latest.period}; "
              f"the limit is {limit:.1f}x.")
    return answer(rule, name, triggered, severity, reason,
                  {f"interest_coverage_{latest.period}": round(latest.value, 2)})


# Shrinking margins: EBITDA margin `years` years ago - EBITDA margin now
#     > max_decline_points  (percentage points)
def shrinking_margins(metric_set, settings):
    rule, name, severity = ("shrinking_margins", "Shrinking margins",
                            settings["severity"])
    ends = latest_and_earlier(series(metric_set, "ebitda_margin"),
                              settings["years"])
    if ends is None or ends[0][1] is None or ends[1][1] is None:
        return not_evaluated(rule, name, severity,
                             f"no EBITDA margin {settings['years']} years before "
                             "the latest year")
    (start_period, start), (period, latest) = ends
    decline = start - latest
    limit = settings["max_decline_points"]
    numbers = {f"ebitda_margin_{start_period}": round(start, 2),
               f"ebitda_margin_{period}": round(latest, 2),
               "decline_points": round(decline, 2)}
    reason = (f"EBITDA margin went from {start:.1f}% in {start_period} to "
              f"{latest:.1f}% in {period} ({-decline:+.1f} points); the limit "
              f"is a fall of {limit:.1f} points.")
    return answer(rule, name, decline > limit, severity, reason, numbers)


# Growth slowing: last-year revenue growth < min_share_of_cagr x the CAGR.
# Against the 5-year CAGR, or the 3-year one after an abnormal base year (a
# rebound makes every normal year look like a slowdown).
def growth_slowing(metric_set, settings, window=5, abnormal_base=False):
    rule, name, severity = ("growth_slowing", "Growth slowing",
                            settings["severity"])
    years = 3 if abnormal_base else window
    cagr = metric_set.get(f"revenue_cagr_{years}y")
    last = metric_set.get("revenue_growth_1y")
    if cagr is None or cagr.value is None:
        return not_evaluated(rule, name, severity,
                             f"no {years}-year revenue CAGR")
    if last is None or last.value is None:
        return not_evaluated(rule, name, severity, "no last-year revenue growth")
    if cagr.value <= 0:
        return not_evaluated(rule, name, severity,
                             f"the {years}-year revenue CAGR is "
                             f"{cagr.value:.1f}%, so there is no growth trend "
                             "to slow from",
                             {"cagr": round(cagr.value, 2)})

    share = settings["min_share_of_cagr"]
    bar = share * cagr.value
    numbers = {"revenue_growth_1y": round(last.value, 2),
               f"revenue_cagr_{years}y": round(cagr.value, 2),
               "threshold": round(bar, 2)}
    basis = (f"its {years}-year CAGR ({cagr.period}) of {cagr.value:.1f}%"
             + (", used instead of the 5-year one because that window starts "
                "in an abnormal year" if abnormal_base else ""))
    reason = (f"Revenue grew {last.value:.1f}% in {last.period}, against "
              f"{basis}; the limit is {share:.0%} of it, {bar:.1f}%.")
    return answer(rule, name, last.value < bar, severity, reason, numbers)


# Expensive vs peers: triggered when
#     own P/E / median peer P/E - 1 > max_premium
# and the company does NOT beat the peer median on either ROE (latest year) or
# 3-year revenue CAGR. A leg with fewer than `min_peers` figures is not used;
# with neither usable the rule is not evaluated.
def expensive_vs_peers(metric_set, valuation, settings, min_peers=2):
    rule, name, severity = ("expensive_vs_peers", "Expensive vs peers",
                            settings["severity"])
    peers = valuation.peers if valuation else None
    if peers is None or peers.median_pe is None:
        return not_evaluated(rule, name, severity,
                             f"no peer median P/E (fewer than {min_peers} peers "
                             "with usable data)")
    if peers.own_pe is None:
        return not_evaluated(rule, name, severity, "no P/E for the company")

    premium = peers.premium_to_peer_pe
    limit = settings["max_premium"]
    numbers = {"own_pe": round(peers.own_pe, 2),
               "median_peer_pe": round(peers.median_pe, 2),
               "premium": round(premium, 4)}
    # Rounded: 26 / 20 - 1 is 0.30000000000000004, and exactly 30% is not more.
    if round(premium, 9) <= limit:
        return answer(rule, name, False, severity,
                      f"P/E of {peers.own_pe:.1f}x is {premium:+.0%} against the "
                      f"peer median of {peers.median_pe:.1f}x; the limit is "
                      f"{limit:+.0%}.", numbers)

    legs = []
    own_roe = [m.value for m in metric_set.series("roe") if m.value is not None]
    peer_roes = [p.roe for p in peers.peers if p.roe is not None]
    if own_roe and len(peer_roes) >= min_peers:
        median_roe = statistics.median(peer_roes)
        numbers.update(own_roe=round(own_roe[-1], 2),
                       median_peer_roe=round(median_roe, 2))
        legs.append(("ROE", own_roe[-1], median_roe))

    excluded = set(settings.get("exclude_from_growth_leg") or [])
    own_growth = metric_set.get("revenue_cagr_3y")
    peer_growth = [p.revenue_cagr_3y for p in peers.peers
                   if p.revenue_cagr_3y is not None and p.ticker not in excluded]
    if own_growth and own_growth.value is not None and len(peer_growth) >= min_peers:
        median_growth = statistics.median(peer_growth)
        numbers.update(own_revenue_cagr_3y=round(own_growth.value, 2),
                       median_peer_revenue_cagr_3y=round(median_growth, 2))
        legs.append(("3-year revenue growth", own_growth.value, median_growth))

    if not legs:
        return not_evaluated(rule, name, severity,
                             f"the P/E premium is {premium:+.0%}, but fewer than "
                             f"{min_peers} peers have ROE or growth figures to "
                             "test whether it is earned", numbers)

    earned = [label for label, own, median in legs if own > median]
    tested = "; ".join(f"{label} {own:.1f}% vs median {median:.1f}%"
                       for label, own, median in legs)
    if earned:
        return answer(rule, name, False, severity,
                      f"P/E is {premium:+.0%} above the peer median, but the "
                      f"premium is earned by higher {' and '.join(earned)} "
                      f"({tested}).", numbers)
    return answer(rule, name, True, severity,
                  f"P/E of {peers.own_pe:.1f}x is {premium:+.0%} above the peer "
                  f"median of {peers.median_pe:.1f}x with neither higher ROE "
                  f"nor faster growth to justify it ({tested}).", numbers)


# Receivables piling up: debtor days now - debtor days `years` years ago
#     > max_rise_days
def receivables_piling_up(metric_set, settings):
    rule, name, severity = ("receivables_piling_up", "Receivables piling up",
                            settings["severity"])
    ends = latest_and_earlier(series(metric_set, "debtor_days"),
                              settings["years"])
    if ends is None or ends[0][1] is None or ends[1][1] is None:
        return not_evaluated(rule, name, severity,
                             f"no debtor days {settings['years']} years before "
                             "the latest year")
    (start_period, start), (period, latest) = ends
    rise = latest - start
    limit = settings["max_rise_days"]
    numbers = {f"debtor_days_{start_period}": round(start, 1),
               f"debtor_days_{period}": round(latest, 1),
               "rise_days": round(rise, 1)}
    reason = (f"Debtor days went from {start:.0f} in {start_period} to "
              f"{latest:.0f} in {period} ({rise:+.0f}); the limit is a rise of "
              f"{limit:.0f} days in {settings['years']} years.")
    return answer(rule, name, rise > limit, severity, reason, numbers)


# Low return on capital: latest ROCE < the base-case discount rate.
# Lenient (pre-tax ROCE against a cost of equity), so tripping it is serious.
def low_return_on_capital(metric_set, valuation, settings):
    rule, name, severity = ("low_return_on_capital", "Low return on capital",
                            settings["severity"])
    roce = [m for m in metric_set.series("roce") if m.value is not None]
    base = valuation.base() if valuation else None
    if not roce:
        return not_evaluated(rule, name, severity, "no ROCE figure")
    if base is None:
        return not_evaluated(rule, name, severity, "no base-case discount rate")
    latest = roce[-1]
    rate = base.discount_rate * 100.0
    numbers = {f"roce_{latest.period}": round(latest.value, 2),
               "discount_rate": round(rate, 2)}
    reason = (f"ROCE of {latest.value:.1f}% in {latest.period} against a "
              f"discount rate of {rate:.1f}% (pre-tax ROCE against a cost of "
              "equity, so this test is lenient).")
    return answer(rule, name, latest.value < rate, severity, reason, numbers)


# Runs all eight rules.
# `abnormal_base` is True when the growth_base_year_is_normal check warned.
def evaluate_all(metric_set, valuation, assumptions, abnormal_base=False):
    flags_config = assumptions["red_flags"]
    window = assumptions["data"]["window_years"]
    min_peers = assumptions["valuation"]["min_peers_for_median"]
    return [
        profit_without_cash(metric_set, flags_config["profit_without_cash"]),
        rising_debt(metric_set, flags_config["rising_debt"]),
        weak_interest_cover(metric_set, flags_config["weak_interest_cover"]),
        shrinking_margins(metric_set, flags_config["shrinking_margins"]),
        growth_slowing(metric_set, flags_config["growth_slowing"], window,
                       abnormal_base),
        expensive_vs_peers(metric_set, valuation,
                           flags_config["expensive_vs_peers"], min_peers),
        receivables_piling_up(metric_set, flags_config["receivables_piling_up"]),
        low_return_on_capital(metric_set, valuation,
                              flags_config["low_return_on_capital"]),
    ]
