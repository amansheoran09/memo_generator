import datetime as dt
import json

import pytest

from src import app_support as support
from src import config

MEMO = """# Co (CO)

## Thesis

- one [1]

## Growth

Text [2].

## Scorecard

| a |
"""


def test_memo_sections_takes_only_ai_sections():
    sections = support.memo_sections(MEMO)
    assert sections == {"Thesis": "- one [1]", "Growth": "Text [2]."}


def test_slider_defaults_use_company_rate_as_a_fraction():
    doc = {"facts": {"discount_rate": {"value": 11.1, "unit": "%"}}}
    defaults = support.slider_defaults(doc)
    valuation = config.load_assumptions()["valuation"]
    assert defaults["discount_rate"] == pytest.approx(0.111)
    assert defaults["terminal_growth"] == valuation["terminal_growth"]
    assert defaults["growth_cap"] == valuation["growth_cap"]


def test_feedback_keeps_both_versions_only_when_edited(tmp_path):
    day1 = dt.datetime(2026, 12, 1, 10)
    day2 = dt.datetime(2026, 12, 2, 10)
    same = support.save_feedback("CO", "Thesis", 4, "text", "text ", tmp_path, day1)
    edit = support.save_feedback("CO", "Thesis", 2, "text", "better", tmp_path, day1)
    support.save_feedback("CO", "Growth", 5, "g", "g", tmp_path, day2)
    assert same["edited"] is None and edit["edited"] == "better"
    entries = support.load_feedback("CO", tmp_path)
    assert len(entries) == 3
    # average per day: (4 + 2) / 2 on day 1, 5 on day 2
    assert support.rating_trend(entries) == {"2026-12-01": 3.0, "2026-12-02": 5.0}
    with pytest.raises(ValueError):
        support.save_feedback("CO", "Thesis", 6, "t", "t", tmp_path)


def test_check_rows_join_problems():
    rows = support.check_rows([{"section": "growth", "source": "ai",
                                "attempts": 2, "numbers_checked": 9,
                                "unverified_numbers": 0,
                                "problems_by_attempt": [["3 numbers"], []]}])
    assert rows[0]["problems"] == "3 numbers" and rows[0]["attempts"] == 2


def test_every_published_company_loads():
    tickers = support.companies()
    assert tickers, "results/ is empty"
    for ticker in tickers:
        result = support.load_result(ticker)
        assert result["facts"]["ticker"] == ticker
        assert all(c["unverified_numbers"] == 0 for c in result["checks"])
        assert support.flag_rows(result["facts"])


def test_app_runs_without_errors():
    testing = pytest.importorskip("streamlit.testing.v1")
    app = testing.AppTest.from_file(str(config.PROJECT_ROOT / "app.py"),
                                    default_timeout=60)
    app.run()
    assert not app.exception
    assert len(app.tabs) == 5


def test_app_slider_reruns_when_data_cache_exists():
    testing = pytest.importorskip("streamlit.testing.v1")
    if not support.has_local_data("INFY"):
        pytest.skip("needs the local data/ cache")
    app = testing.AppTest.from_file(str(config.PROJECT_ROOT / "app.py"),
                                    default_timeout=120)
    app.run()
    app.sidebar.slider[0].set_value(0.09).run()
    assert not app.exception
    assert any("With your assumptions" in h.value for h in app.subheader)
