"""
Small builders for the scoring tests: a MetricSet and a Valuation made directly
from numbers, so each rule and band can be tested on exactly the input that
should (or should not) trip it.
"""

import datetime as dt

from src.schema import (DcfResult, Metric, MetricSet, PeerComparison,
                        PeerMultiple, Runway, Valuation)

PERIODS = ["FY22", "FY23", "FY24", "FY25", "FY26"]


# One metric with only the fields the rules read filled in.
def a_metric(key, period, value, unit="%", inputs=None, note=None):
    return Metric(key=key, name=key, value=value, unit=unit, period=period,
                  formula="test", inputs=inputs or {}, source="test",
                  note=note)


# A per-year series ending in FY26, e.g. per_year("roe", [20, 21, 22]).
def per_year(key, values, unit="%", inputs=None):
    periods = PERIODS[-len(values):]
    return [a_metric(key, p, v, unit, inputs) for p, v in zip(periods, values)]


# A cash conversion series whose metrics carry the operating cash flow and
# net profit the pooled rule sums: net profit 100 each year, OCF = ratio x 100
# (or the explicit pairs given as (ocf, profit)).
def conversion(values):
    out = []
    for period, value in zip(PERIODS[-len(values):], values):
        ocf, profit = value if isinstance(value, tuple) else (
            None if value is None else value * 100.0, 100.0)
        ratio = value if not isinstance(value, tuple) else (
            ocf / profit if profit > 0 else None)
        out.append(a_metric("cash_conversion", period, ratio, "x",
                            {"operating_cash_flow": ocf, "net_profit": profit}))
    return out


# A healthy company: every rule clear and every band at the top unless a test
# overrides a key. `overrides` maps a key to a list of metrics (or [] to drop).
def healthy_metrics(**overrides):
    parts = {
        "revenue_cagr_5y": [a_metric("revenue_cagr_5y", "FY21-FY26", 16.0)],
        "profit_cagr_5y": [a_metric("profit_cagr_5y", "FY21-FY26", 18.0)],
        "revenue_cagr_3y": [a_metric("revenue_cagr_3y", "FY23-FY26", 15.0)],
        "profit_cagr_3y": [a_metric("profit_cagr_3y", "FY23-FY26", 15.0)],
        "revenue_cagr_full": [a_metric("revenue_cagr_full", "FY17-FY26", 12.0,
                                       inputs={"years_elapsed": 9.0})],
        "profit_cagr_full": [a_metric("profit_cagr_full", "FY17-FY26", 13.0,
                                      inputs={"years_elapsed": 9.0})],
        "revenue_growth_1y": [a_metric("revenue_growth_1y", "FY25-FY26", 15.0)],
        "ebitda_margin": per_year("ebitda_margin", [25.0, 25.5, 25.0, 25.5, 25.0]),
        "roe": per_year("roe", [25.0] * 5),
        "roce": per_year("roce", [30.0] * 5),
        "debt_to_equity": per_year("debt_to_equity", [0.1] * 5, "x"),
        "interest_coverage": per_year("interest_coverage", [50.0] * 5, "x",
                                      {"interest": 10.0}),
        "cash_conversion": conversion([1.1] * 5),
        "debtor_days": per_year("debtor_days", [60.0] * 5, "days"),
        "historical_pe": per_year("historical_pe", [30.0] * 5, "x"),
        "pe": [a_metric("pe", "FY26 at 2026-12-09", 24.0, "x")],
    }
    parts.update(overrides)
    metrics = [m for group in parts.values() for m in group]
    return MetricSet(ticker="TEST", company_name="Test Co",
                     computed_on=dt.date(2026, 12, 9), window_years=5,
                     metrics=metrics)


# A DCF result with only what the scorecard reads: the discount rate and fair value.
def a_dcf(discount_rate=0.11, fair_value=120.0):
    return DcfResult(
        scenario="base", discount_rate=discount_rate, terminal_growth=0.055,
        beta=1.0, beta_source="test", start_growth=0.1, fade_to_growth=0.08,
        fcf_margin=0.1, projections=[], present_value_of_projections=0.0,
        terminal_value=0.0, present_value_of_terminal=0.0,
        enterprise_value=0.0, net_debt=0.0, minority_interest=0.0,
        equity_value=0.0, shares_outstanding=1.0,
        fair_value_per_share=fair_value)


# Peers with the given P/Es, ROEs and 3-year revenue CAGRs.
def some_peers(pes, roes=None, growths=None, tickers=None):
    tickers = tickers or [f"P{i}" for i in range(len(pes))]
    roes = roes or [None] * len(pes)
    growths = growths or [None] * len(pes)
    return [PeerMultiple(ticker=t, company_name=t, period="FY26",
                         period_end=dt.date(2026, 3, 31), pe=pe, roe=r,
                         revenue_cagr_3y=g, source="test")
            for t, pe, r, g in zip(tickers, pes, roes, growths)]


# A valuation: price 100, base fair value 120 (+20% upside), the price needing
# 10% growth against 12% achieved, and a runway half the years achieved.
def a_valuation(price=100.0, fair_value=120.0, discount_rate=0.11,
                peers=None, implied_average_growth=0.10,
                implied_growth_outside=None, runway_years=4.5,
                runway_ceiling=None):
    runways = [Runway(label="recent pace (5y CAGR), FY21-FY26", growth=0.16,
                      years=3.0),
               Runway(label="long-run pace (full-file CAGR), FY17-FY26",
                      growth=0.12, years=runway_years, ceiling=runway_ceiling)]
    return Valuation(
        ticker="TEST", company_name="Test Co", computed_on=dt.date(2026, 12, 9),
        current_price=price,
        scenarios={"base": a_dcf(discount_rate, fair_value)},
        peers=peers,
        implied_average_growth=implied_average_growth,
        implied_growth_outside=implied_growth_outside,
        implied_growth_note=(None if implied_growth_outside is None
                             else "no growth rate explains the price"),
        runways=runways,
    )


# A peer comparison with an own P/E and the peers' figures.
def a_peer_comparison(own_pe, peers):
    import statistics
    pes = [p.pe for p in peers if p.pe is not None]
    return PeerComparison(peers=peers, own_pe=own_pe,
                          median_pe=statistics.median(pes) if len(pes) >= 2
                          else None)
