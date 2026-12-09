"""Step 5.1: each red-flag rule, at and either side of its threshold, and
with its inputs missing."""

import pytest

from src import rules
from tests.scoring_helpers import (a_metric, a_peer_comparison, a_valuation, conversion,
                                   healthy_metrics, per_year, some_peers)


def flags_config(assumptions, rule):
    return assumptions["red_flags"][rule]


# --- profit without cash ---------------------------------------------------

def test_profit_without_cash_is_pooled_and_medium(assumptions):
    # BEL's pattern: 1.17 + 0.11 + 0.25 over equal profits = 0.51x pooled.
    # One good year no longer hides two very weak ones.
    ms = healthy_metrics(cash_conversion=conversion(
        [1.0, 1.0, 1.17, 0.11, 0.25]))
    flag = rules.profit_without_cash(ms, flags_config(assumptions,
                                                      "profit_without_cash"))
    assert flag.triggered and flag.severity == "medium"
    assert flag.numbers["pooled_conversion"] == 0.51
    # the per-year figures stay in the output
    assert flag.numbers["FY25"] == 0.11 and "0.11x (FY25)" in flag.reason


def test_profit_without_cash_weighs_years_by_profit(assumptions):
    # Two small weak years and one big strong one: 30+30+290 / 50+50+300
    # = 350 / 400 = 0.875x, clear - although two of three years are below 0.7.
    ms = healthy_metrics(cash_conversion=conversion(
        [1.0, 1.0, (30.0, 50.0), (30.0, 50.0), (290.0, 300.0)]))
    flag = rules.profit_without_cash(ms, flags_config(assumptions,
                                                      "profit_without_cash"))
    assert flag.status == "clear"
    assert flag.numbers["pooled_conversion"] == 0.875


def test_profit_without_cash_exactly_at_the_limit_is_clear(assumptions):
    ms = healthy_metrics(cash_conversion=conversion([1.0, 1.0, 0.7, 0.7, 0.7]))
    flag = rules.profit_without_cash(ms, flags_config(assumptions,
                                                      "profit_without_cash"))
    assert flag.status == "clear"


def test_profit_without_cash_not_evaluated_on_a_pooled_loss(assumptions):
    ms = healthy_metrics(cash_conversion=conversion(
        [1.0, 1.0, (50.0, -300.0), (50.0, 100.0), (50.0, 100.0)]))
    flag = rules.profit_without_cash(ms, flags_config(assumptions,
                                                      "profit_without_cash"))
    assert flag.status == "not_evaluated"
    assert "not positive" in flag.reason


# --- rising debt -------------------------------------------------------------

def test_rising_debt_level_is_high(assumptions):
    ms = healthy_metrics(debt_to_equity=per_year("debt_to_equity",
                                                 [1.6] * 5, "x"))
    flag = rules.rising_debt(ms, flags_config(assumptions, "rising_debt"))
    assert flag.triggered and flag.severity == "high"


def test_rising_debt_trend_is_medium(assumptions):
    # 0.4 -> 0.7 over two years is +75%, above the 50% limit and the floor
    ms = healthy_metrics(debt_to_equity=per_year(
        "debt_to_equity", [0.3, 0.3, 0.4, 0.5, 0.7], "x"))
    flag = rules.rising_debt(ms, flags_config(assumptions, "rising_debt"))
    assert flag.triggered and flag.severity == "medium"
    assert flag.numbers["rise"] == 0.75


def test_rising_debt_ignores_a_doubling_below_the_floor(assumptions):
    ms = healthy_metrics(debt_to_equity=per_year(
        "debt_to_equity", [0.0, 0.0, 0.05, 0.08, 0.10], "x"))
    flag = rules.rising_debt(ms, flags_config(assumptions, "rising_debt"))
    assert flag.status == "clear"


def test_rising_debt_from_nil_above_the_floor_triggers(assumptions):
    ms = healthy_metrics(debt_to_equity=per_year(
        "debt_to_equity", [0.0, 0.0, 0.0, 0.2, 0.4], "x"))
    flag = rules.rising_debt(ms, flags_config(assumptions, "rising_debt"))
    assert flag.triggered and "from nil" in flag.reason


def test_rising_debt_not_evaluated_on_negative_equity(assumptions):
    ms = healthy_metrics(debt_to_equity=per_year(
        "debt_to_equity", [0.1, 0.1, 0.1, 0.1, None], "x"))
    flag = rules.rising_debt(ms, flags_config(assumptions, "rising_debt"))
    assert flag.status == "not_evaluated"


# --- weak interest cover ------------------------------------------------------

def test_weak_interest_cover_below_three(assumptions):
    ms = healthy_metrics(interest_coverage=per_year(
        "interest_coverage", [2.9], "x", {"interest": 10.0}))
    flag = rules.weak_interest_cover(ms, flags_config(assumptions,
                                                      "weak_interest_cover"))
    assert flag.triggered and flag.severity == "high"


def test_weak_interest_cover_at_three_is_clear(assumptions):
    ms = healthy_metrics(interest_coverage=per_year(
        "interest_coverage", [3.0], "x", {"interest": 10.0}))
    flag = rules.weak_interest_cover(ms, flags_config(assumptions,
                                                      "weak_interest_cover"))
    assert flag.status == "clear"


def test_no_interest_cost_cannot_trigger_weak_cover(assumptions):
    ms = healthy_metrics(interest_coverage=per_year(
        "interest_coverage", [None], "x", {"interest": 0.0}))
    flag = rules.weak_interest_cover(ms, flags_config(assumptions,
                                                      "weak_interest_cover"))
    assert flag.status == "clear" and "No interest cost" in flag.reason


# --- shrinking margins -----------------------------------------------------------

def test_shrinking_margins_over_three_points(assumptions):
    # FY23 25.5 -> FY26 22.0 is a 3.5 point fall
    ms = healthy_metrics(ebitda_margin=per_year(
        "ebitda_margin", [26.0, 25.5, 24.0, 23.0, 22.0]))
    flag = rules.shrinking_margins(ms, flags_config(assumptions,
                                                    "shrinking_margins"))
    assert flag.triggered
    assert flag.numbers["decline_points"] == 3.5


def test_shrinking_margins_exactly_three_points_is_clear(assumptions):
    ms = healthy_metrics(ebitda_margin=per_year(
        "ebitda_margin", [26.0, 25.0, 24.0, 23.0, 22.0]))
    flag = rules.shrinking_margins(ms, flags_config(assumptions,
                                                    "shrinking_margins"))
    assert flag.status == "clear"


def test_shrinking_margins_needs_four_years(assumptions):
    ms = healthy_metrics(ebitda_margin=per_year("ebitda_margin", [25.0, 20.0]))
    flag = rules.shrinking_margins(ms, flags_config(assumptions,
                                                    "shrinking_margins"))
    assert flag.status == "not_evaluated"


# --- growth slowing ----------------------------------------------------------

def test_growth_slowing_below_half_the_cagr(assumptions):
    ms = healthy_metrics(revenue_growth_1y=[a_metric(
        "revenue_growth_1y", "FY25-FY26", 7.9)])        # half of 16 is 8
    flag = rules.growth_slowing(ms, flags_config(assumptions, "growth_slowing"))
    assert flag.triggered
    assert flag.numbers["threshold"] == 8.0


def test_growth_slowing_uses_three_year_cagr_after_an_abnormal_base(assumptions):
    # 5y CAGR 16 would set the bar at 8; the 3y CAGR of 10 sets it at 5.
    ms = healthy_metrics(
        revenue_growth_1y=[a_metric("revenue_growth_1y", "FY25-FY26", 6.0)],
        revenue_cagr_3y=[a_metric("revenue_cagr_3y", "FY23-FY26", 10.0)])
    config = flags_config(assumptions, "growth_slowing")
    assert rules.growth_slowing(ms, config).triggered
    after = rules.growth_slowing(ms, config, abnormal_base=True)
    assert after.status == "clear" and "abnormal year" in after.reason


def test_growth_slowing_not_evaluated_without_a_positive_trend(assumptions):
    ms = healthy_metrics(revenue_cagr_5y=[a_metric("revenue_cagr_5y",
                                                   "FY21-FY26", -2.0)])
    flag = rules.growth_slowing(ms, flags_config(assumptions, "growth_slowing"))
    assert flag.status == "not_evaluated"


# --- expensive vs peers --------------------------------------------------------

def peer_case(own_pe, roes=(25.0, 25.0, 25.0), growths=(15.0, 15.0, 15.0),
              tickers=None):
    peers = some_peers([20.0, 20.0, 20.0], list(roes), list(growths), tickers)
    return a_valuation(peers=a_peer_comparison(own_pe, peers))


def test_expensive_vs_peers_triggers_without_better_returns_or_growth(assumptions):
    # own P/E 27 vs median 20 (+35%); own ROE 25 and 3y growth 15 = the medians
    flag = rules.expensive_vs_peers(healthy_metrics(), peer_case(27.0),
                                    flags_config(assumptions, "expensive_vs_peers"))
    assert flag.triggered
    assert flag.numbers["premium"] == 0.35


def test_expensive_vs_peers_premium_earned_by_higher_roe(assumptions):
    flag = rules.expensive_vs_peers(healthy_metrics(),
                                    peer_case(27.0, roes=(20.0, 20.0, 20.0)),
                                    flags_config(assumptions, "expensive_vs_peers"))
    assert flag.status == "clear" and "earned by higher ROE" in flag.reason


def test_expensive_vs_peers_within_thirty_percent_is_clear(assumptions):
    flag = rules.expensive_vs_peers(healthy_metrics(), peer_case(26.0),
                                    flags_config(assumptions, "expensive_vs_peers"))
    assert flag.status == "clear"


def test_expensive_vs_peers_leaves_siemens_out_of_the_growth_leg(assumptions):
    # Siemens' low growth figure would make the company look faster than the
    # median; without it the two remaining peers grow faster than the company.
    case = peer_case(27.0, roes=(None, None, None), growths=(2.0, 20.0, 20.0),
                     tickers=["SIEMENS", "P1", "P2"])
    flag = rules.expensive_vs_peers(healthy_metrics(), case,
                                    flags_config(assumptions, "expensive_vs_peers"))
    assert flag.triggered
    assert flag.numbers["median_peer_revenue_cagr_3y"] == 20.0


def test_expensive_vs_peers_not_evaluated_without_a_median(assumptions):
    flag = rules.expensive_vs_peers(healthy_metrics(), a_valuation(peers=None),
                                    flags_config(assumptions, "expensive_vs_peers"))
    assert flag.status == "not_evaluated"


# --- receivables ---------------------------------------------------------------

def test_receivables_piling_up_over_twenty_days(assumptions):
    # BEL: 133 -> 170
    ms = healthy_metrics(debtor_days=per_year(
        "debtor_days", [120.0, 125.0, 133.0, 150.0, 170.0], "days"))
    flag = rules.receivables_piling_up(ms, flags_config(
        assumptions, "receivables_piling_up"))
    assert flag.triggered and flag.numbers["rise_days"] == 37.0


def test_receivables_rise_of_twenty_days_is_clear(assumptions):
    ms = healthy_metrics(debtor_days=per_year(
        "debtor_days", [60.0, 60.0, 60.0, 70.0, 80.0], "days"))
    flag = rules.receivables_piling_up(ms, flags_config(
        assumptions, "receivables_piling_up"))
    assert flag.status == "clear"


# --- low return on capital -------------------------------------------------------

def test_low_return_on_capital_below_the_discount_rate(assumptions):
    # L&T: ROCE 12.6% against 13.2%
    ms = healthy_metrics(roce=per_year("roce", [12.6]))
    flag = rules.low_return_on_capital(ms, a_valuation(discount_rate=0.132),
                                       flags_config(assumptions,
                                                    "low_return_on_capital"))
    assert flag.triggered and flag.numbers["discount_rate"] == 13.2


def test_low_return_on_capital_not_evaluated_without_a_dcf(assumptions):
    valuation = a_valuation()
    valuation.scenarios = {}
    flag = rules.low_return_on_capital(healthy_metrics(), valuation,
                                       flags_config(assumptions,
                                                    "low_return_on_capital"))
    assert flag.status == "not_evaluated"


# --- all together ---------------------------------------------------------------

def test_evaluate_all_returns_eight_rules_in_plan_order(assumptions):
    flags = rules.evaluate_all(healthy_metrics(), a_valuation(), assumptions)
    assert [f.rule for f in flags] == [
        "profit_without_cash", "rising_debt", "weak_interest_cover",
        "shrinking_margins", "growth_slowing", "expensive_vs_peers",
        "receivables_piling_up", "low_return_on_capital"]
    assert not any(f.triggered for f in flags)
    # No peers in the default valuation, so that one rule says so.
    assert flags[5].status == "not_evaluated"


# --- rising debt on the same basis in both years ---------------------------

def core_de(period, value, debt, cash, equity, cash_like):
    return a_metric("debt_to_equity", period, value, "x",
                    {"total_debt": debt, "cash": cash, "core_equity": equity,
                     "cash_like": cash_like})


def test_rising_debt_trend_recomputed_net_of_cash_when_bases_differ(assumptions):
    # L&T: FY26 nets treasury (-1.42x), FY24 only cash (1.06x). On cash only
    # in both: FY24 (22,812 - 4,771) / 17,053 = 1.06; FY26 (12,658 - 7,544) /
    # 17,926 = 0.285.
    ms = healthy_metrics(debt_to_equity=[
        core_de("FY24", 1.058, 22811.61, 4770.97, 17053.50, 0.0),
        core_de("FY25", 1.2, 22295.25, 4346.61, 14253.67, 0.0),
        core_de("FY26", -1.42, 12657.97, 7544.32, 17926.43, 30568.93)])
    flag = rules.rising_debt(ms, flags_config(assumptions, "rising_debt"))
    assert flag.status == "clear"
    assert "both years net of cash only" in flag.reason
    assert flag.numbers["debt_to_equity_FY26_same_basis"] == pytest.approx(
        0.285, abs=0.001)
    assert "-1.42x" in flag.reason


def test_rising_debt_not_evaluated_when_bases_cannot_be_matched(assumptions):
    ms = healthy_metrics(debt_to_equity=[
        a_metric("debt_to_equity", "FY24", 0.5, "x", {"cash_like": 0.0}),
        a_metric("debt_to_equity", "FY25", 0.5, "x", {"cash_like": 0.0}),
        a_metric("debt_to_equity", "FY26", 0.3, "x", {"cash_like": 100.0})])
    flag = rules.rising_debt(ms, flags_config(assumptions, "rising_debt"))
    assert flag.status == "not_evaluated"
    assert "different bases" in flag.reason
