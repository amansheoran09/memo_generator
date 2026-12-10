"""
The valuation engine: a fair value range from a three-scenario DCF, peer
multiples and a sensitivity grid.

  * every rate, cap and delta comes from the `valuation` block of
    config/assumptions.yaml;
  * every intermediate figure is kept, so the memo can print the working;
  * years failing the capex check (a lease year, an acquisition) are left out of
    the FCF margin, and the exclusion is reported.
"""

import datetime as dt
import statistics

from src import config
from src.clean import capex_looks_like_spending
from src.schema import (
    DataFileError,
    DcfResult,
    PeerComparison,
    PeerMultiple,
    ProjectedYear,
    Runway,
    Sensitivity,
    Valuation,
)

# ---------------------------------------------------------------------------
# The pieces of a DCF
# ---------------------------------------------------------------------------


# The riskless rupee rate, Damodaran's way:
#     riskless rate = government bond yield - India's default spread
# The India ERP already includes country risk, so leaving the default spread in
# the G-sec yield would charge it twice.
def riskless_rate(settings):
    return settings["government_bond_yield"] - settings["country_default_spread"]


# Discount rate from the capital asset pricing model:
#     r = riskless INR rate + beta x equity risk premium
# Beta: a per-company entry, else the Blume-adjusted 3-year weekly regression,
# else the default. A `discount_rate_overrides` rate (the app's slider) wins
# over all three; its implied beta, (r - riskless) / ERP, is reported.
def capm_discount_rate(settings, ticker, drivers=None):
    chosen = (settings.get("discount_rate_overrides") or {}).get(ticker.upper())
    if chosen is not None:
        beta = (float(chosen) - riskless_rate(settings)) / settings["equity_risk_premium"]
        return float(chosen), beta, (f"discount rate of {float(chosen):.1%} set "
                                     f"directly (implies a beta of {beta:.2f})")
    override = (settings.get("betas") or {}).get(ticker.upper())
    computed = (drivers or {}).get("beta")

    if override is not None:
        beta = float(override)
        source = f"beta of {beta:.2f} for {ticker.upper()} set in assumptions.yaml"
    elif computed is not None:
        beta = float(computed)
        source = (drivers or {}).get("beta_source") or (
            f"beta of {beta:.2f} computed from price history")
    else:
        beta = float(settings["default_beta"])
        source = (f"default beta of {beta:.2f}: none set and none could be "
                  "computed from the price history")

    rate = riskless_rate(settings) + beta * settings["equity_risk_premium"]
    return rate, beta, source


# Revenue growth for each projected year, fading in a straight line from the
# company's own recent growth to the industry figure by the final year:
#     growth_t = start + (start - fade_to) x (t - 1) / (years - 1)  [reversed]
# Each year is held inside the configured cap and floor.
def growth_path(start_growth, fade_to_growth, years, cap, floor):
    path = []
    for year in range(1, years + 1):
        if years == 1:
            growth = fade_to_growth
        else:
            weight = (year - 1) / (years - 1)
            growth = start_growth + (fade_to_growth - start_growth) * weight
        path.append(max(floor, min(cap, growth)))
    return path


# Average FCF margin (FCF / Revenue) over the window, using only years whose
# capex looks like real spending (excludes e.g. Infosys FY20, HUL FY21, L&T
# FY26). Returns (margin, years used, notes).
def average_fcf_margin(table, settings, capex_limit, window):
    rows = table.last_n(window)
    notes = []
    clean = []
    excluded = []

    for row in rows:
        ok, reason = capex_looks_like_spending(row, capex_limit)
        if not ok or row.free_cash_flow is None or row.revenue <= 0:
            excluded.append(f"{row.label} ({reason or 'no free cash flow'})")
            continue
        # A ratio of one period, so a long or short year needs no adjustment.
        clean.append(row.free_cash_flow / row.revenue)

    if excluded:
        notes.append("Years left out of the free cash flow margin: "
                     + "; ".join(excluded))

    if len(clean) < settings["min_clean_years_for_margin"]:
        # Fall back to every year with an FCF, and say so: a weak base.
        fallback = [row.free_cash_flow / row.revenue for row in rows
                    if row.free_cash_flow is not None and row.revenue > 0]
        if not fallback:
            raise DataFileError(
                f"{table.ticker}: no year has a usable free cash flow, so no "
                "DCF can be built. Check the capex and cash flow rows."
            )
        notes.append(
            f"Only {len(clean)} year(s) had plausible capex, fewer than the "
            f"{settings['min_clean_years_for_margin']} required, so the margin "
            "uses every year including the distorted ones. Treat the fair "
            "value as weak.")
        clean = fallback

    margin = statistics.fmean(clean)
    capped = max(settings["min_fcf_margin"], min(settings["max_fcf_margin"], margin))
    if capped != margin:
        notes.append(f"Free cash flow margin of {margin:.1%} capped to "
                     f"{capped:.1%} by the band in assumptions.yaml")
    return capped, len(clean), notes


# Average EBIT margin over the window, for the terminal value's NOPAT.
def average_ebit_margin(table, window):
    margins = [row.ebit / row.revenue for row in table.last_n(window)
               if row.revenue > 0]
    return statistics.fmean(margins) if margins else None


# Effective tax rate, averaged over the window and held inside the band from
# config, for NOPAT = EBIT x (1 - t). Loss-making years are skipped.
def effective_tax_rate(table, settings, window):
    rates = [row.tax / row.pbt for row in table.last_n(window) if row.pbt > 0]
    if not rates:
        return settings["tax_rate_fallback"], (
            "no profitable year in the window, so the fallback tax rate of "
            f"{settings['tax_rate_fallback']:.1%} is used")

    rate = statistics.fmean(rates)
    clamped = max(settings["tax_rate_min"], min(settings["tax_rate_max"], rate))
    note = None
    if clamped != rate:
        note = (f"effective tax rate of {rate:.1%} clamped to {clamped:.1%} by "
                "the band in assumptions.yaml")
    return clamped, note


# RONIC for the terminal value: a per-company override, else average ROCE over
# the window capped at `ronic_cap` (above it we would assume an advantage that
# never erodes).
def ronic_for(ticker, metric_set, settings):
    history = [m.value for m in metric_set.series("roce") if m.value is not None]
    return ronic_from_history(ticker, history, settings)


# The same rule on any ROCE history in percent (e.g. the L&T core, whose
# capital excludes the subsidiary stakes).
def ronic_from_history(ticker, history, settings, label="ROCE"):
    override = (settings.get("ronic_overrides") or {}).get(ticker.upper())
    if override is not None:
        return float(override), (f"RONIC of {float(override):.1%} for "
                                 f"{ticker.upper()} from assumptions.yaml"), None

    if not history:
        value = settings["ronic_cap"]
        return value, (f"no ROCE history, so RONIC falls back to the cap of "
                       f"{value:.1%}"), ("RONIC is a fallback, not this "
                                         "company's own return")

    average = statistics.fmean(history) / 100.0
    capped = min(average, settings["ronic_cap"])
    note = None
    if capped != average:
        note = (f"average {label} of {average:.1%} capped to {capped:.1%}: "
                "above the cap we would be assuming the advantage lasts for "
                "ever")
    return capped, (f"RONIC = average {label} over "
                    f"{len(history)} years, {average:.1%}, capped at "
                    f"{settings['ronic_cap']:.0%}"), note


# The terminal growth rate actually usable, given the discount rate and RONIC.
#   * g < r, or the perpetuity denominator goes negative;
#   * g < RONIC, or the reinvestment rate g / RONIC exceeds 1.
# Both are reported when they bite.
def usable_terminal_growth(wanted, rate, ronic, settings):
    notes = []
    growth = wanted

    ceiling_from_rate = rate - settings["min_spread_over_growth"]
    if growth > ceiling_from_rate:
        notes.append(f"terminal growth of {growth:.1%} is too close to the "
                     f"discount rate of {rate:.1%}; capped at "
                     f"{ceiling_from_rate:.1%}")
        growth = ceiling_from_rate

    ceiling_from_ronic = ronic - settings["ronic_floor_spread"]
    if growth > ceiling_from_ronic:
        notes.append(f"terminal growth capped at {ceiling_from_ronic:.1%} "
                     f"because RONIC is only {ronic:.1%}: a company cannot grow "
                     "faster than it earns on new capital without reinvesting "
                     "more than it makes")
        growth = ceiling_from_ronic

    return growth, notes


# Terminal value by the value driver formula:
#     TV = NOPAT(n+1) x (1 - g / RONIC) / (r - g)
# (1 - g / RONIC) is the profit left after reinvesting for growth, so growth at
# RONIC = r adds no value.
def terminal_value(next_year_nopat, growth, rate, ronic):
    reinvestment_rate = growth / ronic
    free_cash_flow = next_year_nopat * (1 - reinvestment_rate)
    return free_cash_flow / (rate - growth), reinvestment_rate


# One DCF scenario:
#   1. project revenue for 5 years on the faded growth path
#   2. free cash flow = revenue x the margin
#   3. discount each year at r:  PV = FCF_t / (1 + r) ^ t
#   4. terminal value on the final year's cash flow, discounted back
#   5. fair value per share =
#        (PV of years + PV of terminal - net debt - minority interest) / shares
# Debt holders and minorities have a claim on the whole business's cash flows
# before shareholders, mirroring EV = market cap + debt - cash + minorities.
def run_dcf(table, scenario, settings, drivers, ticker=None,
            rate_override=None, terminal_growth_override=None,
            start_growth_override=None, explicit_path_override=None):
    deltas = settings["scenarios"][scenario]
    ticker = ticker or table.ticker
    explicit_years = settings["projection_years"]
    fade_years = settings["fade_years"]
    notes = []

    rate, beta, beta_source = capm_discount_rate(settings, ticker, drivers)
    rate += deltas["discount_delta"]
    # The sensitivity grid and the reverse DCF fix one input at a time.
    if rate_override is not None:
        rate = rate_override
        beta_source = f"discount rate of {rate:.2%} set directly"

    fcf_margin = max(settings["min_fcf_margin"],
                     min(settings["max_fcf_margin"],
                         drivers["fcf_margin"] + deltas["margin_delta"]))
    ebit_margin = drivers["ebit_margin"] + deltas["margin_delta"]
    tax_rate = drivers["tax_rate"]
    ronic = drivers["ronic"]

    start_growth = (drivers["start_growth"] if start_growth_override is None
                    else start_growth_override)
    if explicit_path_override is not None:
        # The years-of-growth search: a flat run at the historical rate.
        path = [max(settings["growth_floor"], min(settings["growth_cap"], g))
                for g in explicit_path_override]
        explicit_years = len(path)
    else:
        path = growth_path(start_growth + deltas["growth_delta"],
                           drivers["fade_to_growth"] + deltas["growth_delta"],
                           explicit_years, settings["growth_cap"],
                           settings["growth_floor"])

    latest = table.latest()
    # A long or short final year is annualised first.
    revenue = latest.revenue * latest.annual_factor
    if not latest.is_full_year:
        notes.append(f"{latest.label} covers {latest.months} months; its "
                     "revenue is annualised before projecting")

    # ---- Stage 1: the explicit forecast ----------------------------------
    # Two ways to turn revenue into cash flow, chosen by drivers["explicit_basis"]:
    #   "fcf_margin" (default):  FCF = revenue x the historical FCF margin
    #   "nopat":                 FCF = revenue x EBIT margin x (1 - t)
    #                                  x (1 - growth / ROIC)
    # "nopat" keeps Other Income and subsidiary dividends out of the cash flow.
    # ROIC is held at the current return; the fade then moves it to RONIC.
    basis = drivers.get("explicit_basis", "fcf_margin")
    projections = []
    for index, growth in enumerate(path, start=1):
        revenue = revenue * (1 + growth)
        discount_factor = 1.0 / ((1 + rate) ** index)
        if basis == "nopat":
            year_nopat = revenue * ebit_margin * (1 - tax_rate)
            roic = max(drivers["current_roic"],
                       growth + settings["ronic_floor_spread"])
            reinvestment = growth / roic
            free_cash_flow = year_nopat * (1 - reinvestment)
            projections.append(ProjectedYear(
                stage="explicit", year=index, growth=growth, revenue=revenue,
                fcf_margin=free_cash_flow / revenue, nopat=year_nopat,
                roic=roic, reinvestment_rate=reinvestment,
                free_cash_flow=free_cash_flow, discount_factor=discount_factor,
                present_value=free_cash_flow * discount_factor,
            ))
            continue
        free_cash_flow = revenue * fcf_margin
        projections.append(ProjectedYear(
            stage="explicit", year=index, growth=growth, revenue=revenue,
            fcf_margin=fcf_margin, free_cash_flow=free_cash_flow,
            discount_factor=discount_factor,
            present_value=free_cash_flow * discount_factor,
        ))
    pv_explicit = sum(p.present_value for p in projections)
    if basis == "nopat" and projections:
        # The first projected year's margin, comparable with the historical one.
        fcf_margin = projections[0].fcf_margin

    # ---- The terminal growth and return the fade aims at -------------------
    wanted_growth = (settings["terminal_growth"]
                     if terminal_growth_override is None
                     else terminal_growth_override)
    terminal_growth, growth_notes = usable_terminal_growth(
        wanted_growth, rate, ronic, settings)
    notes.extend(growth_notes)

    # ---- Stage 2: growth and return fade to their long-run levels ---------
    # NOPAT = EBIT x (1 - t) at the end of the explicit forecast, then
    # free cash flow = NOPAT x (1 - growth / return on capital), which charges
    # each year's growth for the capital it needs.
    nopat = revenue * ebit_margin * (1 - tax_rate)
    current_roic = drivers["current_roic"]
    # With no explicit years the fade starts from the company's own growth.
    last_growth = path[-1] if path else start_growth
    fade_projections = []
    for step in range(1, fade_years + 1):
        weight = step / fade_years
        growth = last_growth + (terminal_growth - last_growth) * weight
        roic = current_roic + (ronic - current_roic) * weight
        # Return above growth, or reinvestment would exceed profit.
        roic = max(roic, growth + settings["ronic_floor_spread"])

        nopat = nopat * (1 + growth)
        reinvestment = growth / roic
        free_cash_flow = nopat * (1 - reinvestment)
        year = explicit_years + step
        discount_factor = 1.0 / ((1 + rate) ** year)
        fade_projections.append(ProjectedYear(
            stage="fade", year=year, growth=growth, nopat=nopat, roic=roic,
            reinvestment_rate=reinvestment, free_cash_flow=free_cash_flow,
            discount_factor=discount_factor,
            present_value=free_cash_flow * discount_factor,
        ))
    pv_fade = sum(p.present_value for p in fade_projections)
    projections.extend(fade_projections)

    # ---- Terminal value, on the value driver formula ----------------------
    final_year = explicit_years + fade_years
    next_year_nopat = nopat * (1 + terminal_growth)
    tv, terminal_reinvestment = terminal_value(next_year_nopat, terminal_growth,
                                               rate, ronic)
    pv_terminal = tv / ((1 + rate) ** final_year)

    enterprise = pv_explicit + pv_fade + pv_terminal
    net_debt = latest.net_debt
    minority = latest.minority_interest or 0.0
    if latest.minority_interest is None:
        notes.append("No balance sheet minority interest supplied, so none is "
                     "deducted; fair value is overstated if the company has "
                     "partly-owned subsidiaries")
    equity_value = enterprise - net_debt - minority

    return DcfResult(
        scenario=scenario,
        explicit_basis=basis,
        discount_rate=rate,
        terminal_growth=terminal_growth,
        beta=beta,
        beta_source=beta_source,
        start_growth=path[0] if path else start_growth,
        fade_to_growth=last_growth,
        fcf_margin=fcf_margin,
        ebit_margin=ebit_margin,
        tax_rate=tax_rate,
        ronic=ronic,
        ronic_source=drivers.get("ronic_source", ""),
        current_roic=current_roic,
        terminal_reinvestment_rate=terminal_reinvestment,
        final_nopat=nopat,
        projections=projections,
        present_value_of_projections=pv_explicit,
        present_value_of_fade=pv_fade,
        terminal_value=tv,
        present_value_of_terminal=pv_terminal,
        enterprise_value=enterprise,
        net_debt=net_debt,
        minority_interest=minority,
        equity_value=equity_value,
        shares_outstanding=latest.shares_outstanding,
        fair_value_per_share=equity_value / latest.shares_outstanding,
        notes=notes,
    )


# Fair value per share across a grid of discount rates and terminal growth
# rates. Cells where g is too close to r are left empty.
def sensitivity_grid(table, settings, drivers, ticker=None):
    base_rate, _, _ = capm_discount_rate(settings, ticker or table.ticker,
                                         drivers)
    base_growth = settings["terminal_growth"]
    steps = settings["sensitivity"]

    rates = [round(base_rate + d, 6) for d in steps["discount_rate_steps"]]
    growths = [round(base_growth + d, 6) for d in steps["terminal_growth_steps"]]

    values = []
    for rate in rates:
        row_values = []
        for growth in growths:
            if growth > rate - settings["min_spread_over_growth"]:
                row_values.append(None)
                continue
            result = run_dcf(table, "base", settings, drivers, ticker,
                             rate_override=rate,
                             terminal_growth_override=growth)
            row_values.append(result.fair_value_per_share)
        values.append(row_values)

    return Sensitivity(discount_rates=rates, terminal_growths=growths,
                       values=values)


# Reverse DCF: the discount rate at which the base case gives today's price,
# by bisection between the configured bounds. Implied beta =
#     (implied rate - risk free rate) / equity risk premium
# Returns (rate, beta, note); rate is None if no rate in the bounds works.
def implied_discount_rate(table, settings, drivers, price, ticker=None):
    if not price:
        return None, None, "no price, so no implied discount rate"

    low, high = settings["implied_rate_bounds"]

    def fair_value_at(rate):
        return run_dcf(table, "base", settings, drivers, ticker,
                       rate_override=rate).fair_value_per_share

    # Fair value falls as r rises, so the price must sit between the ends.
    if fair_value_at(low) < price:
        return None, None, (
            f"even at a discount rate of {low:.1%} the projected cash flows are "
            f"worth less than today's price of {price:,.0f}, so no discount "
            "rate explains the price: the market expects more growth or more "
            "cash than this projection assumes")
    if fair_value_at(high) > price:
        return None, None, (
            f"even at a discount rate of {high:.1%} the projection is worth "
            f"more than {price:,.0f}")

    for _ in range(60):
        middle = (low + high) / 2
        if fair_value_at(middle) > price:
            low = middle
        else:
            high = middle

    rate = (low + high) / 2
    beta = (rate - riskless_rate(settings)) / settings["equity_risk_premium"]
    return rate, beta, None


# Reverse DCF: the starting revenue growth that makes the base case equal
# today's price at the CAPM rate, plus the 10-year average growth (the headline,
# since the first year fades). `with_side=True` adds which end the price fell
# off ("above"/"below"), or None.
def implied_growth_rate(table, settings, drivers, price, ticker=None,
                        with_side=False):
    start, average, note, side = _implied_growth(table, settings, drivers,
                                                 price, ticker)
    if with_side:
        return start, average, note, side
    return start, average, note


# The search behind implied_growth_rate. Returns (start, average, note, side).
def _implied_growth(table, settings, drivers, price, ticker=None):
    if not price:
        return None, None, "no price, so no implied growth rate", None

    low, high = settings["implied_growth_bounds"]

    def result_at(growth):
        return run_dcf(table, "base", settings, drivers, ticker,
                       start_growth_override=growth)

    # Fair value rises with growth, so the price must sit between the ends.
    if result_at(high).fair_value_per_share < price:
        return None, None, (
            f"even starting from {high:.0%} growth the projection is worth less "
            f"than {price:,.0f}, so no growth rate in range explains the price. "
            f"Note that every projected year is capped at "
            f"{settings['growth_cap']:.0%} by growth_cap, so raising the "
            "starting figure past that changes nothing: the gap is in the cash "
            "flow margin or the balance sheet, not in growth"), "above"
    if result_at(low).fair_value_per_share > price:
        return None, None, (
            f"even starting from {low:.0%} growth the projection is worth more "
            f"than {price:,.0f}"), "below"

    for _ in range(60):
        middle = (low + high) / 2
        if result_at(middle).fair_value_per_share < price:
            low = middle
        else:
            high = middle

    start = (low + high) / 2
    # The ten-year average of the growth path the market is paying for.
    growths = [p.growth for p in result_at(start).projections]
    average = statistics.fmean(growths)
    return start, average, None, None


# Reverse DCF: the years N of flat historical growth and current ROIC (then the
# usual fade and terminal value) at which fair value reaches today's price.
# Returns (years, note, ceiling): years interpolated, or None with `ceiling`
# the value it converges to.
def implied_years_of_growth(table, settings, drivers, price, ticker=None,
                            max_years=40, growth=None):
    if not price:
        return None, "no price, so no implied run of growth", None

    growth = drivers["start_growth"] if growth is None else growth
    capped = min(growth, settings["growth_cap"])

    def fair_value_after(years):
        return run_dcf(table, "base", settings, drivers, ticker,
                       explicit_path_override=[capped] * years
                       ).fair_value_per_share

    previous = fair_value_after(0)
    if previous >= price:
        return 0.0, ("the price is covered without assuming the company "
                     "sustains this pace for even one year"), None

    for years in range(1, max_years + 1):
        value = fair_value_after(years)
        if value >= price:
            span = value - previous
            fraction = 0.0 if span == 0 else (price - previous) / span
            exact = years - 1 + fraction
            note = None
            if capped < growth:
                note = (f"the {growth:.1%} pace is capped at {capped:.1%} by "
                        "growth_cap, so this is the run needed at the capped rate")
            return exact, note, None
        previous = value

    # With g below r the value converges to about FCF1 / (r - g), so no runway
    # gets past that ceiling.
    rate, _, _ = capm_discount_rate(settings, ticker or table.ticker, drivers)
    ceiling = fair_value_after(max_years)
    if capped < rate:
        return None, (
            f"no runway reaches {price:,.0f}: {capped:.1%} growth is below the "
            f"{rate:.1%} discount rate, so each further year adds less than the "
            f"one before and the value converges to a ceiling of about "
            f"{ceiling:,.0f} a share. The gap is in the cash flow margin or the "
            "balance sheet, not the length of the runway"), ceiling
    return None, (f"even {max_years} years of {capped:.1%} growth and a "
                  f"{drivers['current_roic']:.1%} return on capital only reach "
                  f"{ceiling:,.0f} a share against a price of "
                  f"{price:,.0f}"), ceiling


# ---------------------------------------------------------------------------
# Sum-of-the-parts: the listed stakes
# ---------------------------------------------------------------------------


# Values a company's holdings in its listed subsidiaries at
#     shares held x the subsidiary's share price / 10^7   (Rs crore)
# when the share count is given (from the parent's investment note), else at
#     stake x the subsidiary's market cap
# then applies the holding company discounts. Market prices, no modelling; the
# core DCF lives in sotp.py. Returns (parts, total_by_discount, notes).
def listed_stakes_value(ticker, manual, data_dir=None, offline=False,
                        discounts=(0.0,)):
    from src import fetch

    spec = (manual or {}).get("sum_of_the_parts") or {}
    subsidiaries = spec.get("listed_subsidiaries") or []
    notes = []
    if not subsidiaries:
        return [], {}, ["No listed subsidiaries in manual_figures.yaml"]

    if spec.get("provisional"):
        notes.append(f"PROVISIONAL stakes - {spec.get('source', 'no source')}")
    else:
        notes.append(f"Holdings: {spec.get('source', 'no source')}")

    # Symbol from config.yahoo_symbol unless the entry has its own. A
    # hand-entered `price` or `market_cap_cr`, with a source, covers a
    # subsidiary Yahoo lacks.
    def entered_by_hand(entry):
        if entry.get("shares") is not None:
            return entry.get("price") is not None
        return entry.get("market_cap_cr") is not None

    symbols = {entry["ticker"]: (entry.get("yahoo_symbol")
                                 or config.yahoo_symbol(entry["ticker"]))
               for entry in subsidiaries if not entered_by_hand(entry)}
    caps, missing = fetch.load_market_caps(list(symbols.values()), ticker,
                                           data_dir, offline) if symbols else ({}, {})
    for symbol, why in missing.items():
        notes.append(f"No market data for {symbol}: {why}")

    parts = []
    for entry in subsidiaries:
        provisional = "PROVISIONAL - " if entry.get("provisional") else ""
        if entered_by_hand(entry):
            record = {"name": entry.get("name", entry["ticker"]),
                      "price": entry.get("price"),
                      "market_cap_cr": entry.get("market_cap_cr"),
                      "source": provisional + entry.get(
                          "price_source" if entry.get("shares") is not None
                          else "market_cap_source", "entered by hand")}
        else:
            record = caps.get(symbols[entry["ticker"]])
        if record is None:
            continue

        market_cap = record.get("market_cap_cr")
        if entry.get("shares") is not None:
            price = record.get("price")
            if not price:
                notes.append(f"No share price for {entry['ticker']}, so its "
                             f"{entry['shares']:,} shares cannot be valued")
                continue
            stake_value = entry["shares"] * float(price) / 1e7
            stake = stake_value / market_cap if market_cap else None
            basis = f"{entry['shares']:,} shares x Rs {float(price):,.2f}"
        else:
            stake = entry["stake"]
            stake_value = market_cap * stake
            price = record.get("price")
            basis = f"{stake:.2%} x market cap Rs {market_cap:,.0f} cr"

        parts.append({
            "ticker": entry["ticker"],
            "name": entry.get("name") or record["name"],
            "shares": entry.get("shares"),
            "price": float(price) if price else None,
            "stake": stake,
            "stake_as_of": entry.get("as_of"),
            "market_cap_cr": market_cap,
            "stake_value_cr": stake_value,
            "basis": basis,
            "source": record["source"],
            "note": entry.get("note"),
        })

    totals = {}
    gross = sum(part["stake_value_cr"] for part in parts)
    for discount in discounts:
        totals[discount] = gross * (1 - discount)

    if len(parts) < len(subsidiaries):
        notes.append(f"Only {len(parts)} of {len(subsidiaries)} stakes could be "
                     "valued, so the total is incomplete")
    return parts, totals, notes


# ---------------------------------------------------------------------------
# Peers
# ---------------------------------------------------------------------------


# One peer's multiples from its latest year, after the lighter peer checks.
# Returns (PeerMultiple, None) or (None, reason).
def load_peer(ticker, assumptions, data_dir=None, config_dir=None, offline=True):
    from src import fetch                      # imported here to avoid a cycle
    from src.clean import validate_peer
    from src.metrics import (annualise, clean_profit, enterprise_value,
                             growth_metric, roe)

    try:
        table = fetch.load_financials(ticker, data_dir, config_dir)
    except DataFileError as error:
        return None, str(error)

    report = validate_peer(table, assumptions)
    if not report.ok:
        return None, "; ".join(c.message for c in report.failures())

    symbol = config.yahoo_symbol(ticker, config_dir)
    try:
        prices, price_source = fetch.load_price_history(
            ticker, symbol, assumptions["price"]["history_years"], data_dir,
            offline)
        snapshot = fetch.build_price_snapshot(ticker, symbol, prices, table,
                                              price_source)
    except Exception as error:
        return None, f"no price for {symbol}: {error}"

    latest = table.latest()
    market_cap = snapshot.market_cap_cr
    # Clean earnings: a peer's one-off would distort the median.
    profit, clean_note = clean_profit(latest)
    annual_profit = annualise(profit, latest)
    annual_ebitda = annualise(latest.ebitda, latest)

    pe = (market_cap / annual_profit) if annual_profit and annual_profit > 0 else None
    ev = enterprise_value(latest, market_cap)
    ev_ebitda = (ev / annual_ebitda) if annual_ebitda and annual_ebitda > 0 else None

    note = clean_note
    if not latest.is_full_year:
        note = "; ".join(filter(None, [
            note, f"{latest.label} covers {latest.months} months; flows annualised"]))

    # The same ROE and CAGR definitions as the company's own metrics.
    previous = table.years[-2] if len(table.years) >= 2 else None
    peer_roe = roe(latest, previous).value
    peer_growth = growth_metric(table, "revenue_cagr_3y", "Revenue CAGR 3y",
                                lambda row: row.revenue, 3).value

    return PeerMultiple(
        ticker=table.ticker,
        company_name=table.company_name,
        period=latest.label,
        period_end=latest.period_end,
        market_cap_cr=market_cap,
        pe=pe,
        ev_ebitda=ev_ebitda,
        roe=peer_roe,
        revenue_cagr_3y=peer_growth,
        source=f"{table.source_file}; price {snapshot.source}",
        note=note,
    ), None


# Compares the company with its peer group and works out what the peer median
# multiples imply for its share price:
#     implied value from P/E        = median peer P/E x the company's EPS
#     implied value from EV/EBITDA  = (median peer EV/EBITDA x EBITDA
#                                      - net debt - minority interest) / shares
# No median from fewer than `min_peers_for_median` names.
def compare_with_peers(table, metric_set, assumptions, data_dir=None,
                       config_dir=None, offline=True):
    from src.metrics import annualise, clean_profit

    settings = assumptions["valuation"]
    peers = []
    unavailable = {}
    notes = []

    for peer_ticker in config.peers_for(table.ticker, config_dir):
        peer, reason = load_peer(peer_ticker, assumptions, data_dir,
                                 config_dir, offline)
        if peer is None:
            unavailable[peer_ticker] = reason
        else:
            peers.append(peer)

    if unavailable:
        notes.append("Peers with no usable data: "
                     + "; ".join(f"{t} ({why})" for t, why in unavailable.items()))

    pes = [p.pe for p in peers if p.pe is not None]
    evs = [p.ev_ebitda for p in peers if p.ev_ebitda is not None]
    minimum = settings["min_peers_for_median"]

    median_pe = statistics.median(pes) if len(pes) >= minimum else None
    median_ev_ebitda = statistics.median(evs) if len(evs) >= minimum else None
    if median_pe is None and pes:
        notes.append(f"Only {len(pes)} peer P/E available, fewer than the "
                     f"{minimum} needed for a median")

    latest = table.latest()
    # Clean earnings, so the implied value matches the clean multiples.
    annual_profit = annualise(clean_profit(latest)[0], latest)
    annual_ebitda = annualise(latest.ebitda, latest)

    implied_from_pe = None
    if median_pe and annual_profit and annual_profit > 0:
        eps = annual_profit / latest.shares_outstanding
        implied_from_pe = median_pe * eps

    implied_from_ev = None
    if median_ev_ebitda and annual_ebitda and annual_ebitda > 0:
        implied_ev = median_ev_ebitda * annual_ebitda
        implied_equity = (implied_ev - latest.net_debt
                          - (latest.minority_interest or 0.0))
        implied_from_ev = implied_equity / latest.shares_outstanding

    # Flag peers whose year ended months earlier.
    stale = [f"{p.ticker} ({p.period}, ended {p.period_end})" for p in peers
             if abs((latest.period_end - p.period_end).days) > 100]
    if stale:
        notes.append(f"Peer year ends more than ~3 months from "
                     f"{latest.label} ({latest.period_end}): "
                     + ", ".join(stale))

    # P/E comparisons use clean earnings (excluding exceptional items); an older
    # metric set without them falls back to reported.
    own_pe = metric_set.get("pe_clean") or metric_set.get("pe")
    own_pe_reported = metric_set.get("pe")
    own_ev_ebitda = metric_set.get("ev_ebitda")
    history_key = ("historical_pe_clean" if metric_set.series("historical_pe_clean")
                   else "historical_pe")
    historical = [m.value for m in metric_set.series(history_key)
                  if m.value is not None]

    # Built last: pydantic copies lists, so later appends would be lost.
    return PeerComparison(
        peers=peers,
        unavailable=unavailable,
        median_pe=median_pe,
        median_ev_ebitda=median_ev_ebitda,
        own_pe=own_pe.value if own_pe else None,
        own_pe_reported=own_pe_reported.value if own_pe_reported else None,
        own_ev_ebitda=own_ev_ebitda.value if own_ev_ebitda else None,
        own_average_pe=statistics.fmean(historical) if historical else None,
        implied_value_from_pe=implied_from_pe,
        implied_value_from_ev_ebitda=implied_from_ev,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Everything at once
# ---------------------------------------------------------------------------


# Values one company: three DCF scenarios, the peer comparison and the
# sensitivity grid.
# `metric_set` supplies the starting growth and the company's own multiples.
def value_company(table, metric_set, assumptions, price=None, sector=None,
                  data_dir=None, config_dir=None, offline=True,
                  with_peers=True, computed_on=None):
    settings = assumptions["valuation"]
    capex_limit = assumptions["validation"]["capex_check"]["max_capex_to_depreciation"]
    window = assumptions["data"]["window_years"]
    notes = []

    # The growth path starts at the 5-year revenue CAGR...
    cagr_metric = metric_set.get(f"revenue_cagr_{window}y")
    if cagr_metric is None or cagr_metric.value is None:
        shorter = metric_set.get("revenue_cagr_3y")
        if shorter is None or shorter.value is None:
            raise DataFileError(
                f"{table.ticker}: no usable revenue CAGR, so there is nothing "
                "to project growth from.")
        cagr_metric = shorter
        notes.append("The 5-year revenue CAGR is not available, so the "
                     "projection starts from the 3-year figure")
    start_growth = cagr_metric.value / 100.0

    # ...and fades to the sector's industry growth.
    industry = settings["industry_growth"]
    sector = sector or config.company_info(table.ticker, config_dir).get("sector")
    fade_to = industry.get(sector, industry["default"])
    if sector not in industry:
        notes.append(f"No industry growth rate for sector '{sector}', so the "
                     f"default of {fade_to:.1%} is used")

    margin, clean_years, margin_notes = average_fcf_margin(
        table, settings, capex_limit, window)
    notes.extend(margin_notes)

    ebit_margin = average_ebit_margin(table, window)
    if ebit_margin is None:
        raise DataFileError(f"{table.ticker}: no usable EBIT margin history.")
    tax_rate, tax_note = effective_tax_rate(table, settings, window)
    if tax_note:
        notes.append(tax_note)
    ronic, ronic_source, ronic_note = ronic_for(table.ticker, metric_set,
                                                settings)
    if ronic_note:
        notes.append(ronic_note)

    latest_roce = None
    roce_series = [m.value for m in metric_set.series("roce") if m.value is not None]
    if roce_series:
        latest_roce = roce_series[-1] / 100.0
    current_roic = latest_roce if latest_roce is not None else ronic

    beta_metric = metric_set.get("beta_adjusted")
    drivers = {
        "fcf_margin": margin,
        "ebit_margin": ebit_margin,
        "tax_rate": tax_rate,
        "start_growth": start_growth,
        "fade_to_growth": fade_to,
        "ronic": ronic,
        "ronic_source": ronic_source,
        "current_roic": current_roic,
        "beta": beta_metric.value if beta_metric else None,
        "beta_source": (f"beta of {beta_metric.value:.2f} from "
                        f"{beta_metric.period}, {beta_metric.formula}"
                        if beta_metric and beta_metric.value is not None
                        else None),
    }

    notes.append(f"Growth fades from {start_growth:.1%} (its own "
                 f"{cagr_metric.period} CAGR) to {fade_to:.1%} (the "
                 f"{sector} industry figure) over "
                 f"{settings['projection_years']} years, then to "
                 f"{settings['terminal_growth']:.1%} over the following "
                 f"{settings['fade_years']}")
    notes.append(f"Return on new capital fades from {current_roic:.1%} to "
                 f"{ronic:.1%} across the fade stage ({ronic_source})")

    scenarios = {}
    for name in settings["scenarios"]:
        scenarios[name] = run_dcf(table, name, settings, drivers)

    base = scenarios.get("base")
    if base and base.terminal_share and base.terminal_share > 0.75:
        notes.append(f"{base.terminal_share:.0%} of the base case value is in "
                     "the terminal value, so the answer rests mostly on the "
                     "long-run assumptions rather than the projected years")

    # Flag unsplit investments only when large against market cap.
    latest = table.latest()
    if price and price.market_cap_cr and latest.unclassified_investments > 0:
        share = latest.unclassified_investments / price.market_cap_cr
        if share > settings["flag_investments_above_market_cap_share"]:
            notes.append(
                f"Rs {latest.unclassified_investments:,.0f} cr of investments "
                f"({share:.0%} of market cap) are not split into treasury and "
                "strategic, so none is netted off debt. Fair value is "
                "understated by whatever part of that is liquid; add it to "
                "manual_figures.yaml as treasury_investments with the annual "
                "report note.")

    peers = None
    if with_peers:
        peers = compare_with_peers(table, metric_set, assumptions, data_dir,
                                   config_dir, offline)

    sensitivity = sensitivity_grid(table, settings, drivers)

    implied_rate, implied_beta, implied_note = implied_discount_rate(
        table, settings, drivers, price.close if price else None)
    (implied_start_growth, implied_average_growth, implied_growth_note,
     implied_growth_outside) = implied_growth_rate(
        table, settings, drivers, price.close if price else None,
        with_side=True)
    # The runway at two paces: the 5-year CAGR and the whole-file CAGR, which
    # differ a lot after an abnormal base year (Maruti 21% vs 12%).
    runways = []
    paces = [("recent pace (5y CAGR)", metric_set.get(f"revenue_cagr_{window}y")),
             ("long-run pace (full-file CAGR)", metric_set.get("revenue_cagr_full"))]
    for label, found in paces:
        if found is None or found.value is None:
            continue
        pace = found.value / 100.0
        years, note, ceiling = implied_years_of_growth(
            table, settings, drivers, price.close if price else None,
            growth=pace)
        runways.append(Runway(label=f"{label}, {found.period}", growth=pace,
                              years=years, ceiling=ceiling, note=note))

    return Valuation(
        ticker=table.ticker,
        company_name=table.company_name,
        computed_on=computed_on or dt.date.today(),
        current_price=price.close if price else None,
        scenarios=scenarios,
        peers=peers,
        sensitivity=sensitivity,
        implied_discount_rate=implied_rate,
        implied_beta=implied_beta,
        implied_rate_note=implied_note,
        implied_start_growth=implied_start_growth,
        implied_average_growth=implied_average_growth,
        implied_growth_note=implied_growth_note,
        implied_growth_outside=implied_growth_outside,
        runways=runways,
        historical_growth=start_growth,
        historical_growth_period=cagr_metric.period,
        riskless_rate=riskless_rate(settings),
        rate_sources={
            "government_bond_yield":
                f"{settings['government_bond_yield']:.2%} - "
                f"{settings['government_bond_yield_source']} "
                f"(as of {settings['government_bond_yield_as_of']})",
            "country_default_spread":
                f"{settings['country_default_spread']:.2%} - "
                f"{settings['country_default_spread_source']} "
                f"(as of {settings['country_default_spread_as_of']})",
            "equity_risk_premium":
                f"{settings['equity_risk_premium']:.2%} - "
                f"{settings['equity_risk_premium_source']} "
                f"(as of {settings['equity_risk_premium_as_of']})",
        },
        notes=notes,
    )
