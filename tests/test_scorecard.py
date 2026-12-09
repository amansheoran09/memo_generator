"""Step 5.2 and 5.3: bands, each pillar, missing signals dropping out, the
weighted overall score and the verdict rules."""

import pytest

from src import scorecard
from src.schema import RedFlag
from tests.scoring_helpers import (a_metric, a_peer_comparison, a_valuation,
                                   healthy_metrics, per_year, some_peers)

HIGHER = {"higher_is_better": True, "bands": [[15, 10], [10, 7], [5, 4]],
          "otherwise": 1}
LOWER = {"higher_is_better": False, "bands": [[0.3, 10], [0.7, 7], [1.5, 4]],
         "otherwise": 1}


# --- bands --------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    (20.0, 10), (15.0, 10), (14.99, 7), (10.0, 7), (5.0, 4), (4.99, 1), (-3, 1)])
def test_higher_is_better_bands(value, expected):
    assert scorecard.score_band(value, HIGHER)[0] == expected


@pytest.mark.parametrize("value, expected", [
    (0.0, 10), (0.3, 10), (0.31, 7), (0.7, 7), (1.5, 4), (1.51, 1)])
def test_lower_is_better_bands(value, expected):
    assert scorecard.score_band(value, LOWER)[0] == expected


def test_band_basis_states_the_threshold():
    _, basis = scorecard.score_band(12.2, HIGHER, "{:.1f}%")
    assert basis == "12.2% is at least 10.0% -> 7"


# --- pillars -------------------------------------------------------------------

def card_config(assumptions):
    return assumptions["scorecard"]


def test_growth_pillar_averages_revenue_and_profit(assumptions):
    ms = healthy_metrics(profit_cagr_5y=[a_metric("profit_cagr_5y",
                                                  "FY21-FY26", 8.0)])
    pillar = scorecard.growth_pillar(ms, card_config(assumptions)["growth"], 0.2)
    assert [i.score for i in pillar.items] == [10.0, 4.0]
    assert pillar.score == 7.0


def test_growth_pillar_uses_three_year_after_an_abnormal_base(assumptions):
    ms = healthy_metrics(revenue_cagr_3y=[a_metric("revenue_cagr_3y",
                                                   "FY23-FY26", 6.0)])
    pillar = scorecard.growth_pillar(ms, card_config(assumptions)["growth"],
                                     0.2, abnormal_base=True)
    assert pillar.items[0].key == "revenue_cagr_3y"
    assert pillar.items[0].score == 4.0
    assert pillar.notes


def test_a_missing_metric_drops_out_rather_than_scoring_zero(assumptions):
    ms = healthy_metrics(profit_cagr_5y=[a_metric(
        "profit_cagr_5y", "FY21-FY26", None, note="n/m: a loss in FY21")])
    pillar = scorecard.growth_pillar(ms, card_config(assumptions)["growth"], 0.2)
    assert pillar.items[1].dropped
    assert "a loss in FY21" in pillar.items[1].basis
    assert pillar.score == 10.0          # the revenue CAGR alone


def test_quality_pillar_margin_stability_is_the_standard_deviation(assumptions):
    # population std dev of 20, 22, 24, 26, 28 is sqrt(8) = 2.83 points -> 7
    ms = healthy_metrics(ebitda_margin=per_year(
        "ebitda_margin", [20.0, 22.0, 24.0, 26.0, 28.0]))
    pillar = scorecard.quality_pillar(ms, card_config(assumptions)["quality"],
                                      0.25)
    stability = pillar.items[2]
    assert stability.value == pytest.approx(8 ** 0.5)
    assert stability.score == 7.0


def test_quality_pillar_averages_roe_over_the_window(assumptions):
    ms = healthy_metrics(roe=per_year("roe", [10.0, 14.0, 16.0, 18.0, 17.0]))
    pillar = scorecard.quality_pillar(ms, card_config(assumptions)["quality"],
                                      0.25)
    assert pillar.items[0].value == 15.0 and pillar.items[0].score == 7.0


def test_no_interest_cost_scores_the_top_band(assumptions):
    ms = healthy_metrics(interest_coverage=per_year(
        "interest_coverage", [None], "x", {"interest": 0.0}))
    pillar = scorecard.balance_sheet_pillar(
        ms, card_config(assumptions)["balance_sheet"], 0.2)
    assert pillar.items[1].score == 10.0
    assert "no interest cost" in pillar.items[1].basis


def test_balance_sheet_pillar_bands(assumptions):
    ms = healthy_metrics(
        debt_to_equity=per_year("debt_to_equity", [1.15], "x"),
        interest_coverage=per_year("interest_coverage", [3.2], "x",
                                   {"interest": 1.0}),
        cash_conversion=per_year("cash_conversion", [0.5, 0.7, 0.9], "x"))
    pillar = scorecard.balance_sheet_pillar(
        ms, card_config(assumptions)["balance_sheet"], 0.2)
    assert [i.score for i in pillar.items] == [4.0, 4.0, 4.0]


# --- the valuation pillar ------------------------------------------------------

def test_valuation_pillar_scores_all_four_signals(assumptions):
    peers = a_peer_comparison(24.0, some_peers([30.0, 30.0]))
    valuation = a_valuation(peers=peers)
    pillar = scorecard.valuation_pillar(
        healthy_metrics(), valuation, card_config(assumptions)["valuation"],
        0.25, upside=0.20)
    scores = {i.key: i.score for i in pillar.items}
    assert scores == {"dcf_gap": 10.0,
                      # growth: 10% needed vs 12% achieved -> 10;
                      # runway: 4.5 / 9 years = 0.5x -> 10
                      "reverse_dcf": 10.0,
                      "pe_vs_own_history": 10.0,      # 24 vs 30 = -20%
                      "pe_vs_peers": 10.0}            # 24 vs 30 = -20%
    assert "4 of 4 signals" in pillar.notes[0]


def test_missing_peer_signal_drops_out_of_the_valuation_average(assumptions):
    # Three signals left: 10 (gap), 10 (reverse), 1 (P/E 45 vs 30 = +50%).
    ms = healthy_metrics(pe=[a_metric("pe", "FY26", 45.0, "x")])
    pillar = scorecard.valuation_pillar(
        ms, a_valuation(peers=None), card_config(assumptions)["valuation"],
        0.25, upside=0.20)
    assert pillar.items[3].dropped
    assert pillar.score == pytest.approx((10 + 10 + 1) / 3)
    assert "3 of 4 signals" in pillar.notes[0]


def test_reverse_dcf_unreachable_above_scores_low(assumptions):
    valuation = a_valuation(implied_average_growth=None,
                            implied_growth_outside="above",
                            runway_years=None, runway_ceiling=50.0)
    item = scorecard.reverse_dcf_realism(healthy_metrics(), valuation,
                                         card_config(assumptions)["valuation"])
    assert [s.score for s in item.sub_items] == [1.0, 1.0]
    assert item.score == 1.0


def test_reverse_dcf_unreachable_below_scores_high(assumptions):
    valuation = a_valuation(implied_average_growth=None,
                            implied_growth_outside="below", runway_years=0.0)
    item = scorecard.reverse_dcf_realism(healthy_metrics(), valuation,
                                         card_config(assumptions)["valuation"])
    assert [s.score for s in item.sub_items] == [10.0, 10.0]


def test_reverse_dcf_growth_gap_and_runway_bands(assumptions):
    # needs 16% vs 12% achieved = +4 pts -> 4; 20 years vs 9 = 2.2x -> 4
    valuation = a_valuation(implied_average_growth=0.16, runway_years=20.0)
    item = scorecard.reverse_dcf_realism(healthy_metrics(), valuation,
                                         card_config(assumptions)["valuation"])
    assert [s.score for s in item.sub_items] == [4.0, 4.0]
    assert "needs 16.0% a year" in item.sub_items[0].basis


def test_valuation_pillar_drops_out_entirely_when_nothing_scores(assumptions):
    ms = healthy_metrics(pe=[], revenue_cagr_full=[])
    pillar = scorecard.valuation_pillar(
        ms, a_valuation(), card_config(assumptions)["valuation"], 0.25,
        upside=None)
    assert pillar.score is None


# --- red flags pillar ------------------------------------------------------------

def a_flag(severity, status="triggered"):
    return RedFlag(rule=f"r_{severity}", name="r", status=status,
                   severity=severity, reason="test")


def test_red_flag_pillar_penalties(assumptions):
    flags = [a_flag("high"), a_flag("medium"), a_flag("medium", "clear"),
             a_flag("medium", "not_evaluated")]
    pillar = scorecard.red_flag_pillar(flags, card_config(assumptions)
                                       ["red_flags"], 0.1)
    assert pillar.score == 10 - 4 - 2
    assert "not evaluated" in pillar.notes[1]


def test_red_flag_pillar_floors_at_zero(assumptions):
    pillar = scorecard.red_flag_pillar([a_flag("high")] * 4,
                                       card_config(assumptions)["red_flags"], 0.1)
    assert pillar.score == 0.0


# --- overall and verdict -----------------------------------------------------------

def test_overall_is_the_weighted_sum(assumptions):
    from src.schema import Pillar
    pillars = [Pillar(key=k, name=k, weight=w, score=s) for k, w, s in
               [("a", 0.2, 5.0), ("b", 0.25, 10.0), ("c", 0.2, 10.0),
                ("d", 0.25, 2.0), ("e", 0.1, 8.0)]]
    overall, weights = scorecard.overall_score(pillars)
    assert overall == pytest.approx(0.2 * 5 + 0.25 * 10 + 0.2 * 10
                                    + 0.25 * 2 + 0.1 * 8)
    assert sum(weights.values()) == pytest.approx(1.0)


def test_a_missing_pillar_rescales_the_other_weights(assumptions):
    from src.schema import Pillar
    pillars = [Pillar(key="a", name="a", weight=0.25, score=8.0),
               Pillar(key="b", name="b", weight=0.25, score=None),
               Pillar(key="c", name="c", weight=0.5, score=2.0)]
    overall, weights = scorecard.overall_score(pillars)
    assert weights == {"a": pytest.approx(1 / 3), "c": pytest.approx(2 / 3)}
    assert overall == pytest.approx(8 / 3 + 4 / 3)


@pytest.mark.parametrize("overall, upside, flags, verdict", [
    (8.0, 0.20, [], "Buy"),
    (7.0, 0.15, [], "Buy"),
    (8.0, 0.14, [], "Hold"),                 # Buy territory, too little upside
    (6.0, 0.50, [], "Hold"),
    (5.0, -0.50, [], "Hold"),
    (4.99, 0.50, [], "Avoid / Sell"),
    (9.0, 0.50, ["high"], "Avoid / Sell"),   # a high flag overrides the score
    (9.0, 0.50, ["medium"], "Buy"),
])
def test_verdict_rules(assumptions, overall, upside, flags, verdict):
    result, rule, reason = scorecard.decide_verdict(
        overall, upside, [a_flag(s) for s in flags],
        card_config(assumptions)["verdict"])
    assert result == verdict
    assert rule and reason


def test_hold_for_low_upside_says_why(assumptions):
    _, rule, reason = scorecard.decide_verdict(
        8.91, 0.14, [], card_config(assumptions)["verdict"])
    assert "upside < 15%" in rule
    assert "+14%" in reason


# --- the whole card --------------------------------------------------------------

def test_build_scorecard_healthy_company_is_a_buy(assumptions):
    peers = a_peer_comparison(24.0, some_peers([30.0, 30.0]))
    card = scorecard.build_scorecard(healthy_metrics(),
                                     a_valuation(peers=peers), assumptions)
    assert card.verdict == "Buy"
    assert card.upside == pytest.approx(0.20)
    assert [p.key for p in card.pillars] == [
        "growth", "quality", "balance_sheet", "valuation", "red_flags"]
    assert card.overall == pytest.approx(10.0)


def test_build_scorecard_upside_override_is_used_for_verdict(assumptions):
    # The SOTP figure for L&T replaces the consolidated DCF's upside.
    card = scorecard.build_scorecard(healthy_metrics(), a_valuation(),
                                     assumptions, upside=-0.49,
                                     upside_source="sum of the parts")
    assert card.upside == -0.49
    assert card.pillar("valuation").items[0].score == 1.0
    assert "sum of the parts" in card.pillar("valuation").items[0].basis
