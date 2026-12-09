import json
import pathlib

import pytest

from src import render


def fact(value, display):
    return {"value": value, "display": display}


def facts_doc(sotp=False):
    facts = {}
    for i, year in enumerate(["fy24", "fy25", "fy26"]):
        facts[f"revenue_{year}"] = fact(100 + i, f"₹{100 + i} cr")
        facts[f"net_profit_{year}"] = fact(10 + i, f"₹{10 + i} cr")
        facts[f"ebitda_margin_{year}"] = fact(20.0, "20.0%")
        facts[f"net_margin_{year}"] = fact(10.0, "10.0%")
    for key in ("growth", "quality", "balance_sheet", "valuation", "red_flags"):
        facts[f"score_{key}"] = fact(7.0, "7/10")
    facts["score_overall"] = fact(7.0, "7/10")
    if sotp:
        facts["sotp_value_base"] = fact(150.0, "₹150.00")
    return {"company_name": "Test Co", "ticker": "TST", "facts": facts,
            "locked": {"price": 120.0, "fair_value_bear": 80.0,
                       "fair_value_base": 100.0, "fair_value_bull": 130.0,
                       "display": {"price": "₹120.00", "fair_value_bear": "₹80.00",
                                   "fair_value_base": "₹100.00",
                                   "fair_value_bull": "₹130.00"}}}


def test_fact_years_sorted_from_ids():
    facts = {"revenue_fy26": {}, "revenue_fy24": {}, "revenue_cagr_5y": {}}
    assert render.fact_years(facts, "revenue") == ["FY24", "FY26"]


def test_split_memo_before_heading_or_at_end():
    memo = "# T\n\n## Risks\nx\n\n## Scorecard\n| a |"
    before, after = render.split_memo(memo, "Scorecard")
    assert before.endswith("x\n") and after.startswith("\n## Scorecard")
    assert render.split_memo(memo, "Missing") == (memo, "")


def test_render_html_has_four_charts_with_display_strings():
    memo = "# Test Co (TST)\n\n## Thesis\n- a\n\n## Scorecard\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"
    html = render.render_html(memo, facts_doc())
    assert html.count("data:image/png;base64,") == 4
    assert html.index("Charts") < html.index("Scorecard")
    assert "<table>" in html                       # Markdown tables rendered
    assert "FY26: revenue ₹102 cr, net profit ₹12 cr." in html


def test_valuation_caption_names_sotp_only_when_present():
    settings = render.load_settings()
    plain = render.valuation_chart(facts_doc(), settings)["caption"]
    lt = render.valuation_chart(facts_doc(sotp=True), settings)["caption"]
    assert "sum-of-the-parts" not in plain and "sum-of-the-parts" in lt


def test_write_pdf_falls_back_and_reports_every_reason(tmp_path, monkeypatch):
    def fails(name):
        def engine(*_):
            raise render.PdfUnavailable(f"{name} missing")
        return engine

    def works(html, pdf, settings):
        pdf.write_bytes(b"%PDF")

    settings = {"pdf": {"engines": ["weasyprint", "browser"]}}
    monkeypatch.setattr(render, "ENGINES", {"weasyprint": fails("weasy"),
                                            "browser": works})
    assert render.write_pdf(tmp_path / "m.html", tmp_path / "m.pdf",
                            settings) == "browser"
    monkeypatch.setattr(render, "ENGINES", {"weasyprint": fails("weasy"),
                                            "browser": fails("browser")})
    with pytest.raises(render.PdfUnavailable, match="weasy missing; browser missing"):
        render.write_pdf(tmp_path / "m.html", tmp_path / "m.pdf", settings)


def test_render_company_keeps_html_when_no_pdf_engine(tmp_path, monkeypatch):
    folder = tmp_path / "TST"
    folder.mkdir()
    (folder / "memo.md").write_text("# Test Co\n\n## Scorecard\n", encoding="utf-8")
    (folder / "facts.json").write_text(json.dumps(facts_doc()), encoding="utf-8")

    def no_pdf(*_):
        raise render.PdfUnavailable("no engine")

    monkeypatch.setattr(render, "write_pdf", no_pdf)
    html, pdf, why = render.render_company("TST", results_dir=tmp_path)
    assert pathlib.Path(html).exists() and pdf is None and why == "no engine"
