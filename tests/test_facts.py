"""Step 6.1: the facts file - ids, units, the locked header, and nothing
private leaving the machine."""

import datetime as dt

import pytest

from src import facts, scorecard
from src.schema import CompanyData, ValidationReport
from tests.scoring_helpers import (a_metric, a_peer_comparison, a_valuation,
                                   healthy_metrics, some_peers)
from tests.test_metrics import a_price


def test_fact_ids_are_lower_case_and_underscored():
    assert facts.fact_id("roe", "FY26") == "roe_fy26"
    assert facts.fact_id("peer_pe", "M&M") == "peer_pe_m_m"
    assert facts.fact_id("revenue_cagr_5y") == "revenue_cagr_5y"


def test_a_duplicate_id_is_refused():
    sheet = facts.FactSheet()
    sheet.add("pe", 20.0, "x", "P/E")
    with pytest.raises(ValueError):
        sheet.add("pe", 21.0, "x", "P/E again")
    with pytest.raises(ValueError):
        sheet.add_text("pe", "words")


def test_a_missing_value_becomes_text_not_a_number():
    sheet = facts.FactSheet()
    sheet.add("interest_coverage_fy26", None, "x", "Interest coverage",
              note="no interest cost")
    assert "interest_coverage_fy26" not in sheet.facts
    assert "no interest cost" in sheet.text["interest_coverage_fy26_nm"]


@pytest.mark.parametrize("message, expected", [
    (r"No folder C:\proj\data\HCLTECH\raw. Create it",
     "No folder <data folder>. Create it"),
    (r"C:\proj\data\TCS\raw\TCS.xlsx; price Yahoo", "TCS.xlsx; price Yahoo"),
    ("/home/someone/data/file.csv", "/home/someone/data/file.csv"),  # no drive
])
def test_paths_are_stripped(message, expected):
    assert facts.without_paths(message) == expected


def test_project_paths_with_spaces_are_stripped():
    root = facts.PROJECT_ROOT
    message = f"No folder {root / 'data' / 'WIPRO' / 'raw'}. Create it"
    assert facts.without_paths(message) == "No folder <data folder>. Create it"
    source = f"{root / 'data' / 'TCS' / 'raw' / 'TCS.xlsx'}; price"
    assert facts.without_paths(source) == "TCS.xlsx; price"


@pytest.mark.parametrize("rule, key, value, expected", [
    ("expensive_vs_peers", "premium", -0.2748, (-27.48, "%")),
    ("rising_debt", "rise", 0.75, (75.0, "%")),
    ("profit_without_cash", "FY25", 1.34, (1.34, "x")),
    ("profit_without_cash", "ocf_sum", 6765.0, (6765.0, "Rs cr")),
    ("receivables_piling_up", "rise_days", 37.0, (37.0, "days")),
    ("shrinking_margins", "decline_points", 0.27, (0.27, "pts")),
    ("low_return_on_capital", "roce_FY26", 12.6, (12.6, "%")),
])
def test_flag_numbers_get_the_memo_unit(rule, key, value, expected):
    result, unit, _ = facts.flag_number(rule, key, value)
    assert (round(result, 4), unit) == expected


# A whole facts file from the scoring helpers and a fake table.
def a_bundle(fake_table, assumptions):
    metric_set = healthy_metrics()
    peers = a_peer_comparison(24.0, some_peers([30.0, 30.0]))
    valued = a_valuation(peers=peers)
    card = scorecard.build_scorecard(metric_set, valued, assumptions)
    data = CompanyData(
        ticker=fake_table.ticker, company_name=fake_table.company_name,
        financials=fake_table, price=a_price(),
        validation=ValidationReport(ticker=fake_table.ticker,
                                    checked_on=dt.date(2026, 12, 9), checks=[]))
    return {"data": data, "metrics": metric_set, "valuation": valued,
            "scorecard": card, "sotp": None, "core": None,
            "assumptions": assumptions}


def test_build_facts_locks_the_verdict_and_fair_value(fake_table, assumptions):
    sheet = facts.build_facts(a_bundle(fake_table, assumptions))
    locked = sheet["locked"]
    assert locked["verdict"] == "Buy"
    assert locked["fair_value_base"] == 120.0
    assert locked["upside"] == 20.0                  # a percentage, not 0.2
    assert sheet["must_mention"] == []


def test_fractions_are_stored_as_percentages(fake_table, assumptions):
    sheet = facts.build_facts(a_bundle(fake_table, assumptions))
    assert sheet["facts"]["upside_base"] == pytest.approx(
        {"value": 20.0, "unit": "%", "label": "Upside to base-case fair value",
         "display": "20%", "source": "Step 4 DCF (valuation.json)",
         "formula": "Base fair value / price - 1"})
    assert sheet["facts"]["discount_rate"]["value"] == pytest.approx(11.0)
    assert sheet["facts"]["premium_to_peer_pe"]["value"] == pytest.approx(-20.0)


def test_every_number_has_an_entry_and_the_flat_map_matches(fake_table,
                                                            assumptions):
    sheet = facts.build_facts(a_bundle(fake_table, assumptions))
    assert sheet["numbers"] == {k: v["value"] for k, v in sheet["facts"].items()}
    assert set(sheet["numbers"]).isdisjoint(sheet["text"])
    for id_ in ("roe_fy26", "revenue_cagr_5y", "pe", "pe_excl_exceptionals",
                "g_implied",
                "score_overall", "fair_value_base", "price"):
        assert id_ in sheet["numbers"], id_


def test_high_severity_flags_must_be_mentioned(fake_table, assumptions):
    bundle = a_bundle(fake_table, assumptions)
    weak = healthy_metrics(interest_coverage=[a_metric(
        "interest_coverage", "FY26", 2.0, "x", {"interest": 10.0})])
    bundle["metrics"] = weak
    bundle["scorecard"] = scorecard.build_scorecard(
        weak, bundle["valuation"], assumptions)
    sheet = facts.build_facts(bundle)
    assert len(sheet["must_mention"]) == 1
    assert sheet["must_mention"][0].startswith("Weak interest cover")
    assert sheet["locked"]["verdict"] == "Avoid / Sell"
