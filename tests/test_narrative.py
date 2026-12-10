"""Display strings, the number and citation checkers, the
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
    ("The score is 9.25/10 [score_valuation].", False),  # scores: table only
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


# --- retries, fallback, log --------------------------------------------------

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



# --- prose rules, thesis, fired flags, tables, notes -------------------------

def test_at_most_two_cited_numbers_per_sentence():
    two = "ROE was 29.0% [roe_fy25] and then 31.2% [roe_fy26]."
    three = ("ROE was 29.0% [roe_fy25], then 31.2% [roe_fy26], on revenue "
             "of ₹1,78,650 cr [revenue_fy26].")
    assert check(two)["passed"]
    result = check(three)
    assert any("3 numbers in one sentence" in p for p in result["problems"])
    # the same three numbers over two sentences are fine
    assert check("ROE was 29.0% [roe_fy25], then 31.2% [roe_fy26]. Revenue "
                 "was ₹1,78,650 cr [revenue_fy26].")["passed"]


def test_scores_are_not_allowed_in_prose():
    result = check("The valuation pillar scores 9.25/10 [score_valuation].")
    assert any("scorecard table" in p for p in result["problems"])
    assert not check("The pillar scored 9 out of 10, or 9/10.")["passed"]


THESIS = {"key": "thesis", "title": "Thesis", "words": 90, "bullets": 3,
          "brief": "x", "facts": ["g_implied", "roe_fy26", "own_average_pe"],
          "text": []}


def thesis_doc():
    doc = a_facts_doc()
    sheet = facts.FactSheet()
    sheet.add("g_implied", 6.78, "%", "g implied")
    sheet.add("own_average_pe", 25.24, "x", "own average P/E")
    for key, score in (("implied_growth", 10), ("pe_vs_own_history", 10),
                       ("dcf_gap", 7)):
        sheet.add(f"score_item_{key}", score, "score /10", key)
    doc["facts"].update(sheet.facts)
    return doc


def test_thesis_priorities_put_the_strongest_signal_first():
    first = narrative.thesis_priorities(thesis_doc(), SETTINGS)[0]
    assert first[0] == "implied_growth"         # ties keep signal_order


def test_the_thesis_is_three_bullets_led_by_the_top_signal():
    doc = thesis_doc()
    good = ("- The P/E implies growth of 6.8% [g_implied].\n"
            "- ROE was 31.2% [roe_fy26] in FY26.\n"
            "- The P/E sits below its average of 25.2x [own_average_pe].")
    assert check(good, doc, THESIS)["passed"]
    swapped = "\n".join([good.splitlines()[1], good.splitlines()[0],
                         good.splitlines()[2]])
    result = check(swapped, doc, THESIS)
    assert any("first bullet must lead with implied growth" in p
               for p in result["problems"])
    assert not check("- One.\n- Two.", doc, THESIS)["passed"]     # not 3
    assert not check("Prose, not bullets.", doc, THESIS)["passed"]


def a_doc_with_flags(fired=True):
    doc = a_facts_doc()
    doc["flags"] = [{"rule": "rising_debt", "name": "Rising debt",
                     "status": "triggered" if fired else "clear",
                     "severity": "medium", "reason": "x; the limit is 0.5x.",
                     "facts": {"debt_to_equity_FY26": "debt_to_equity_fy26"}}]
    doc["text"]["flag_rising_debt"] = "Rising debt [triggered, medium]: x"
    return doc


RISKS_V2 = {"key": "risks", "title": "Risks", "words": 120, "brief": "x",
            "requires": ["fired_flags", r"business_risk_\d+"],
            "fired_flags": True, "facts": [],
            "text": ["company_name", r"business_risk_\d+"]}


def test_the_risks_section_gets_only_the_flags_that_fired():
    numeric, text = narrative.select_facts(a_doc_with_flags(True), RISKS_V2)
    assert set(numeric) == {"debt_to_equity_fy26"}
    assert "flag_rising_debt" in text
    numeric, _ = narrative.select_facts(a_doc_with_flags(False), RISKS_V2)
    assert numeric == {}


def test_a_section_with_no_input_calls_no_model():
    doc = a_doc_with_flags(fired=False)
    writer = narrative.ScriptedWriter(["should not be used"])
    out = narrative.write_section(writer, doc, RISKS_V2, SETTINGS)
    assert out["source"] == "no input" and out["log"] == []
    assert "TODO" in out["text"]
    assert writer.answers == ["should not be used"]
    doc["text"]["business_risk_1"] = "Clients may cut spending."
    assert narrative.has_input(doc, RISKS_V2)


def test_business_notes_may_not_gain_numbers():
    business = {"key": "business", "title": "Business", "words": 80,
                "brief": "x", "requires": ["business_snapshot"], "facts": [],
                "text": ["business_snapshot"]}
    doc = a_facts_doc()
    doc["text"]["business_snapshot"] = "An IT services company."
    assert check("It sells IT services worldwide.", doc, business)["passed"]
    assert not check("It has 3,00,000 staff.", doc, business)["passed"]


def test_company_notes_load_and_blank_stubs_are_empty(tmp_path):
    (tmp_path / "company_notes.yaml").write_text(
        "notes:\n  INFY:\n    business_snapshot: >\n      IT services\n"
        "      company.\n    business_risks: ['Demand', '']\n"
        "  TCS:\n    business_snapshot: ''\n    business_risks: []\n",
        encoding="utf-8")
    assert config.company_notes("INFY", tmp_path) == {
        "business_snapshot": "IT services company.",
        "business_risks": ["Demand"]}
    assert config.company_notes("TCS", tmp_path) == {
        "business_snapshot": "", "business_risks": []}


def test_every_company_has_a_notes_stub():
    notes = config.load_yaml("company_notes.yaml")["notes"]
    assert set(notes) == set(config.load_companies())


@pytest.mark.parametrize("rule, key, value, unit, expected", [
    ("rising_debt", "debt_to_equity_FY24", 0.095, "x", "debt_to_equity_fy24"),
    ("profit_without_cash", "FY24", 0.96, "x", "cash_conversion_fy24"),
    ("expensive_vs_peers", "premium", -27.48, "%", "premium_to_peer_pe"),
    ("rising_debt", "debt_to_equity_FY24", 0.25, "x", None),  # a core figure
    ("profit_without_cash", "ocf_sum", 94890.0, "Rs cr", None),  # rule's own
])
def test_flag_numbers_point_at_the_canonical_fact(rule, key, value, unit,
                                                  expected):
    sheet = facts.FactSheet()
    sheet.add("debt_to_equity_fy24", 0.094864, "x", "Debt / equity")
    sheet.add("cash_conversion_fy24", 0.961003, "x", "Cash conversion")
    sheet.add("premium_to_peer_pe", -27.476374, "%", "Premium")
    assert facts.canonical_flag_fact(rule, key, value, unit,
                                     sheet.facts) == expected


def test_the_checklist_prints_the_canonical_figures():
    table = narrative.flag_checklist(a_doc_with_flags(True))
    assert "| Rising debt | medium | **FIRED** | Debt / equity, FY26: 0.10x |" in table
    assert table.rstrip().endswith("the limit is 0.5x |")


def test_the_scorecard_table_is_built_from_the_facts():
    doc = thesis_doc()
    doc["facts"].update(scored_facts(8.91, 9.25, 10, {})) 
    table = narrative.scorecard_table(doc)
    assert "| **Valuation** | | **9.25/10** |" in table
    assert ("| &nbsp;&nbsp;implied growth vs achieved | the P/E implies 6.8% "
            "growth against 11.2% achieved | 10/10 | |") in table


def test_methodology_lines_fill_from_facts_and_drop_when_missing():
    doc = a_facts_doc()
    doc["text"]["caveat_1"] = "ROE is depressed for cash-rich companies."
    settings = dict(SETTINGS, methodology=["P/E is {pe_excl_exceptionals}.",
                                           "Missing {nothing}."])
    text = narrative.methodology(doc, settings)
    assert text == ("- P/E is 16.8x.\n"
                    "- ROE is depressed for cash-rich companies.")


def test_the_api_key_is_loaded_from_dotenv(tmp_path, monkeypatch):
    from src import cli
    name = config.load_narrative()["model"]["api_key_env"]
    monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(config, "load_narrative", lambda: {"model": {"api_key_env": name}})
    assert cli.load_api_key() is False
    (tmp_path / ".env").write_text(f"{name}=test-not-a-key\n", encoding="utf-8")
    assert cli.load_api_key() is True
    monkeypatch.delenv(name, raising=False)


def test_dotenv_is_git_ignored():
    ignored = (config.PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in ignored.split()


# --- a refusal a retry cannot fix stops the run -----------------------------

@pytest.mark.parametrize("status, fatal", [
    (400, True), (401, True), (403, True), (404, True),
    (429, False), (408, False), (500, False), (529, False)])
def test_which_api_errors_stop_the_run(status, fatal):
    assert narrative.is_fatal(status) is fatal


def an_api_error(cls, status, message):
    import httpx2
    request = httpx2.Request("POST", "https://api.example.com/v1/messages")
    return cls(message, response=httpx2.Response(status, request=request),
               body=None)


def test_a_billing_error_from_the_sdk_becomes_fatal():
    import anthropic

    class Client:
        class messages:
            @staticmethod
            def create(**kwargs):
                raise an_api_error(anthropic.BadRequestError, 400,
                                   "Your credit balance is too low")

    writer = narrative.LlmWriter.__new__(narrative.LlmWriter)
    writer.settings = dict(SETTINGS["model"], server_side_fallback=False)
    writer.client, writer.name = Client(), "llm:test"
    with pytest.raises(narrative.FatalWriterError, match="400.*credit"):
        writer.write("system", "user")


class Refusing:
    name = "refusing"

    def __init__(self):
        self.calls = 0

    def write(self, system, user):
        self.calls += 1
        raise narrative.FatalWriterError("AuthenticationError 401: invalid x-api-key")


def test_a_fatal_error_stops_at_once_and_overwrites_nothing(tmp_path):
    (tmp_path / "memo.md").write_text("the earlier memo", encoding="utf-8")
    (tmp_path / "checks.json").write_text("[]", encoding="utf-8")
    settings = dict(SETTINGS, sections=[A_SECTION, A_SECTION])
    writer = Refusing()
    with pytest.raises(narrative.FatalWriterError, match="401"):
        narrative.run(a_facts_doc(), writer, tmp_path, settings)
    assert writer.calls == 1                     # no retry, no next section
    assert (tmp_path / "memo.md").read_text(encoding="utf-8") == "the earlier memo"
    assert (tmp_path / "checks.json").read_text(encoding="utf-8") == "[]"
    import json
    logged = [json.loads(l) for l in
              (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert logged[-1]["fatal_error"].startswith("AuthenticationError 401")
    assert "prompt" in logged[-1]


def test_the_cli_exits_non_zero_on_a_fatal_error(tmp_path, monkeypatch, capsys):
    import json
    from src import cli, fetch
    facts_path = tmp_path / "facts.json"
    facts_path.write_text(json.dumps(a_facts_doc()), encoding="utf-8")
    (tmp_path / "narrative").mkdir()
    (tmp_path / "narrative" / "memo.md").write_text("kept", encoding="utf-8")
    monkeypatch.setattr(cli, "load_api_key", lambda: True)
    monkeypatch.setattr(narrative, "make_writer", lambda settings: Refusing())
    monkeypatch.setattr(cli, "do_facts", lambda *a, **k: facts_path)
    monkeypatch.setattr(fetch, "company_dir", lambda *a, **k: tmp_path)
    assert cli.main(["narrate", "INFY"]) == 1
    out = capsys.readouterr().out
    assert "STOPPED" in out and "401" in out and "unchanged" in out
    assert (tmp_path / "narrative" / "memo.md").read_text(encoding="utf-8") == "kept"


# ---- LT: the locked upside comes from the sum of the parts -----------------

def test_add_sotp_adds_value_and_upside_and_relabels_gap():
    from types import SimpleNamespace
    from src.facts import FactSheet, add_sotp
    sheet = FactSheet()
    sheet.add("dcf_gap_value", -49.3, "%", "DCF gap used in the valuation pillar")
    card = SimpleNamespace(upside=-0.4932, upside_source=
                           "sum of the parts, base case at the 20% holding "
                           "discount (ASSUMPTION): 2,106 a share")
    result = SimpleNamespace(holding_company_discount=0.20,
                             per_share={"base": {"20%": 2106.0}})
    add_sotp(sheet, card, result)
    assert sheet.facts["sotp_value_base"]["display"] == "₹2,106.00"
    assert sheet.facts["sotp_upside"]["display"] == "-49%"
    assert "Sum-of-the-parts" in sheet.facts["dcf_gap_value"]["label"]


def test_add_sotp_does_nothing_for_a_dcf_company():
    from types import SimpleNamespace
    from src.facts import FactSheet, add_sotp
    sheet = FactSheet()
    add_sotp(sheet, SimpleNamespace(upside=-0.09, upside_source="DCF base case"),
             None)
    assert "sotp_upside" not in sheet.facts


# ---- the app's slider overrides --------------------------------------------

def test_discount_rate_override_wins_and_reports_implied_beta():
    from src import valuation
    settings = {"government_bond_yield": 0.07, "country_default_spread": 0.01,
                "equity_risk_premium": 0.08, "default_beta": 1.0,
                "betas": {"AAA": 1.5}, "discount_rate_overrides": {"AAA": 0.10}}
    rate, beta, source = valuation.capm_discount_rate(settings, "aaa")
    assert rate == 0.10 and abs(beta - 0.5) < 1e-12     # (0.10 - 0.06) / 0.08
    assert "set directly" in source
    del settings["discount_rate_overrides"]
    assert valuation.capm_discount_rate(settings, "AAA")[0] == 0.06 + 1.5 * 0.08


def test_apply_overrides_copies_and_rejects_unknown_keys():
    import pytest
    from src.cli import apply_overrides
    base = {"valuation": {"terminal_growth": 0.05, "growth_cap": 0.2}}
    out = apply_overrides(base, "aaa", {"discount_rate": 0.12,
                                        "terminal_growth": 0.04,
                                        "growth_cap": None})
    assert out["valuation"] == {"terminal_growth": 0.04, "growth_cap": 0.2,
                                "discount_rate_overrides": {"AAA": 0.12}}
    assert base["valuation"] == {"terminal_growth": 0.05, "growth_cap": 0.2}
    with pytest.raises(ValueError):
        apply_overrides(base, "AAA", {"beta": 1.0})


def test_caveat_lines_keep_the_text_and_name_peers():
    from src.facts import caveat_lines
    lines = caveat_lines("HINDUNILVR", {"HINDUNILVR": ["Ice cream  demerged."],
                                        "NESTLEIND": ["Year end moved."]})
    assert lines == ["Ice cream demerged.", "Peer NESTLEIND: Year end moved."]
    assert caveat_lines("INFY", {}) == []
