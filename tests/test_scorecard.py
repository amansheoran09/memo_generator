"""Step 5.2 and 5.3: bands, each pillar, missing signals dropping out, the
weighted overall score and the verdict rules."""

import pytest

from src import scorecard
from src.schema import RedFlag
from tests.scoring_helpers import (a_metric, a_peer_comparison, a_valuation, conversion,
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


def test_growth_pillar_uses_full_file_after_an_abnormal_base(assumptions):
    ms = healthy_metrics(revenue_cagr_full=[a_metric(
        "revenue_cagr_full", "FY17-FY26", 6.0, inputs={"years_elapsed": 9.0})])
    pillar = scorecard.growth_pillar(ms, card_config(assumptions)["growth"],
                                     0.2, abnormal_base=True)
    assert [i.key for i in pillar.items] == ["revenue_cagr_full",
                                             "profit_cagr_full"]
    assert [i.score for i in pillar.items] == [4.0, 7.0]     # 6% and 13%
    assert "full-file" in pillar.notes[0]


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

def test_value_driver_growth_formula():
    # g = (P/E x r - 1) / (P/E - 1/ROE) = (20 x 0.10 - 1) / (20 - 5) = 1/15
    assert scorecard.value_driver_growth(20.0, 0.10, 0.20) == pytest.approx(1 / 15)


def test_value_driver_growth_round_trips_the_pe_formula():
    # P/E = (1 - g/ROE) / (r - g) with g 8%, ROE 25%, r 11% gives 22.67x;
    # solving back from that P/E must return 8%.
    g, roe, r = 0.08, 0.25, 0.11
    pe = (1 - g / roe) / (r - g)
    assert scorecard.value_driver_growth(pe, r, roe) == pytest.approx(g)


def test_value_driver_growth_none_when_pe_not_above_one_over_roe():
    assert scorecard.value_driver_growth(4.0, 0.10, 0.25) is None
    assert scorecard.value_driver_growth(3.0, 0.10, 0.25) is None


def test_valuation_pillar_scores_all_four_signals(assumptions):
    peers = a_peer_comparison(24.0, some_peers([30.0, 30.0]))
    valuation = a_valuation(peers=peers)
    pillar = scorecard.valuation_pillar(
        healthy_metrics(), valuation, card_config(assumptions)["valuation"],
        0.25, upside=0.20)
    scores = {i.key: i.score for i in pillar.items}
    assert scores == {"dcf_gap": 10.0,
                      # g = (24 x 0.11 - 1) / (24 - 4) = 8.2% vs 12% -> -3.8
                      "implied_growth": 10.0,
                      "pe_vs_own_history": 10.0,      # 24 vs 30 = -20%
                      "pe_vs_peers": 10.0}            # 24 vs 30 = -20%
    assert "4 of 4 signals" in pillar.notes[0]


def test_implied_growth_signal_caps_roe_and_scores_the_gap(assumptions):
    # ROE averages 40%, capped at 25%: g = (40 x 0.11 - 1) / (40 - 4) = 9.44%
    # against 12% achieved -> -2.6 pts -> 7
    ms = healthy_metrics(pe=[a_metric("pe", "FY26", 40.0, "x")],
                         roe=per_year("roe", [40.0] * 5))
    item = scorecard.implied_growth_signal(
        ms, a_valuation(), card_config(assumptions)["valuation"], 0.25)
    assert item.extra["g_implied"] == pytest.approx(3.4 / 36)
    assert item.extra["roe_used"] == 0.25
    assert item.score == 7.0
    assert "capped at 25%" in item.basis


# r 11%, ROE 25%, achieved 8%:
#   P/E 10: g = (1.1 - 1) / (10 - 4) = 1.7%   gap -6.3 pts -> 10
#   P/E 16: g = (1.76 - 1) / (16 - 4) = 6.3%  gap -1.7 pts -> 7
#   P/E 40: g = (4.4 - 1) / (40 - 4) = 9.4%   gap +1.4 pts -> 4
@pytest.mark.parametrize("pe, expected", [(10.0, 10.0), (16.0, 7.0),
                                          (40.0, 4.0)])
def test_implied_growth_bands(assumptions, pe, expected):
    ms = healthy_metrics(pe=[a_metric("pe", "FY26", pe, "x")],
                         revenue_cagr_full=[a_metric(
                             "revenue_cagr_full", "FY17-FY26", 8.0)])
    item = scorecard.implied_growth_signal(
        ms, a_valuation(), card_config(assumptions)["valuation"], 0.25)
    assert item.score == expected


def test_implied_growth_well_above_achieved_scores_one(assumptions):
    # P/E 200: g = (22 - 1) / 196 = 10.7% against 3% achieved -> +7.7 pts -> 1
    ms = healthy_metrics(pe=[a_metric("pe", "FY26", 200.0, "x")],
                         revenue_cagr_full=[a_metric(
                             "revenue_cagr_full", "FY17-FY26", 3.0)])
    item = scorecard.implied_growth_signal(
        ms, a_valuation(), card_config(assumptions)["valuation"], 0.25)
    assert item.score == 1.0


def test_implied_growth_drops_out_below_one_over_roe(assumptions):
    ms = healthy_metrics(pe=[a_metric("pe", "FY26", 3.5, "x")])
    item = scorecard.implied_growth_signal(
        ms, a_valuation(), card_config(assumptions)["valuation"], 0.25)
    assert item.dropped and "1/ROE" in item.basis


def test_missing_peer_signal_drops_out_of_the_valuation_average(assumptions):
    # Three signals left: 10 (gap), implied growth, 1 (P/E 45 vs 30 = +50%).
    ms = healthy_metrics(pe=[a_metric("pe", "FY26", 45.0, "x")])
    pillar = scorecard.valuation_pillar(
        ms, a_valuation(peers=None), card_config(assumptions)["valuation"],
        0.25, upside=0.20)
    assert pillar.items[3].dropped
    implied = pillar.items[1].score
    assert pillar.score == pytest.approx((10 + implied + 1) / 3)
    assert "3 of 4 signals" in pillar.notes[0]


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


@pytest.mark.parametrize("overall, valuation, quality, flags, verdict", [
    (7.5, 6.0, 8.0, [], "Buy"),                  # both Buy tests exactly met
    (8.9, 9.2, 10.0, [], "Buy"),
    (7.49, 9.0, 10.0, [], "Hold"),               # overall short
    (8.5, 5.9, 10.0, [], "Hold"),                # valuation short
    (6.0, 3.0, 8.0, [], "Hold"),
    (5.5, 3.0, 8.0, [], "Hold"),                 # 5.5 is not below 5.5
    (5.49, 9.0, 10.0, [], "Avoid / Sell"),       # overall below 5.5
    (9.0, 9.0, 10.0, ["high"], "Avoid / Sell"),  # a high flag overrides
    (9.0, 9.0, 10.0, ["medium"], "Buy"),
    (7.0, 2.0, 6.0, [], "Avoid / Sell"),         # dear and not good enough
    (7.0, 2.0, 6.1, [], "Hold"),                 # quality just high enough
    (7.0, 2.1, 6.0, [], "Hold"),                 # valuation just high enough
    (7.0, None, 6.0, [], "Hold"),                # unscored valuation
])
def test_verdict_rules(assumptions, overall, valuation, quality, flags, verdict):
    result, rule, reason = scorecard.decide_verdict(
        overall, valuation, quality, [a_flag(s) for s in flags],
        card_config(assumptions)["verdict"])
    assert result == verdict
    assert rule and reason


def test_hold_says_which_buy_test_was_missed(assumptions):
    _, _, reason = scorecard.decide_verdict(
        8.5, 5.0, 10.0, [], card_config(assumptions)["verdict"])
    assert "valuation pillar 5.0 is below 6" in reason


def test_avoid_names_every_reason_that_applies(assumptions):
    _, rule, reason = scorecard.decide_verdict(
        5.0, 1.0, 5.0, [a_flag("high")], card_config(assumptions)["verdict"])
    assert rule.count(";") == 2
    assert "below 5.5" in reason and "expensive without the quality" in reason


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


def test_build_scorecard_upside_override_feeds_the_dcf_signal(assumptions):
    # The SOTP figure for L&T replaces the consolidated DCF's upside.
    card = scorecard.build_scorecard(healthy_metrics(), a_valuation(),
                                     assumptions, upside=-0.49,
                                     upside_source="sum of the parts")
    assert card.upside == -0.49
    assert card.pillar("valuation").items[0].score == 1.0
    assert "sum of the parts" in card.pillar("valuation").items[0].basis


def test_build_scorecard_reports_implied_growth(assumptions):
    card = scorecard.build_scorecard(healthy_metrics(), a_valuation(),
                                     assumptions)
    assert card.implied_growth == pytest.approx((24 * 0.11 - 1) / (24 - 4))


def test_fundamentals_drive_quality_balance_sheet_and_flags_only(assumptions):
    # L&T: weak consolidated ROE/debt, strong core figures.
    consolidated = healthy_metrics(
        roe=per_year("roe", [8.0] * 5),
        roce=per_year("roce", [8.0] * 5),
        debt_to_equity=per_year("debt_to_equity", [1.2] * 5, "x"))
    core = healthy_metrics(
        roe=per_year("roe", [30.0] * 5),
        revenue_cagr_5y=[a_metric("revenue_cagr_5y", "FY21-FY26", 1.0)],
        debt_to_equity=per_year("debt_to_equity", [-1.4] * 5, "x"))
    card = scorecard.build_scorecard(consolidated, a_valuation(), assumptions,
                                     fundamentals=core,
                                     fundamentals_label="the core figures")
    assert card.pillar("quality").items[0].value == 30.0
    assert card.pillar("balance_sheet").items[0].score == 10.0
    assert "scored on the core figures" in card.pillar("quality").notes[0]
    # growth still reads the consolidated 16% CAGR, not the core's 1%
    assert card.pillar("growth").items[0].value == 16.0
    # and the valuation's implied growth uses the consolidated ROE of 8%
    item = next(i for i in card.pillar("valuation").items
                if i.key == "implied_growth")
    assert item.extra["roe_used"] == pytest.approx(0.08)


# --- every P/E signal reads the P/E excluding exceptional items -----------

def test_pe_signals_use_clean_earnings(assumptions):
    # Reported P/E 24 (flattered by a one-off gain), clean P/E 36; history 30.
    ms = healthy_metrics(
        pe=[a_metric("pe", "FY26", 24.0, "x")],
        pe_clean=[a_metric("pe_clean", "FY26", 36.0, "x")],
        historical_pe_clean=per_year("historical_pe_clean", [30.0] * 5, "x"))
    peers = a_peer_comparison(36.0, some_peers([30.0, 30.0]))
    pillar = scorecard.valuation_pillar(
        ms, a_valuation(peers=peers), card_config(assumptions)["valuation"],
        0.25, upside=0.0)
    items = {i.key: i for i in pillar.items}
    assert items["implied_growth"].extra["pe"] == 36.0
    assert items["pe_vs_own_history"].value == pytest.approx(0.20)   # 36 / 30
    assert "excl. exceptionals (reported 24.0x)" in items["pe_vs_own_history"].basis
    assert items["pe_vs_peers"].value == pytest.approx(0.20)


def test_scorecard_carries_both_pes(assumptions):
    ms = healthy_metrics(pe_clean=[a_metric("pe_clean", "FY26", 30.0, "x")])
    card = scorecard.build_scorecard(ms, a_valuation(), assumptions)
    assert (card.pe_reported, card.pe_clean) == (24.0, 30.0)
