from src import compare


def doc():
    def f(value, unit, display):
        return {"value": value, "unit": unit, "display": display}
    return {"company_name": "Test Co", "ticker": "TST", "generated_on": "2026-12-08",
            "locked": {"verdict": "Buy", "price_as_of": "2026-12-08",
                       "display": {"price": "₹100.00", "fair_value_base": "₹120.00"}},
            "facts": {"price": f(100.0, "Rs", "₹100.00"),
                      "market_cap": f(505_900.0, "Rs cr", "₹5,05,900 cr"),
                      "revenue_fy25": f(900.0, "Rs cr", "₹900 cr"),
                      "revenue_fy26": f(1000.0, "Rs cr", "₹1,000 cr"),
                      "roe_fy26": f(31.21, "%", "31.2%"),
                      "profit_cagr_full": f(8.0, "%", "8.0%")}}


def statuses(text):
    return [(r["number"], r["status"], r.get("fact"))
            for r in compare.classify(text, doc())]


def test_headline_word_before_the_number_decides_the_fact():
    assert statuses("Revenue was ₹1,000 cr and ROE was 31.2%.") == [
        ("₹1,000 cr", "matched", "revenue_fy26"), ("31.2%", "matched", "roe_fy26")]


def test_a_named_year_is_compared_with_that_year():
    assert statuses("In FY25 revenue was ₹950 cr.") == [
        ("₹950 cr", "differs", "revenue_fy25")]


def test_coincidental_values_are_not_matched():
    # 8% equals profit_cagr_full, but nothing says this 8% is profit growth
    assert statuses("The DCF implies only 8% upside.") == [("8%", "not compared", None)]


def test_other_periods_and_conditions_are_not_compared():
    assert statuses("Revenue TTM was ₹1,100 cr.")[0][1] == "not compared"
    assert statuses("A price below ₹90 would change the call.")[0][1] == "not compared"


def test_lakh_crore_is_scaled_and_matched_at_its_precision():
    rows = compare.classify("Market cap ₹5.06 lakh cr.", doc())
    assert rows[0]["status"] == "matched" and rows[0]["fact"] == "market_cap"
    rows = compare.classify("Market cap ₹5.20 lakh cr.", doc())
    assert rows[0]["status"] == "differs"
    assert abs(rows[0]["gap"] - (520_000 / 505_900 - 1)) < 1e-9


def test_table_row_label_names_the_metric():
    table = "| Metric | FY26 |\n|---|---|\n| ROE | 30.0% |\n"
    rows = compare.classify(table, doc())
    assert [(r["status"], r.get("fact")) for r in rows] == [("differs", "roe_fy26")]


def test_crore_without_rupee_is_a_count_not_money():
    assert statuses("about 405 crore shares")[0][1] == "bare"


def test_links_are_not_read_as_numbers():
    assert statuses("[report](https://example.com/2025-26/q2/7823.pdf)") == []


def test_verdict_and_prompt():
    assert compare.chatbot_verdict("## Recommendation: HOLD - fair value") == "Hold"
    assert compare.chatbot_verdict("We would buy it.") == "Buy"
    prompt = compare.build_prompt(doc())
    assert "Test Co (NSE: TST) as of 2026-12-08" in prompt


def test_report_counts_and_rows():
    rows = compare.classify("Revenue was ₹1,000 cr. Price ₹110. 8% upside.", doc())
    body, counts = compare.report("TST", "answer.md", doc(), rows, "Hold")
    assert counts == {"matched": 1, "differs": 1, "not compared": 1, "bare": 0}
    assert "| Verdict | Buy | Hold |" in body
    assert "| ₹110 | ₹100.00 | `price` | +10.0% |" in body
