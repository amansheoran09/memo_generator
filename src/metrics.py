"""
Step 3: the metrics engine.

One function per ratio. Each returns a Metric carrying the value, the formula
in words, and the exact numbers that went into it, so every figure in the memo
can be shown as a sum the reader can redo by hand.

Two rules run through the whole file:

  * a ratio that is not meaningful returns `value=None` with a `note` saying
    why, and the memo prints "n/m". A CAGR out of a loss-making year, a
    coverage ratio with no interest cost and a ROE on negative equity are all
    real situations, and a number would be a lie in each of them;
  * nothing is read from the spreadsheet here. The metrics engine only sees the
    validated table from Step 2 and the price snapshot, so a figure cannot
    sneak in without having been through the checks.
"""

import datetime as dt

from src.clean import cagr, minority_share_of_profit
from src.schema import Metric, MetricSet

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# Builds a Metric. `value=None` means not meaningful and needs a note.
def metric(key, name, value, unit, period, formula, inputs, source, note=None):
    return Metric(key=key, name=name, value=value, unit=unit, period=period,
                  formula=formula, inputs=inputs, source=source, note=note)


# Divides a by b, returning None when the answer would not mean anything:
# a zero or negative denominator, or a missing input.
def safe_divide(a, b, require_positive_denominator=True):
    if a is None or b is None:
        return None
    if b == 0:
        return None
    if require_positive_denominator and b < 0:
        return None
    return a / b


# `cagr` is imported from clean.py, where the validation checks need it too.
# It stays available as metrics.cagr for everything that already uses it.


# Earnings per share in Rs:
#     EPS = Net Profit / Shares Outstanding
# Net profit is in Rs crore and the share count in crore, so the answer is
# already in rupees per share.
def eps(row):
    return row.net_profit / row.shares_outstanding


# The source line for a figure taken from the Screener export.
def row_source(row):
    return row.source


# Puts a flow - revenue, profit, cash flow, dividend - on a 12-month footing
# when the financial year was not 12 months long:
#     annual figure = figure x 12 / months
# Nestle India's period ending March 2024 is 15 months, so its revenue and
# profit are a quarter too big to compare with any other year. Balance sheet
# figures are a position on one date and need no adjustment.
def annualise(value, row):
    if value is None or row.is_full_year:
        return value
    return value * row.annual_factor


# The sentence that has to appear on any ratio touched by a long or short
# period, so a reader never sees an adjusted figure without being told.
def period_note(row):
    if row.is_full_year:
        return None
    return (f"{row.label} covers {row.months} months, not 12; flows are "
            f"annualised by 12/{row.months} to keep the ratio comparable")


# Joins the notes a metric needs into one sentence, dropping the empty ones.
def join_notes(*notes):
    kept = [note for note in notes if note]
    return ". ".join(kept) if kept else None


# The years that actually elapsed between two period ends, which is what a CAGR
# exponent must use. Nestle's FY21 to FY26 spans 5.25 years, not 5, because its
# year end moved from December to March; using 5 would overstate the growth
# rate.
def years_between(start_row, end_row):
    return (end_row.period_end - start_row.period_end).days / 365.25


# ---------------------------------------------------------------------------
# Beta, from our own price data
# ---------------------------------------------------------------------------


# Turns a daily price series into periodic returns.
# Weekly is the default: ~156 points over three years, which is enough for a
# regression without the noise that daily returns carry.
def periodic_returns(prices, frequency="weekly"):
    import pandas as pd

    series = prices.copy()
    series["date"] = pd.to_datetime(series["date"])
    series = series.sort_values("date").set_index("date")["close"]
    rule = {"weekly": "W-FRI", "monthly": "ME", "daily": "D"}.get(frequency, "W-FRI")
    if frequency != "daily":
        series = series.resample(rule).last()
    return series.dropna().pct_change().dropna()


# Beta of a company against the index, from aligned periodic returns:
#     raw beta = covariance(company, index) / variance(index)
# then the Blume adjustment, which pulls a noisy regression estimate back
# towards 1 because betas revert over time:
#     adjusted = weight x raw + (1 - weight)
#
# Returns (raw, adjusted, details) - details carries the numbers behind it so
# the memo can show the working. Raw is None when there are too few overlapping
# returns to regress.
def compute_beta(company_prices, index_prices, settings):
    import pandas as pd

    frequency = settings.get("frequency", "weekly")
    weight = settings.get("blume_weight", 0.67)
    minimum_points = 30

    company = periodic_returns(company_prices, frequency)
    index = periodic_returns(index_prices, frequency)
    aligned = pd.concat([company.rename("company"), index.rename("index")],
                        axis=1, join="inner").dropna()

    details = {"frequency": frequency, "observations": float(len(aligned)),
               "blume_weight": weight}
    if len(aligned) < minimum_points:
        details["reason"] = (f"only {len(aligned)} overlapping returns, fewer "
                             f"than the {minimum_points} needed")
        return None, None, details

    index_variance = float(aligned["index"].var())
    covariance = float(aligned["company"].cov(aligned["index"]))
    if index_variance == 0:
        details["reason"] = "the index did not move, so beta is undefined"
        return None, None, details

    raw = covariance / index_variance
    adjusted = weight * raw + (1 - weight)

    details.update({
        "covariance": covariance,
        "index_variance": index_variance,
        "raw_beta": raw,
        "adjusted_beta": adjusted,
        "first_return": str(aligned.index[0].date()),
        "last_return": str(aligned.index[-1].date()),
    })
    return raw, adjusted, details


# The two beta metrics, so they travel with the rest of the workings.
# `clamped` is the adjusted beta held inside the band from config, which is
# what the discount rate actually uses.
def beta_metrics(ticker, raw, adjusted, clamped, details, settings, period,
                 source):
    out = []
    formula_raw = ("covariance(company returns, index returns) / "
                   "variance(index returns)")
    formula_adjusted = (f"{settings.get('blume_weight', 0.67)} x raw beta + "
                        f"{1 - settings.get('blume_weight', 0.67):.2f} "
                        "(Blume adjustment towards 1)")
    inputs = {k: v for k, v in details.items() if isinstance(v, (int, float))}

    out.append(metric("beta_raw", "Beta (raw)", raw, "x", period, formula_raw,
                      inputs, source,
                      note=details.get("reason")))
    note = details.get("reason")
    if clamped is not None and adjusted is not None and clamped != adjusted:
        note = join_notes(note, f"adjusted beta of {adjusted:.2f} clamped to "
                                f"{clamped:.2f} by the band in assumptions.yaml")
    out.append(metric("beta_adjusted", "Beta (Blume adjusted)",
                      clamped if clamped is not None else adjusted, "x", period,
                      formula_adjusted, inputs, source, note=note))
    return out


# ---------------------------------------------------------------------------
# Growth
# ---------------------------------------------------------------------------


# Growth in any one field over `years` financial years, as a CAGR.
# Used for revenue, net profit and EPS so the three share one implementation
# and one set of edge cases.
def growth_metric(table, key, name, value_of, years, unit="%"):
    rows = table.years
    if len(rows) < years + 1:
        return metric(
            key, name, None, unit, f"{rows[0].label}-{rows[-1].label}",
            f"({name} latest / {name} {years} years ago) ^ (1/{years}) - 1",
            {}, row_source(rows[-1]),
            note=f"n/m: the file has {len(rows)} years, so a {years}-year "
                 "CAGR cannot be computed")

    start_row, end_row = rows[-(years + 1)], rows[-1]

    # Both ends go on a 12-month footing, and the exponent uses the years that
    # actually elapsed between the two period ends rather than the difference
    # between the FY labels. Without both of these, a company that changed its
    # year end shows invented growth.
    start = annualise(value_of(start_row), start_row)
    end = annualise(value_of(end_row), end_row)
    elapsed = years_between(start_row, end_row)
    value = cagr(start, end, elapsed)

    note = join_notes(period_note(start_row), period_note(end_row))
    if abs(elapsed - years) > 0.08:
        note = join_notes(
            note,
            f"{elapsed:.2f} years actually elapsed between {start_row.label} "
            f"and {end_row.label}, not {years}, so the exponent uses "
            f"{elapsed:.2f}")
    if value is None:
        note = join_notes(
            note,
            f"n/m: {name} was {start:,.0f} in {start_row.label} and "
            f"{end:,.0f} in {end_row.label}; a growth rate needs both ends "
            "to be positive")

    return metric(
        key, name, value, unit, f"{start_row.label}-{end_row.label}",
        f"({end_row.label} / {start_row.label}) ^ (1/{elapsed:.2f}) - 1, "
        "as a percent, on annualised figures",
        {f"start_{start_row.label.lower()}": start,
         f"end_{end_row.label.lower()}": end,
         "years_elapsed": round(elapsed, 4),
         "start_period_months": float(start_row.months),
         "end_period_months": float(end_row.months)},
        f"{row_source(start_row)}; {row_source(end_row)}",
        note=note,
    )


# ---------------------------------------------------------------------------
# Profitability
# ---------------------------------------------------------------------------


# EBITDA margin = EBITDA / Revenue x 100.
def ebitda_margin(row):
    value = safe_divide(row.ebitda, row.revenue)
    return metric(
        "ebitda_margin", "EBITDA margin", None if value is None else value * 100,
        "%", row.label, "EBITDA / Revenue x 100",
        {"ebitda": row.ebitda, "revenue": row.revenue}, row_source(row),
        note=None if value is not None else "n/m: no revenue",
    )


# Net margin = Net Profit / Revenue x 100. Negative in a loss-making year,
# which is a real answer rather than a broken one.
def net_margin(row):
    value = safe_divide(row.net_profit, row.revenue)
    return metric(
        "net_margin", "Net margin", None if value is None else value * 100,
        "%", row.label, "Net Profit / Revenue x 100",
        {"net_profit": row.net_profit, "revenue": row.revenue}, row_source(row),
        note=None if value is not None else "n/m: no revenue",
    )


# ROE = Net Profit / Average Shareholders' Equity x 100.
#
# Average equity is (opening + closing) / 2, because the profit was earned
# across the year. The oldest year in the file has no opening balance, so it
# uses closing equity and says so.
#
# Screener's "Equity Share Capital + Reserves" is net worth attributable to
# owners, and net profit is likewise attributable to owners (minority interest
# has already been taken out), so the two match - checked against L&T FY24-FY26.
def roe(row, previous=None):
    if previous is not None:
        average_equity = (previous.total_equity + row.total_equity) / 2.0
        basis = f"average of {previous.label} and {row.label} equity"
        note = None
    else:
        average_equity = row.total_equity
        basis = f"{row.label} closing equity"
        note = ("closing equity used: the file has no earlier year to average "
                "with")

    # Profit is a flow and equity a position, so a 15-month year would show a
    # quarter more profit against the same net worth. Annualising the profit
    # keeps ROE comparable with the other years.
    annual_profit = annualise(row.net_profit, row)
    value = safe_divide(annual_profit, average_equity)
    note = join_notes(note, period_note(row))
    if value is None:
        note = join_notes(note, "n/m: average equity is "
                          f"{average_equity:,.0f}; a return on negative or "
                          "zero net worth has no meaning")

    return metric(
        "roe", "ROE", None if value is None else value * 100, "%", row.label,
        f"Net Profit / Average Equity x 100 ({basis})",
        {"net_profit": row.net_profit,
         "annualised_net_profit": None if annual_profit is None
         else round(annual_profit, 2),
         "average_equity": round(average_equity, 2),
         "opening_equity": None if previous is None else previous.total_equity,
         "closing_equity": row.total_equity,
         "period_months": float(row.months)},
        row_source(row), note=note,
    )


# ROCE = EBIT / Capital Employed x 100, where
#     Capital Employed = Equity + Debt + Minority Interest
#
# Minority interest belongs in capital employed because EBIT includes all of a
# partly-owned subsidiary's operating profit while equity includes none of the
# minority's share of its net worth. Leaving it out overstates ROCE - for L&T
# by about a sixth. It is hand-entered from the annual report, so when it is
# missing the metric says the answer is overstated instead of pretending.
def roce(row, minority_threshold_share=0.01):
    capital_employed = row.capital_employed
    # EBIT is a flow against a balance sheet position, so a long period is
    # annualised for the same reason as in ROE.
    annual_ebit = annualise(row.ebit, row)
    value = safe_divide(annual_ebit, capital_employed)

    inputs = {"ebit": round(row.ebit, 2),
              "annualised_ebit": round(annual_ebit, 2),
              "total_equity": row.total_equity,
              "total_debt": row.total_debt,
              "minority_interest": row.minority_interest,
              "capital_employed": round(capital_employed, 2),
              "period_months": float(row.months)}

    note = period_note(row)
    if value is None:
        note = join_notes(note,
                          f"n/m: capital employed is {capital_employed:,.0f}")
    elif (row.minority_interest is None
            and minority_share_of_profit(row) > minority_threshold_share):
        note = join_notes(
            note,
            "overstated: this company shares profit with minorities but no "
            "balance sheet minority interest has been supplied, so capital "
            "employed is too small")

    source = row_source(row)
    if row.field_sources.get("minority_interest"):
        source = f"{source}; minority interest: {row.field_sources['minority_interest']}"

    return metric(
        "roce", "ROCE", None if value is None else value * 100, "%", row.label,
        "EBIT / (Equity + Debt + Minority Interest) x 100",
        inputs, source, note=note,
    )


# ---------------------------------------------------------------------------
# Balance sheet
# ---------------------------------------------------------------------------


# Debt to equity = Total Debt / Equity, as a multiple.
def debt_to_equity(row):
    value = safe_divide(row.total_debt, row.total_equity)
    return metric(
        "debt_to_equity", "Debt / equity", value, "x", row.label,
        "Total Debt / Shareholders' Equity",
        {"total_debt": row.total_debt, "total_equity": row.total_equity},
        row_source(row),
        note=None if value is not None else
        "n/m: equity is zero or negative, so the ratio cannot be read",
    )


# Interest coverage = EBIT / Interest Expense, as a multiple.
# A company with no interest cost has infinite coverage, which is not a number;
# it returns "n/m" with a note rather than a very large figure that would be
# averaged into a score later.
def interest_coverage(row):
    if row.interest == 0:
        return metric(
            "interest_coverage", "Interest coverage", None, "x", row.label,
            "EBIT / Interest Expense",
            {"ebit": round(row.ebit, 2), "interest": row.interest},
            row_source(row),
            note="n/m: no interest cost, so coverage is unbounded",
        )
    value = safe_divide(row.ebit, row.interest)
    return metric(
        "interest_coverage", "Interest coverage", value, "x", row.label,
        "EBIT / Interest Expense",
        {"ebit": round(row.ebit, 2), "interest": row.interest},
        row_source(row),
    )


# Net debt = Total Debt - Cash, in Rs crore. Negative means net cash.
def net_debt(row):
    value = row.total_debt - row.cash
    return metric(
        "net_debt", "Net debt", value, "Rs cr", row.label,
        "Total Debt - Cash and Bank",
        {"total_debt": row.total_debt, "cash": row.cash}, row_source(row),
        note=None if value > 0 else
        f"net cash of Rs {abs(value):,.0f} cr rather than net debt",
    )


# ---------------------------------------------------------------------------
# Cash quality
# ---------------------------------------------------------------------------


# Cash conversion = Operating Cash Flow / Net Profit, as a multiple.
# Undefined for a loss-making year: dividing cash by a loss gives a number
# whose sign says nothing about cash quality.
def cash_conversion(row):
    value = safe_divide(row.operating_cash_flow, row.net_profit)
    return metric(
        "cash_conversion", "Cash conversion", value, "x", row.label,
        "Operating Cash Flow / Net Profit",
        {"operating_cash_flow": row.operating_cash_flow,
         "net_profit": row.net_profit},
        row_source(row),
        note=None if value is not None else
        "n/m: net profit is zero or negative, so the ratio says nothing about "
        "cash quality",
    )


# Free cash flow = Operating Cash Flow - Capex, in Rs crore.
# Capex is derived from the change in fixed assets (Step 2), so a year where
# the asset base moved for an accounting reason carries that warning here too.
def free_cash_flow(row):
    value = row.free_cash_flow
    # A level figure, left as the period reports it rather than annualised: it
    # is a statement of how much cash the period actually threw off. The note
    # says how long that period was.
    note = None if row.is_full_year else \
        f"{row.label} covers {row.months} months, not 12"
    if value is None:
        note = join_notes(note, "n/m: capex is unknown for this year, so free "
                                "cash flow cannot be computed")
    elif "capex" in row.derived:
        note = join_notes(note, "capex is derived from the change in fixed "
                                "assets, not read from a cash flow row")
    return metric(
        "free_cash_flow", "Free cash flow", value, "Rs cr", row.label,
        "Operating Cash Flow - Capex",
        {"operating_cash_flow": row.operating_cash_flow, "capex": row.capex},
        row_source(row), note=note,
    )


# Debtor days = Debtors / Revenue x 365.
def debtor_days(row):
    # The 365 assumes revenue covers a year, so a long period's revenue is
    # annualised first or the answer comes out a quarter too low.
    annual_revenue = annualise(row.revenue, row)
    value = safe_divide(row.debtors, annual_revenue)
    note = period_note(row)
    return metric(
        "debtor_days", "Debtor days", None if value is None else value * 365,
        "days", row.label, "Debtors / Annual Revenue x 365",
        {"debtors": row.debtors, "revenue": row.revenue,
         "annualised_revenue": round(annual_revenue, 2),
         "period_months": float(row.months)},
        row_source(row),
        note=join_notes(note, None if value is not None else "n/m: no revenue"),
    )


# ---------------------------------------------------------------------------
# Valuation (needs a price)
# ---------------------------------------------------------------------------


# Enterprise value = Market Cap + Debt - Cash + Minority Interest, in Rs crore.
# Minority interest is added for the same reason as in ROCE: EBITDA includes
# all of a partly-owned subsidiary, so the value being compared with it has to
# include the whole of that subsidiary too.
def enterprise_value(row, market_cap):
    return (market_cap + row.total_debt - row.cash
            + (row.minority_interest or 0.0))


# P/E = Market Cap / Net Profit, as a multiple.
# Equivalent to Price / EPS, but market cap over profit avoids rounding the
# per-share figures. Not meaningful on a loss.
def price_to_earnings(row, market_cap, period=None, price=None):
    annual_profit = annualise(row.net_profit, row)
    value = safe_divide(market_cap, annual_profit)
    return metric(
        "pe", "P/E", value, "x", period or row.label,
        "Market Cap / Net Profit",
        {"market_cap": round(market_cap, 2), "net_profit": row.net_profit,
         "annualised_net_profit": None if annual_profit is None
         else round(annual_profit, 2),
         "price": price, "period_months": float(row.months)},
        f"price: market data; earnings: {row_source(row)}",
        note=join_notes(
            period_note(row),
            None if value is not None else
            "n/m: the company made a loss, so there are no earnings to price"),
    )


# The earnings every P/E-based judgement should use:
#     clean profit = Net Profit - Exceptional Items
# when exceptional items are flagged in manual_figures.yaml (signed as they
# affect profit, so a gain is taken out and a charge put back), otherwise
# reported Net Profit. Returns (profit, note); the note says which it is.
def clean_profit(row):
    if row.exceptional_items is None:
        return row.net_profit, None
    sign = "gain" if row.exceptional_items > 0 else "charge"
    return (row.net_profit_excluding_exceptionals,
            f"earnings exclude the {row.label} exceptional {sign} of "
            f"Rs {abs(row.exceptional_items):,.0f} cr "
            f"({row.field_sources.get('exceptional_items', 'manual figure')})")


# Clean P/E = Market Cap / (Net Profit - Exceptional Items), as a multiple.
# The same as reported P/E when no exceptional item is flagged. A one-off gain
# makes the reported multiple look cheap (HUL FY26: the ice cream demerger) and
# a one-off charge makes it look dear, so every P/E-based signal in Step 5 reads
# this one; reported P/E stays beside it for the memo.
def price_to_earnings_clean(row, market_cap, period=None, price=None):
    profit, note = clean_profit(row)
    annual_profit = annualise(profit, row)
    value = safe_divide(market_cap, annual_profit)
    return metric(
        "pe_clean", "P/E excl. exceptionals", value, "x", period or row.label,
        "Market Cap / (Net Profit - Exceptional Items)",
        {"market_cap": round(market_cap, 2), "net_profit": row.net_profit,
         "exceptional_items": row.exceptional_items,
         "clean_net_profit": round(profit, 2),
         "annualised_clean_net_profit": None if annual_profit is None
         else round(annual_profit, 2),
         "price": price, "period_months": float(row.months)},
        f"price: market data; earnings: {row_source(row)}",
        note=join_notes(
            note or "no exceptional items flagged, so the same as reported P/E",
            period_note(row),
            None if value is not None else
            "n/m: no positive clean earnings to price"),
    )


# EV / EBITDA = (Market Cap + Debt - Cash + Minority Interest) / EBITDA.
def ev_to_ebitda(row, market_cap, period=None):
    ev = enterprise_value(row, market_cap)
    annual_ebitda = annualise(row.ebitda, row)
    value = safe_divide(ev, annual_ebitda)
    source = f"price: market data; financials: {row_source(row)}"
    if row.field_sources.get("minority_interest"):
        source += f"; minority interest: {row.field_sources['minority_interest']}"
    return metric(
        "ev_ebitda", "EV / EBITDA", value, "x", period or row.label,
        "(Market Cap + Debt - Cash + Minority Interest) / EBITDA",
        {"market_cap": round(market_cap, 2), "total_debt": row.total_debt,
         "cash": row.cash, "minority_interest": row.minority_interest,
         "enterprise_value": round(ev, 2), "ebitda": row.ebitda,
         "annualised_ebitda": round(annual_ebitda, 2),
         "period_months": float(row.months)},
        source,
        note=join_notes(
            period_note(row),
            None if value is not None else "n/m: EBITDA is zero or negative"),
    )


# P/B = Market Cap / Shareholders' Equity, as a multiple.
def price_to_book(row, market_cap, period=None):
    value = safe_divide(market_cap, row.total_equity)
    return metric(
        "pb", "P/B", value, "x", period or row.label,
        "Market Cap / Shareholders' Equity",
        {"market_cap": round(market_cap, 2), "total_equity": row.total_equity},
        f"price: market data; book value: {row_source(row)}",
        note=None if value is not None else
        "n/m: net worth is zero or negative",
    )


# Dividend yield = Dividend Amount / Market Cap x 100.
# The dividend is the total paid for the year in Rs crore, so dividing by
# market cap gives the yield directly.
def dividend_yield(row, market_cap, period=None):
    annual_dividend = annualise(row.dividend_amount, row)
    value = safe_divide(annual_dividend, market_cap)
    return metric(
        "dividend_yield", "Dividend yield",
        None if value is None else value * 100, "%", period or row.label,
        "Dividend Amount / Market Cap x 100",
        {"dividend_amount": row.dividend_amount,
         "annualised_dividend": None if annual_dividend is None
         else round(annual_dividend, 2),
         "market_cap": round(market_cap, 2),
         "period_months": float(row.months)},
        f"price: market data; dividend: {row_source(row)}",
        note=join_notes(
            period_note(row),
            None if value is not None else
            "n/m: no dividend figure for this year"),
    )


# P/E at the end of a past financial year, using Screener's own year-end price:
#     historical P/E = Year End Price x Shares Outstanding / Net Profit
# This is what Step 4 compares today's multiple against, so "expensive" means
# expensive relative to the company's own history rather than to a guess.
def historical_pe(row):
    if row.year_end_price is None:
        return metric(
            "historical_pe", "P/E at year end", None, "x", row.label,
            "Year End Price x Shares / Net Profit",
            {"year_end_price": None, "shares_outstanding": row.shares_outstanding,
             "net_profit": row.net_profit},
            row_source(row),
            note="n/m: the export has no year-end price for this year",
        )
    market_cap = row.year_end_price * row.shares_outstanding
    annual_profit = annualise(row.net_profit, row)
    value = safe_divide(market_cap, annual_profit)
    return metric(
        "historical_pe", "P/E at year end", value, "x", row.label,
        "Year End Price x Shares Outstanding / Net Profit",
        {"year_end_price": row.year_end_price,
         "shares_outstanding": row.shares_outstanding,
         "market_cap_at_year_end": round(market_cap, 2),
         "net_profit": row.net_profit,
         "annualised_net_profit": None if annual_profit is None
         else round(annual_profit, 2),
         "period_months": float(row.months)},
        row_source(row),
        note=join_notes(
            period_note(row),
            None if value is not None else
            "n/m: the company made a loss, so there are no earnings to price"),
    )


# Clean historical P/E = Year End Price x Shares / (Net Profit - Exceptional
# Items), for the own-history comparison. The same as historical_pe in any year
# with no exceptional item flagged.
def historical_pe_clean(row):
    profit, note = clean_profit(row)
    if row.year_end_price is None:
        return metric(
            "historical_pe_clean", "P/E at year end, excl. exceptionals", None,
            "x", row.label,
            "Year End Price x Shares / (Net Profit - Exceptional Items)",
            {"year_end_price": None, "clean_net_profit": profit},
            row_source(row),
            note="n/m: the export has no year-end price for this year")
    market_cap = row.year_end_price * row.shares_outstanding
    annual_profit = annualise(profit, row)
    value = safe_divide(market_cap, annual_profit)
    return metric(
        "historical_pe_clean", "P/E at year end, excl. exceptionals", value,
        "x", row.label,
        "Year End Price x Shares Outstanding / (Net Profit - Exceptional Items)",
        {"year_end_price": row.year_end_price,
         "shares_outstanding": row.shares_outstanding,
         "market_cap_at_year_end": round(market_cap, 2),
         "net_profit": row.net_profit,
         "exceptional_items": row.exceptional_items,
         "clean_net_profit": round(profit, 2),
         "period_months": float(row.months)},
        row_source(row),
        note=join_notes(
            note, period_note(row),
            None if value is not None else "n/m: no positive clean earnings"),
    )


# Earnings per share, in Rs.
def earnings_per_share(row):
    return metric(
        "eps", "EPS", eps(row), "Rs", row.label,
        "Net Profit / Shares Outstanding",
        {"net_profit": row.net_profit,
         "shares_outstanding": row.shares_outstanding},
        row_source(row),
    )


# ---------------------------------------------------------------------------
# Everything at once
# ---------------------------------------------------------------------------

# The per-year ratios, in the order the memo shows them. Each entry takes
# (row, previous_row, options) so the few that need a threshold from config can
# have it without every ratio growing an argument list.
PER_YEAR = [
    lambda row, previous, options: ebitda_margin(row),
    lambda row, previous, options: net_margin(row),
    lambda row, previous, options: roe(row, previous),
    lambda row, previous, options: roce(row, options["minority_threshold_share"]),
    lambda row, previous, options: debt_to_equity(row),
    lambda row, previous, options: interest_coverage(row),
    lambda row, previous, options: net_debt(row),
    lambda row, previous, options: cash_conversion(row),
    lambda row, previous, options: free_cash_flow(row),
    lambda row, previous, options: debtor_days(row),
    lambda row, previous, options: earnings_per_share(row),
    lambda row, previous, options: historical_pe(row),
    lambda row, previous, options: historical_pe_clean(row),
]


# Computes every metric for one company.
#
# `price` is the Step 2 price snapshot and may be None - the ratios that need a
# market price are then skipped rather than guessed, and a note says so.
# `window` is the number of years the memo looks at, from assumptions.yaml.
# `cagr_years` is which CAGRs to compute, 3 and 5 by default.
def compute_all(table, price=None, window=5, cagr_years=(3, 5),
                computed_on=None, minority_threshold_share=0.01,
                beta_inputs=None):
    metrics = []
    notes = []
    options = {"minority_threshold_share": minority_threshold_share}

    # Beta, when the price histories needed to regress it were supplied.
    # `beta_inputs` is {company_prices, index_prices, settings, period, source}.
    if beta_inputs:
        raw, adjusted, details = compute_beta(
            beta_inputs["company_prices"], beta_inputs["index_prices"],
            beta_inputs["settings"])
        clamped = adjusted
        if adjusted is not None:
            clamped = max(beta_inputs["settings"]["min_beta"],
                          min(beta_inputs["settings"]["max_beta"], adjusted))
        metrics.extend(beta_metrics(
            table.ticker, raw, adjusted, clamped, details,
            beta_inputs["settings"], beta_inputs["period"],
            beta_inputs["source"]))
        if raw is None:
            notes.append(f"Beta could not be computed: {details.get('reason')}")

    # Growth over the longest span the file allows, which matters because a
    # 5-year window can start in an abnormal year. Maruti's 5-year revenue CAGR
    # is 21% from a COVID-depressed FY21 base; over the full file it is 12%.
    rows = table.years
    if len(rows) >= 4:
        full_span = len(rows) - 1
        metrics.append(growth_metric(
            table, "revenue_cagr_full", f"Revenue CAGR {full_span}y (full file)",
            lambda row: row.revenue, full_span))
        metrics.append(growth_metric(
            table, "profit_cagr_full", f"Net profit CAGR {full_span}y (full file)",
            lambda row: row.net_profit, full_span))

    # Growth, over the whole window
    for years in cagr_years:
        metrics.append(growth_metric(
            table, f"revenue_cagr_{years}y", f"Revenue CAGR {years}y",
            lambda row: row.revenue, years))
        metrics.append(growth_metric(
            table, f"profit_cagr_{years}y", f"Net profit CAGR {years}y",
            lambda row: row.net_profit, years))
        metrics.append(growth_metric(
            table, f"eps_cagr_{years}y", f"EPS CAGR {years}y", eps, years))

    # Last-year growth, which the "growth slowing" rule needs in Step 5
    rows = table.years
    if len(rows) >= 2:
        last, before = rows[-1], rows[-2]
        # Both years go on a 12-month footing first. Nestle's 15-month FY24
        # against its 12-month FY25 otherwise shows a 17% collapse in revenue
        # that never happened.
        this_year = annualise(last.revenue, last)
        last_year = annualise(before.revenue, before)
        value = safe_divide(this_year - last_year, last_year)
        metrics.append(metric(
            "revenue_growth_1y", "Revenue growth, last year",
            None if value is None else value * 100, "%",
            f"{before.label}-{last.label}",
            "(Revenue this year - Revenue last year) / Revenue last year x 100, "
            "both annualised",
            {"revenue_last_year": before.revenue,
             "revenue_this_year": last.revenue,
             "annualised_last_year": round(last_year, 2),
             "annualised_this_year": round(this_year, 2),
             "last_year_months": float(before.months),
             "this_year_months": float(last.months)},
            f"{row_source(before)}; {row_source(last)}",
            note=join_notes(
                period_note(before), period_note(last),
                None if value is not None else "n/m: no revenue in the base year"),
        ))

    # Per-year ratios, for each year of the window
    window_rows = table.last_n(window)
    for row in window_rows:
        index = table.years.index(row)
        previous = table.years[index - 1] if index > 0 else None
        for compute in PER_YEAR:
            metrics.append(compute(row, previous, options))

    # Valuation, at today's price, against the latest year's financials
    latest = table.latest()
    if price is not None and price.market_cap_cr:
        market_cap = price.market_cap_cr
        period = f"{latest.label} at {price.as_of}"
        metrics.append(price_to_earnings(latest, market_cap, period, price.close))
        metrics.append(price_to_earnings_clean(latest, market_cap, period,
                                               price.close))
        metrics.append(ev_to_ebitda(latest, market_cap, period))
        metrics.append(price_to_book(latest, market_cap, period))
        metrics.append(dividend_yield(latest, market_cap, period))
    else:
        notes.append("No price available, so P/E, EV/EBITDA, P/B and dividend "
                     "yield were not computed.")

    # Carry the parser's warnings through, so the memo's workings explain any
    # oddity in the inputs as well as in the ratios.
    notes.extend(table.notes)

    return MetricSet(
        ticker=table.ticker,
        company_name=table.company_name,
        computed_on=computed_on or dt.date.today(),
        window_years=window,
        metrics=metrics,
        notes=notes,
    )
