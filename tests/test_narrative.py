"""Step 6.2-6.6: display strings, the number and citation checkers, the
verdict lock, retries and the fallback, footnotes, the verdict reason."""

import pytest

from src import config, facts, narrative

SETTINGS = config.load_narrative()


# A small facts file: what build_facts produces, for the ids the tests use.
def a_facts_doc(must_mention=()):
    sheet = facts.FactSheet()
    sheet.add("roe_fy26", 31.207929, "%", "ROE", period="FY26")
    sheet.add("roe_fy25", 29.046288, "%", "ROE", period="FY25")
    sheet.add("revenue_fy26", 178650.0, "Rs cr", "Revenue", period="FY26")
    sheet.add("net_debt_fy26", -13025.0, "Rs cr", "Net debt", period="FY26")
    sheet.add("price", 1221.900024, "Rs", "Share price")
    sheet.add("pe_excl_exceptionals", 16.832669, "x", "P/E excl. exceptionals")
    sheet.add("debt_to_equity_fy26", 0.098824, "x", "Debt / equity", period="FY26")
    sheet.add("premium_to_peer_pe", -27.476374, "%", "P/E premium to peers")
    sheet.add("score_valuation", 9.25, "score /10", "Valuation pillar score")
    sheet.add("runway_long_run_years", 1.397868, "years", "Years of growth")
    sheet.add("debtor_days_fy26", 71.986622, "days", "Debtor days", period="FY26")
    sheet.add_text("company_name", "Infosys Ltd")
    sheet.add_text("flag_weak_interest_cover",
                   "Weak interest cover [triggered, high]: EBIT covers interest 2.1x")
    sheet.add_text("flag_rising_debt", "Rising debt [clear, medium]: fine")
    return {"ticker": "INFY", "company_name": "Infosys Ltd",
            "facts": sheet.facts, "text": sheet.text,
            "must_mention": list(must_mention),
            "locked": {"company_name": "Infosys Ltd", "ticker": "INFY",
                       "price_as_of": "2026-12-07", "verdict": "Buy",
                       "upside_label": "14% on our conservative DCF (one of "
                                       "four valuation signals)",
                       "verdict_reason": "Buy because ...",
                       "display": {"price": "₹1,221.90",
                                   "fair_value_bear": "₹921.46",
                                   "fair_value_base": "₹1,393.67",
                                   "fair_value_bull": "₹2,170.62",
                                   "overall_score": "8.91/10"}}}


A_SECTION = {"key": "quality", "title": "Quality", "words": 60, "brief": "x",
             "facts": [r"roe_fy\d\d", "revenue_fy26", "net_debt_fy26", "price",
                       "pe_excl_exceptionals", "debt_to_equity_fy26",
                       "premium_to_peer_pe", "score_valuation",
                       "runway_long_run_years", "debtor_days_fy26"],
             "text": ["company_name"],
             "fallback": ["ROE was {roe_fy26} in FY26.",
                          "Missing {no_such_fact} drops this sentence."]}
RISKS = {"key": "risks", "title": "Risks", "words": 60, "brief": "x",
         "facts": [], "text": [r"flag_\w+"], "fallback": []}


def check(text, doc=None, section=A_SECTION):
    return narrative.check_section(text, doc or a_facts_doc(), section, SETTINGS)


# --- display strings --------------------------------------------------------

@pytest.mark.parametrize("value, unit, fact, expected", [
    (495553.773901, "Rs cr", None, "₹4,95,554 cr"),
    (-13025.0, "Rs cr", None, "-₹13,025 cr"),
    (178650.0, "Rs cr", None, "₹1,78,650 cr"),
    (1221.900024, "Rs", None, "₹1,221.90"),
    (14.057894, "%", "upside_base", "14%"),
    (-27.476374, "%", "premium_to_peer_pe", "-27%"),
    (31.207929, "%", "roe_fy26", "31.2%"),
    (16.832669, "x", None, "16.8x"),
    (0.098824, "x", None, "0.10x"),
    (9.25, "score /10", None, "9.25/10"),
    (10.0, "score /10", None, "10/10"),
    (71.986622, "days", None, "72 days"),
    (-0.01, "%", None, "0.0%"),                      # no "-0.0%"
])
def test_display_strings(value, unit, fact, expected):
    assert facts.display(value, unit, fact) == expected


def test_rounding_is_half_up_not_to_even():
    assert str(facts.round_half_up(9.25, 1)) == "9.3"
    assert str(facts.round_half_up(0.125, 2)) == "0.13"


def test_every_fact_carries_its_display_string():
    doc = a_facts_doc()
    assert doc["facts"]["revenue_fy26"]["display"] == "₹1,78,650 cr"


# --- 6.3 number checker -----------------------------------------------------

@pytest.mark.parametrize("text, ok", [
    ("ROE was 31% [roe_fy26].", True),          # 31.21 at 0 decimals
    ("ROE was 31.2% [roe_fy26].", True),
    ("ROE was 32% [roe_fy26].", False),         # wrong at the precision written
    ("ROE was 31.21% [roe_fy26].", True),
    ("ROE was 31.3% [roe_fy26].", False),
    ("The P/E is 27% below peers [premium_to_peer_pe].", True),  # absolute
    ("Net cash was ₹13,025 cr [net_debt_fy26].", True),          # absolute
    ("Revenue was ₹1,78,650 cr [revenue_fy26].", True),
    ("Revenue was ₹1,78,651 cr [revenue_fy26].", False),
    ("The score is 9.25/10 [score_valuation].", True),            # 10 is the scale
    ("Debt / equity was 0.10x [debt_to_equity_fy26].", True),
    ("Debtor days were 72 days [debtor_days_fy26].", True),
    ("The price would need 1.4 years [runway_long_run_years].", True),
])
def test_numbers_match_at_written_precision(text, ok):
    assert check(text)["passed"] is ok


def test_an_uncited_number_fails():
    result = check("ROE was 31.2% in FY26.")
    assert not result["passed"]
    assert "no [fact_id] citation" in result["problems"][0]


def test_a_number_in_another_unit_fails():
    assert not check("ROE was 31.2x [roe_fy26].")["passed"]
    assert not check("ROE was ₹31 [roe_fy26].")["passed"]


@pytest.mark.parametrize("text", [
    "In FY26 and over FY21-FY26 ROE was 31.2% [roe_fy26].",
    "In 2026 ROE was 31.2% [roe_fy26].",
    "On 2026-12-07 ROE was 31.2% [roe_fy26].",
    "On 7 December 2026 ROE was 31.2% [roe_fy26].",
    "Over the 5-year window ROE was 31.2% [roe_fy26].",
    "Over 3 years ROE was 31.2% [roe_fy26].",
])
def test_structural_tokens_need_no_citation(text):
    assert check(text)["passed"]


def test_years_inside_a_bigger_number_are_still_checked():
    # "1.4 years" is a fact, not a period length
    assert not check("The price needs 1.4 years of growth.")["passed"]


def test_one_bracket_can_carry_several_numbers():
    text = "ROE was 29.0% and 31.2% [roe_fy25, roe_fy26]."
    assert check(text)["passed"]
    assert not check("ROE was 29.0% and 33.0% [roe_fy25, roe_fy26].")["passed"]


def test_the_citation_must_be_in_the_same_sentence():
    assert not check("ROE was 31.2%. That is high [roe_fy26].")["passed"]


def test_numbers_in_words_are_not_numbers():
    assert check("Q4 was the third quarter of note.")["passed"]


# --- 6.4 citation checker ---------------------------------------------------

def test_an_unknown_id_fails():
    result = check("ROE was 31.2% [roe_fy26, roe_fy99].")
    assert "[roe_fy99] is not a fact id" in result["problems"]


def test_an_id_not_given_to_the_section_fails():
    section = dict(A_SECTION, facts=["revenue_fy26"])
    result = check("ROE was 31.2% [roe_fy26].", section=section)
    assert any("not among this section's facts" in p for p in result["problems"])


def test_citations_become_numbered_footnotes():
    notes = {}
    text = narrative.to_footnotes("A [roe_fy26] B [revenue_fy26, roe_fy26]", notes)
    assert text == "A [1] B [2, 1]"
    assert notes == {"roe_fy26": 1, "revenue_fy26": 2}


# --- 6.5 verdict lock and 6.2 style ----------------------------------------

@pytest.mark.parametrize("text, ok", [
    ("We would buy the shares.", False),
    ("Investors should hold.", False),
    ("The recommendation is clear.", False),
    ("Shareholders received dividends.", True),     # word boundary
    ("Profit excludes exceptional items.", True),   # not a hype word
    ("Margins were robust.", False),                 # hype
])
def test_verdict_words_and_hype_words(text, ok):
    assert check(text)["passed"] is ok


def test_word_limit_and_prose_only():
    assert not check("word " * 61)["passed"]
    assert check("word " * 60 + "[roe_fy26]")["passed"]    # citations not counted
    assert not check("- a bullet point")["passed"]


def test_high_severity_flags_must_be_named_in_the_risks_section():
    doc = a_facts_doc(must_mention=["Weak interest cover: EBIT covers 2.1x"])
    assert not check("Nothing to see.", doc, RISKS)["passed"]
    assert check("Weak interest cover was triggered.", doc, RISKS)["passed"]


def test_the_header_is_printed_by_code():
    header = narrative.locked_header(a_facts_doc())
    assert "**Verdict:** Buy (overall score 8.91/10)" in header
    assert "base ₹1,393.67" in header
    assert "14% on our conservative DCF (one of four valuation signals)" in header


# --- retries, fallback, log (6.3, 6.6) -------------------------------------

def test_a_failed_draft_is_retried_with_its_problems():
    writer = narrative.ScriptedWriter(["ROE was 32% [roe_fy26].",
                                       "ROE was 31.2% [roe_fy26]."])
    out = narrative.write_section(writer, a_facts_doc(), A_SECTION, SETTINGS)
    assert out["source"] == "ai" and out["attempts"] == 2
    retry_prompt = out["log"][1]["prompt"]
    assert "failed these checks" in retry_prompt and "32%" in retry_prompt


def test_after_two_retries_the_template_is_used_and_passes():
    writer = narrative.ScriptedWriter(["We buy."] * 3)
    out = narrative.write_section(writer, a_facts_doc(), A_SECTION, SETTINGS)
    assert out["source"] == "fallback" and out["attempts"] == 3
    assert out["text"] == "ROE was 31.2% [roe_fy26] in FY26."
    assert out["fallback_check"]["passed"]
    assert [e["attempt"] for e in out["log"]] == [1, 2, 3, "fallback"]
    assert all("prompt" in e and "answer" in e for e in out["log"][:3])


def test_a_failing_model_call_is_logged_and_falls_back():
    class Broken:
        name = "broken"

        def write(self, system, user):
            raise RuntimeError("no network")

    out = narrative.write_section(Broken(), a_facts_doc(), A_SECTION, SETTINGS)
    assert out["source"] == "fallback"
    assert "no network" in out["log"][0]["check"]["problems"][0]


def test_the_prompt_sends_only_the_section_subset():
    section = dict(A_SECTION, facts=["roe_fy26"])
    _, user = narrative.build_prompt(a_facts_doc(), section, SETTINGS)
    assert "roe_fy26 | ROE | FY26 | 31.2%" in user
    assert "revenue_fy26" not in user


def test_the_file_writer_reads_one_file_per_attempt(tmp_path):
    (tmp_path / "quality.1.txt").write_text("ROE was 32% [roe_fy26].",
                                            encoding="utf-8")
    (tmp_path / "quality.2.txt").write_text("ROE was 31% [roe_fy26].",
                                            encoding="utf-8")
    writer = narrative.FileWriter(tmp_path)
    out = narrative.write_section(writer, a_facts_doc(), A_SECTION, SETTINGS)
    assert out["source"] == "ai" and out["attempts"] == 2


def test_run_saves_memo_checks_and_log(tmp_path):
    settings = dict(SETTINGS, sections=[A_SECTION])
    writer = narrative.ScriptedWriter(["ROE was 31.2% [roe_fy26] in FY26."])
    _, summary = narrative.run(a_facts_doc(), writer, tmp_path, settings)
    assert summary[0]["unverified_numbers"] == 0
    memo = (tmp_path / "memo.md").read_text(encoding="utf-8")
    assert "ROE was 31.2% [1] in FY26." in memo
    assert "1. ROE, FY26: 31.2% `[roe_fy26]`" in memo
    assert (tmp_path / "log.jsonl").exists()


# --- the verdict reason, by code --------------------------------------------

VERDICT = {"avoid_below": 5.5, "avoid_valuation_at_most": 2.0,
           "avoid_quality_at_most": 6.0, "buy_overall_at_least": 7.5,
           "buy_valuation_at_least": 6.0}


def scored_facts(overall, valuation, quality, signals):
    sheet = facts.FactSheet()
    sheet.add("score_overall", overall, "score /10", "Overall")
    sheet.add("score_valuation", valuation, "score /10", "Valuation")
    sheet.add("score_quality", quality, "score /10", "Quality")
    sheet.add("score_growth", 8.0, "score /10", "Growth")
    for key, score in signals.items():
        sheet.add(f"score_item_{key}", score, "score /10", key)
    sheet.add("g_implied", 6.78, "%", "g")
    sheet.add("revenue_cagr_full", 11.24, "%", "cagr")
    sheet.add("pe_excl_exceptionals", 16.83, "x", "pe")
    sheet.add("own_average_pe", 25.24, "x", "own")
    sheet.add("dcf_gap_value", -9.0, "%", "gap")
    return sheet.facts


def test_a_buy_reason_names_the_signals_that_drove_it():
    f = scored_facts(8.3, 7.75, 9.0, {"implied_growth": 10, "pe_vs_own_history": 10,
                                      "dcf_gap": 4})
    reason = facts.verdict_reason("Buy", f, VERDICT, [])
    assert reason.startswith("Buy because the overall score is 8.3/10")
    assert ("Driven by implied growth vs achieved (the P/E implies 6.8% growth "
            "against 11.2% achieved; 10/10), P/E vs own history (16.8x against "
            "its 5-year average of 25.2x; 10/10)") in reason
    assert "Held back by DCF upside (-9% to the base-case value; 4/10)" in reason


def test_a_hold_reason_names_the_missed_test_and_its_drags():
    f = scored_facts(7.6, 4.0, 9.0, {"implied_growth": 4, "dcf_gap": 1,
                                     "pe_vs_own_history": 10})
    reason = facts.verdict_reason("Hold", f, VERDICT, [])
    assert "valuation pillar 4/10 is below 6, held back by DCF upside" in reason
    assert "In its favour: P/E vs own history" in reason
    assert "overall score" not in reason          # 7.6 passed that test


def test_an_avoid_reason_names_the_flag():
    f = scored_facts(7.0, 6.0, 8.0, {"dcf_gap": 7})
    reason = facts.verdict_reason("Avoid / Sell", f, VERDICT, ["Weak interest cover"])
    assert reason == "Avoid because high-severity red flag: Weak interest cover."


def test_the_upside_label():
    assert (facts.upside_label("14%", "consolidated DCF, base case")
            == "14% on our conservative DCF (one of four valuation signals)")
    assert "sum-of-the-parts" in facts.upside_label("-49%", "sum of the parts")
