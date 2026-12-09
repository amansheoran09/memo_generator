"""
Tests for the metrics engine (Step 3).

Every formula is checked against a hand calculation on numbers simple enough to
do in your head, and every edge case from the plan (3.4) has its own test: a
CAGR out of a loss, zero interest, negative equity, unknown capex.
"""

import datetime as dt

import pytest

from src import metrics
from src.schema import FinancialYear, PriceSnapshot


# A year of round numbers, easy to check by hand. Equity 1,000, debt 400,
# cash 100, revenue 1,000, EBITDA 200, depreciation 50 so EBIT is 150.
def a_year(label="FY26", **changes):
    values = {
        "label": label,
        "fiscal_year": 2000 + int(label[2:]),
        "period_end": dt.date(2000 + int(label[2:]), 3, 31),
        "revenue": 1000.0,
        "ebitda": 200.0,
        "depreciation": 50.0,
        "interest": 30.0,
        "pbt": 120.0,
        "tax": 30.0,
        "net_profit": 90.0,
        "total_equity": 1000.0,
        "total_debt": 400.0,
        "cash": 100.0,
        "operating_cash_flow": 108.0,
        "capex": 60.0,
        "shares_outstanding": 50.0,
        "debtors": 200.0,
        "dividend_amount": 20.0,
        "year_end_price": 40.0,
        "source": "test file",
        "fetched_on": dt.date(2026, 4, 1),
        "derived": {},
    }
    values.update(changes)
    return FinancialYear(**values)


# A table-like stand-in with just the bits the metrics engine uses.
class FakeTable:
    def __init__(self, years, ticker="FAKE", name="Fake Co", notes=None):
        self.years = years
        self.ticker = ticker
        self.company_name = name
        self.notes = notes or []

    def latest(self):
        return self.years[-1]

    def last_n(self, n):
        return self.years[-n:]


# Six years where revenue doubles from 1,000 to 2,000 and profit from 90 to 180.
def a_table():
    years = []
    for i in range(6):
        factor = 2.0 ** (i / 5.0)
        years.append(a_year(
            label=f"FY{21 + i}",
            revenue=round(1000.0 * factor, 4),
            net_profit=round(90.0 * factor, 4),
            ebitda=round(200.0 * factor, 4),
        ))
    return FakeTable(years)


# ------------------------------------------------------------------- helpers


def test_cagr_matches_a_hand_calculation():
    # 100 to 200 over 5 years: 2 ^ (1/5) - 1 = 14.8698%
    assert metrics.cagr(100.0, 200.0, 5) == pytest.approx(14.8698, abs=0.0001)
    # 100 to 121 over 2 years is exactly 10%
    assert metrics.cagr(100.0, 121.0, 2) == pytest.approx(10.0, abs=1e-9)
    # No growth is zero, not None
    assert metrics.cagr(500.0, 500.0, 3) == pytest.approx(0.0)


def test_cagr_is_not_meaningful_from_a_loss():
    # The plan's rule: undefined when the starting value is <= 0, and never a
    # wrong number.
    assert metrics.cagr(-50.0, 200.0, 5) is None
    assert metrics.cagr(0.0, 200.0, 5) is None
    # Ending in a loss is undefined too - the root of a negative number is not
    # a growth rate.
    assert metrics.cagr(200.0, -50.0, 5) is None


def test_safe_divide_refuses_a_zero_or_negative_denominator():
    assert metrics.safe_divide(10.0, 2.0) == 5.0
    assert metrics.safe_divide(10.0, 0.0) is None
    assert metrics.safe_divide(10.0, -2.0) is None
    assert metrics.safe_divide(None, 2.0) is None
    # Some ratios legitimately allow a negative denominator.
    assert metrics.safe_divide(10.0, -2.0,
                               require_positive_denominator=False) == -5.0


def test_eps_is_profit_over_shares_in_rupees():
    # 90 crore of profit over 50 crore shares = Rs 1.80 a share
    assert metrics.eps(a_year()) == pytest.approx(1.80)


# ------------------------------------------------------------- profitability


def test_ebitda_margin():
    result = metrics.ebitda_margin(a_year())
    assert result.value == pytest.approx(20.0)      # 200 / 1000
    assert result.unit == "%"
    assert result.inputs == {"ebitda": 200.0, "revenue": 1000.0}
    assert result.formula == "EBITDA / Revenue x 100"
    assert result.display == "20.0%"


def test_net_margin_can_be_negative():
    assert metrics.net_margin(a_year()).value == pytest.approx(9.0)
    loss = metrics.net_margin(a_year(net_profit=-100.0))
    assert loss.value == pytest.approx(-10.0)       # a real answer, not n/m
    assert loss.note is None


def test_roe_uses_average_equity():
    previous = a_year("FY25", total_equity=800.0)
    result = metrics.roe(a_year(total_equity=1000.0), previous)
    # 90 / ((800 + 1000) / 2) = 10%
    assert result.value == pytest.approx(10.0)
    assert result.inputs["average_equity"] == pytest.approx(900.0)
    assert "average" in result.formula


def test_roe_falls_back_to_closing_equity_in_the_oldest_year():
    result = metrics.roe(a_year(total_equity=1000.0), None)
    assert result.value == pytest.approx(9.0)       # 90 / 1000
    assert "closing equity" in result.note


def test_roe_is_not_meaningful_on_negative_equity():
    result = metrics.roe(a_year(total_equity=-500.0), None)
    assert result.value is None
    assert result.display == "n/m"
    assert "negative" in result.note


def test_roce_adds_minority_interest_to_capital_employed():
    row = a_year(minority_interest=200.0,
                 field_sources={"minority_interest": "Annual report FY26"})
    result = metrics.roce(row)
    # EBIT 150 / (1000 + 400 + 200) = 9.375%
    assert result.value == pytest.approx(9.375)
    assert result.inputs["capital_employed"] == pytest.approx(1600.0)
    assert "Annual report FY26" in result.source


def test_roce_without_minority_interest_is_flagged_as_overstated():
    # The profit and loss shows profit going to minorities (15 on 90 is 17%,
    # L&T's situation), but no balance sheet figure was supplied.
    row = a_year(minority_and_associates=15.0, minority_interest=None)
    result = metrics.roce(row)
    # EBIT 150 / (1000 + 400) = 10.714%, higher than the truth
    assert result.value == pytest.approx(10.7143, abs=0.0001)
    assert "overstated" in result.note


def test_roce_is_silent_when_there_are_no_minorities():
    result = metrics.roce(a_year(minority_and_associates=0.0))
    assert result.value == pytest.approx(10.7143, abs=0.0001)
    assert result.note is None


def test_roce_ignores_a_trivial_minority_share():
    # Infosys' residual is 0.12% of net profit - rounding and a tiny
    # subsidiary, not something that moves capital employed. It must not be
    # reported as overstated.
    row = a_year(minority_and_associates=0.11, minority_interest=None)
    assert metrics.roce(row).note is None


def test_roce_ignores_associate_income():
    # A negative residual is profit added below the tax line (BEL's JVs), which
    # needs nothing added to capital employed.
    row = a_year(minority_and_associates=-15.0, minority_interest=None)
    assert metrics.roce(row).note is None


# ------------------------------------------------------------- balance sheet


def test_debt_to_equity():
    result = metrics.debt_to_equity(a_year())
    assert result.value == pytest.approx(0.4)       # 400 / 1000
    assert result.display == "0.40x"


def test_debt_to_equity_is_not_meaningful_on_negative_equity():
    result = metrics.debt_to_equity(a_year(total_equity=-100.0))
    assert result.value is None
    assert "negative" in result.note


def test_interest_coverage():
    result = metrics.interest_coverage(a_year())
    assert result.value == pytest.approx(5.0)       # EBIT 150 / 30


def test_interest_coverage_with_no_interest_is_not_a_number():
    # Infosys FY17-FY19 had no interest cost at all. Coverage is unbounded, and
    # a huge number here would be averaged into a pillar score in Step 5.
    result = metrics.interest_coverage(a_year(interest=0.0))
    assert result.value is None
    assert result.display == "n/m"
    assert "unbounded" in result.note


def test_net_debt_and_net_cash():
    assert metrics.net_debt(a_year()).value == pytest.approx(300.0)
    net_cash = metrics.net_debt(a_year(total_debt=50.0, cash=500.0))
    assert net_cash.value == pytest.approx(-450.0)
    assert "net cash" in net_cash.note


# --------------------------------------------------------------- cash quality


def test_cash_conversion():
    result = metrics.cash_conversion(a_year())
    assert result.value == pytest.approx(1.2)       # 108 / 90


def test_cash_conversion_is_not_meaningful_in_a_loss_year():
    result = metrics.cash_conversion(a_year(net_profit=-50.0))
    assert result.value is None
    assert "cash quality" in result.note


def test_free_cash_flow():
    result = metrics.free_cash_flow(a_year())
    assert result.value == pytest.approx(48.0)      # 108 - 60
    assert result.display == "48"


def test_free_cash_flow_is_unknown_when_capex_is_unknown():
    result = metrics.free_cash_flow(a_year(capex=None))
    assert result.value is None
    assert "capex is unknown" in result.note


def test_free_cash_flow_says_when_capex_was_derived():
    result = metrics.free_cash_flow(a_year(derived={"capex": "a formula"}))
    assert result.value == pytest.approx(48.0)
    assert "derived" in result.note


def test_debtor_days():
    result = metrics.debtor_days(a_year())
    assert result.value == pytest.approx(73.0)      # 200 / 1000 x 365
    assert result.display == "73 days"


# ----------------------------------------------------------------- valuation


def test_price_to_earnings():
    result = metrics.price_to_earnings(a_year(), market_cap=1800.0)
    assert result.value == pytest.approx(20.0)      # 1800 / 90
    assert result.display == "20.00x"


def test_price_to_earnings_is_not_meaningful_on_a_loss():
    result = metrics.price_to_earnings(a_year(net_profit=-10.0), market_cap=1800.0)
    assert result.value is None
    assert "loss" in result.note


def test_enterprise_value_includes_minority_interest():
    row = a_year(minority_interest=250.0)
    # 1800 + 400 - 100 + 250
    assert metrics.enterprise_value(row, 1800.0) == pytest.approx(2350.0)
    # Without a figure it is just market cap + debt - cash
    assert metrics.enterprise_value(a_year(), 1800.0) == pytest.approx(2100.0)


def test_ev_to_ebitda():
    result = metrics.ev_to_ebitda(a_year(), market_cap=1800.0)
    assert result.value == pytest.approx(10.5)      # 2100 / 200
    assert result.inputs["enterprise_value"] == pytest.approx(2100.0)


def test_price_to_book():
    result = metrics.price_to_book(a_year(), market_cap=1800.0)
    assert result.value == pytest.approx(1.8)       # 1800 / 1000


def test_dividend_yield():
    result = metrics.dividend_yield(a_year(), market_cap=1800.0)
    assert result.value == pytest.approx(1.1111, abs=0.0001)   # 20 / 1800


def test_historical_pe_uses_the_year_end_price():
    result = metrics.historical_pe(a_year())
    # 40 x 50 crore shares = 2,000 market cap, over 90 profit
    assert result.value == pytest.approx(22.2222, abs=0.0001)
    assert result.inputs["market_cap_at_year_end"] == pytest.approx(2000.0)


def test_historical_pe_without_a_year_end_price():
    result = metrics.historical_pe(a_year(year_end_price=None))
    assert result.value is None
    assert "no year-end price" in result.note


# ------------------------------------------------------------------- growth


def test_revenue_cagr_over_five_years():
    table = a_table()
    result = metrics.growth_metric(table, "revenue_cagr_5y", "Revenue CAGR 5y",
                                   lambda row: row.revenue, 5)
    # Revenue doubles over 5 years by construction, so roughly 2^(1/5) - 1.
    # The exponent is the elapsed time between the two period ends rather than
    # the label difference, so it is 4.999 years, not exactly 5.
    assert result.value == pytest.approx(14.87, abs=0.01)
    assert result.period == "FY21-FY26"
    assert result.inputs["years_elapsed"] == pytest.approx(5.0, abs=0.01)


def test_three_year_cagr_uses_the_right_base_year():
    table = a_table()
    result = metrics.growth_metric(table, "revenue_cagr_3y", "Revenue CAGR 3y",
                                   lambda row: row.revenue, 3)
    assert result.period == "FY23-FY26"
    start_row, end_row = table.years[-4], table.years[-1]
    elapsed = metrics.years_between(start_row, end_row)
    assert result.value == pytest.approx(
        ((end_row.revenue / start_row.revenue) ** (1 / elapsed) - 1) * 100,
        abs=1e-6)


def test_cagr_is_not_meaningful_without_enough_years():
    table = FakeTable([a_year("FY25"), a_year("FY26")])
    result = metrics.growth_metric(table, "revenue_cagr_5y", "Revenue CAGR 5y",
                                   lambda row: row.revenue, 5)
    assert result.value is None
    assert "2 years" in result.note


def test_cagr_from_a_loss_making_year_reports_n_m():
    years = [a_year(f"FY{21 + i}") for i in range(6)]
    years[0] = a_year("FY21", net_profit=-100.0)
    table = FakeTable(years)
    result = metrics.growth_metric(table, "profit_cagr_5y", "Net profit CAGR 5y",
                                   lambda row: row.net_profit, 5)
    assert result.value is None
    assert result.display == "n/m"
    assert "positive" in result.note


# ------------------------------------------- a company that changed year end


# Nestle India's shape: a December year end, then a 15-month period to March
# 2024, then ordinary March years. Revenue runs at 1,000 a year, so the
# 15-month period reports 1,250 - and nothing really grew at all.
def a_table_with_a_changed_year_end():
    years = [
        a_year(label="FY22", period_end=dt.date(2021, 12, 31), period_months=12,
               revenue=1000.0, net_profit=90.0, ebitda=200.0, debtors=200.0,
               dividend_amount=20.0),
        a_year(label="FY23", period_end=dt.date(2022, 12, 31), period_months=12,
               revenue=1000.0, net_profit=90.0, ebitda=200.0, debtors=200.0,
               dividend_amount=20.0),
        # 15 months: every flow is a quarter bigger, the balance sheet is not
        a_year(label="FY24", period_end=dt.date(2024, 3, 31), period_months=15,
               revenue=1250.0, net_profit=112.5, ebitda=250.0, debtors=200.0,
               depreciation=62.5, interest=37.5, pbt=150.0, tax=37.5,
               operating_cash_flow=135.0, dividend_amount=25.0),
        a_year(label="FY25", period_end=dt.date(2025, 3, 31), period_months=12,
               revenue=1000.0, net_profit=90.0, ebitda=200.0, debtors=200.0,
               dividend_amount=20.0),
        a_year(label="FY26", period_end=dt.date(2026, 3, 31), period_months=12,
               revenue=1000.0, net_profit=90.0, ebitda=200.0, debtors=200.0,
               dividend_amount=20.0),
    ]
    return FakeTable(years)


def test_period_length_properties():
    long_year = a_year(period_months=15)
    assert long_year.months == 15
    assert not long_year.is_full_year
    assert long_year.annual_factor == pytest.approx(0.8)

    normal = a_year(period_months=12)
    assert normal.is_full_year
    assert normal.annual_factor == pytest.approx(1.0)

    # Unknown length counts as a full year - the file offers nothing better.
    unknown = a_year(period_months=None)
    assert unknown.months == 12
    assert unknown.is_full_year


def test_a_fifteen_month_year_does_not_inflate_roe():
    table = a_table_with_a_changed_year_end()
    long_year = table.years[2]
    previous = table.years[1]

    result = metrics.roe(long_year, previous)
    # 112.5 of profit over 15 months is 90 a year, so ROE must match the
    # ordinary years rather than coming out a quarter higher.
    assert result.value == pytest.approx(9.0)
    assert result.inputs["annualised_net_profit"] == pytest.approx(90.0)
    assert "15 months" in result.note

    ordinary = metrics.roe(table.years[4], table.years[3])
    assert result.value == pytest.approx(ordinary.value)


def test_a_fifteen_month_year_does_not_inflate_roce():
    table = a_table_with_a_changed_year_end()
    result = metrics.roce(table.years[2])
    ordinary = metrics.roce(table.years[4])
    assert result.value == pytest.approx(ordinary.value)
    assert "15 months" in result.note


def test_margins_need_no_adjustment_for_a_long_period():
    # Both halves of a margin come from the same period, so the adjustment
    # would cancel. The figures must be left exactly as reported.
    table = a_table_with_a_changed_year_end()
    long_year, ordinary = table.years[2], table.years[4]
    assert metrics.ebitda_margin(long_year).value == pytest.approx(
        metrics.ebitda_margin(ordinary).value)
    assert metrics.ebitda_margin(long_year).inputs["ebitda"] == 250.0


def test_debtor_days_use_annualised_revenue():
    table = a_table_with_a_changed_year_end()
    result = metrics.debtor_days(table.years[2])
    # 200 of debtors against 1,000 of annual revenue is 73 days, the same as
    # every other year; against 15 months of revenue it would read 58 days.
    assert result.value == pytest.approx(73.0)
    assert metrics.debtor_days(table.years[4]).value == pytest.approx(73.0)


def test_one_year_growth_ignores_the_period_change():
    table = a_table_with_a_changed_year_end()
    result = metrics.compute_all(table, price=None, window=5).get("revenue_growth_1y")
    # FY25 to FY26 is 1,000 to 1,000: flat.
    assert result.value == pytest.approx(0.0)

    # And the fake collapse from the 15-month year to the next 12-month year
    # must come out flat too, not minus 20%.
    shorter = FakeTable(table.years[:4])
    result = metrics.compute_all(shorter, price=None, window=5).get("revenue_growth_1y")
    assert result.value == pytest.approx(0.0)
    assert "15 months" in result.note


def test_cagr_uses_elapsed_time_not_label_difference():
    table = a_table_with_a_changed_year_end()
    result = metrics.growth_metric(table, "revenue_cagr_4y", "Revenue CAGR 4y",
                                   lambda row: row.revenue, 4)
    # FY22 ends Dec 2021 and FY26 ends Mar 2026: 4.25 years, not 4. Revenue is
    # flat throughout, so the answer is zero either way, but the exponent has
    # to show the real elapsed time.
    assert result.inputs["years_elapsed"] == pytest.approx(4.25, abs=0.02)
    assert result.value == pytest.approx(0.0)
    assert "actually elapsed" in result.note


def test_a_long_period_is_reported_on_free_cash_flow_but_not_adjusted():
    table = a_table_with_a_changed_year_end()
    result = metrics.free_cash_flow(table.years[2])
    # A level figure: 135 of operating cash flow less 60 of capex, as reported.
    assert result.value == pytest.approx(75.0)
    assert "15 months" in result.note


# ------------------------------------------------------------------- beta


# Daily closes built so that weekly returns are exactly `multiple` times the
# index's, which makes the expected beta known in advance.
def prices_tracking_an_index(index_weekly_returns, multiple=1.0, start=100.0):
    import pandas as pd

    rows = []
    level = start
    day = dt.date(2023, 1, 6)                   # a Friday
    rows.append({"date": day, "close": level})
    for weekly in index_weekly_returns:
        day = day + dt.timedelta(days=7)
        level = level * (1 + weekly * multiple)
        rows.append({"date": day, "close": level})
    return pd.DataFrame(rows)


def a_beta_settings(**changes):
    values = {"window_years": 3, "frequency": "weekly", "index_symbol": "^NSEI",
              "index_name": "Nifty 50", "blume_weight": 0.67,
              "min_beta": 0.3, "max_beta": 2.5}
    values.update(changes)
    return values


# 120 weeks of index moves, alternating so there is real variance.
def index_weekly_returns():
    return [0.01 if i % 2 == 0 else -0.008 for i in range(120)]


def test_beta_of_a_company_that_moves_with_the_index_is_one():
    moves = index_weekly_returns()
    index = prices_tracking_an_index(moves, 1.0)
    company = prices_tracking_an_index(moves, 1.0)

    raw, adjusted, details = metrics.compute_beta(company, index,
                                                  a_beta_settings())
    assert raw == pytest.approx(1.0, abs=0.02)
    # Blume: 0.67 x 1 + 0.33 = 1
    assert adjusted == pytest.approx(1.0, abs=0.02)
    assert details["observations"] > 100


def test_beta_of_a_company_that_moves_twice_as_much():
    moves = index_weekly_returns()
    index = prices_tracking_an_index(moves, 1.0)
    company = prices_tracking_an_index(moves, 2.0)

    raw, adjusted, details = metrics.compute_beta(company, index,
                                                  a_beta_settings())
    assert raw == pytest.approx(2.0, abs=0.05)
    # Blume pulls it back towards 1: 0.67 x 2 + 0.33 = 1.67
    assert adjusted == pytest.approx(0.67 * raw + 0.33, abs=1e-9)
    assert adjusted < raw


def test_the_blume_adjustment_pulls_a_low_beta_up():
    moves = index_weekly_returns()
    index = prices_tracking_an_index(moves, 1.0)
    company = prices_tracking_an_index(moves, 0.4)

    raw, adjusted, details = metrics.compute_beta(company, index,
                                                  a_beta_settings())
    assert raw == pytest.approx(0.4, abs=0.02)
    assert adjusted > raw
    assert adjusted == pytest.approx(0.67 * raw + 0.33, abs=1e-9)


def test_beta_needs_enough_overlapping_returns():
    moves = [0.01, -0.01, 0.02]                 # four prices, three returns
    index = prices_tracking_an_index(moves, 1.0)
    company = prices_tracking_an_index(moves, 1.0)

    raw, adjusted, details = metrics.compute_beta(company, index,
                                                  a_beta_settings())
    assert raw is None
    assert "fewer than" in details["reason"]


def test_beta_metrics_keep_the_working():
    moves = index_weekly_returns()
    index = prices_tracking_an_index(moves, 1.0)
    company = prices_tracking_an_index(moves, 1.5)
    settings = a_beta_settings()

    raw, adjusted, details = metrics.compute_beta(company, index, settings)
    results = metrics.beta_metrics("FAKE", raw, adjusted, adjusted, details,
                                   settings, "3y weekly returns", "test source")

    by_key = {m.key: m for m in results}
    assert by_key["beta_raw"].value == pytest.approx(raw)
    assert by_key["beta_adjusted"].value == pytest.approx(adjusted)
    assert "covariance" in by_key["beta_raw"].formula
    assert "Blume" in by_key["beta_adjusted"].formula
    # The numbers behind the regression travel with the metric.
    assert by_key["beta_raw"].inputs["observations"] > 100
    assert "index_variance" in by_key["beta_raw"].inputs


def test_a_beta_outside_the_band_is_clamped_and_reported():
    settings = a_beta_settings(max_beta=1.2)
    results = metrics.beta_metrics("FAKE", 2.0, 1.67, 1.2,
                                   {"observations": 150.0}, settings,
                                   "3y weekly", "test")
    adjusted = [m for m in results if m.key == "beta_adjusted"][0]
    assert adjusted.value == pytest.approx(1.2)
    assert "clamped" in adjusted.note


def test_compute_all_includes_beta_when_prices_are_supplied():
    moves = index_weekly_returns()
    result = metrics.compute_all(
        a_table(), price=a_price(), window=5,
        beta_inputs={"company_prices": prices_tracking_an_index(moves, 1.2),
                     "index_prices": prices_tracking_an_index(moves, 1.0),
                     "settings": a_beta_settings(),
                     "period": "3y weekly returns",
                     "source": "test"})
    assert result.get("beta_raw").value == pytest.approx(1.2, abs=0.03)
    assert result.get("beta_adjusted") is not None


def test_compute_all_skips_beta_when_no_prices_are_supplied():
    result = metrics.compute_all(a_table(), price=a_price(), window=5)
    assert result.get("beta_raw") is None


# -------------------------------------------------------------- everything


def a_price(market_cap=1800.0):
    return PriceSnapshot(
        ticker="FAKE", yahoo_symbol="FAKE.NS", as_of=dt.date(2026, 12, 8),
        close=36.0, shares_outstanding_cr=50.0, market_cap_cr=market_cap,
        source="test", fetched_on=dt.date(2026, 12, 8),
    )


def test_compute_all_covers_every_year_and_ratio():
    result = metrics.compute_all(a_table(), price=a_price(), window=5)

    # Five years of per-year ratios
    assert len(result.series("roe")) == 5
    assert [m.period for m in result.series("roe")] == \
        ["FY22", "FY23", "FY24", "FY25", "FY26"]

    # Growth over both horizons
    for key in ("revenue_cagr_3y", "revenue_cagr_5y", "profit_cagr_5y",
                "eps_cagr_5y", "revenue_growth_1y"):
        assert result.get(key) is not None, key

    # Valuation at today's price
    assert result.get("pe").value == pytest.approx(1800.0 / a_table().latest().net_profit)
    assert result.get("ev_ebitda") is not None
    assert result.get("pb") is not None
    assert result.get("dividend_yield") is not None


def test_compute_all_skips_valuation_without_a_price():
    result = metrics.compute_all(a_table(), price=None, window=5)
    assert result.get("pe") is None
    assert any("No price available" in note for note in result.notes)
    # Everything that does not need a price is still there
    assert result.get("roe", "FY26") is not None


def test_fact_ids_are_unique_and_readable():
    result = metrics.compute_all(a_table(), price=a_price(), window=5)
    ids = [m.fact_id for m in result.metrics]
    assert len(ids) == len(set(ids)), "fact ids must be unique"
    assert "roe_fy26" in ids
    assert "ebitda_margin_fy24" in ids
    assert result.by_fact_id()["roe_fy26"].name == "ROE"


def test_every_metric_carries_its_formula_inputs_and_source():
    result = metrics.compute_all(a_table(), price=a_price(), window=5)
    for m in result.metrics:
        assert m.formula, m.key
        assert m.inputs, m.key
        assert m.source, m.key
        # A metric with no value must explain itself.
        if m.value is None:
            assert m.note, m.key


def test_parser_warnings_are_carried_into_the_metrics():
    table = a_table()
    table.notes = ["Blank cells read as zero: interest (FY21)"]
    result = metrics.compute_all(table, price=a_price(), window=5)
    assert any("Blank cells" in note for note in result.notes)


# ------------------------------------------------ P/E excluding exceptionals

# Clean P/E = Market Cap / (Net Profit - Exceptional Items). HUL FY26 shape:
# a gain inflates reported profit, so the clean multiple is higher.
def test_clean_pe_takes_out_an_exceptional_gain():
    row = a_year(net_profit=90.0, exceptional_items=30.0)
    clean = metrics.price_to_earnings_clean(row, market_cap=1800.0)
    assert clean.value == pytest.approx(1800.0 / 60.0)
    assert metrics.price_to_earnings(row, 1800.0).value == pytest.approx(20.0)
    assert "exceptional gain of Rs 30 cr" in clean.note


# L&T FY26 shape: a charge depresses reported profit, so clean P/E is lower.
def test_clean_pe_puts_back_an_exceptional_charge():
    row = a_year(net_profit=90.0, exceptional_items=-10.0)
    clean = metrics.price_to_earnings_clean(row, market_cap=1800.0)
    assert clean.value == pytest.approx(1800.0 / 100.0)
    assert "charge" in clean.note


def test_clean_pe_equals_reported_with_no_exceptional_items():
    row = a_year()
    assert metrics.price_to_earnings_clean(row, 1800.0).value == \
        pytest.approx(metrics.price_to_earnings(row, 1800.0).value)
    assert "same as reported" in metrics.price_to_earnings_clean(row, 1800.0).note


def test_clean_historical_pe():
    row = a_year(net_profit=90.0, exceptional_items=30.0, year_end_price=40.0)
    # 40 x 50 shares / (90 - 30)
    assert metrics.historical_pe_clean(row).value == pytest.approx(2000.0 / 60.0)
    assert metrics.historical_pe(row).value == pytest.approx(2000.0 / 90.0)


def test_compute_all_carries_both_pes():
    result = metrics.compute_all(a_table(), price=a_price(), window=5)
    assert result.get("pe_clean") is not None
    assert len(result.series("historical_pe_clean")) == 5
