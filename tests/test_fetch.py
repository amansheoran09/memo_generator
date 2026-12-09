"""
Tests for the data layer plumbing (Step 2.4): finding the download, caching the
cleaned data, and the price snapshot.

None of these tests touch the network: prices are either hand-made DataFrames
or read from a cached CSV.
"""

import datetime as dt
import json
import os

import pandas as pd
import pytest

from src import fetch
from src.schema import DataFileError, DataValidationError


# ------------------------------------------------------- finding the download


def test_newest_export_is_used(company_data_dir):
    data_dir, _ = company_data_dir()
    raw = fetch.raw_dir("FAKE", data_dir)

    older = raw / "export.xlsx"
    newer = raw / "export_2.xlsx"
    newer.write_bytes(older.read_bytes())
    os.utime(older, (1_600_000_000, 1_600_000_000))     # make it clearly older

    assert fetch.find_raw_export("FAKE", data_dir).name == "export_2.xlsx"


def test_excel_temporary_files_are_ignored(company_data_dir):
    data_dir, _ = company_data_dir()
    raw = fetch.raw_dir("FAKE", data_dir)
    (raw / "~$export.xlsx").write_bytes(b"not a real file")

    assert fetch.find_raw_export("FAKE", data_dir).name == "export.xlsx"


def test_missing_folder_says_where_to_put_the_file(tmp_path):
    with pytest.raises(DataFileError) as error:
        fetch.find_raw_export("NOPE", tmp_path / "data")
    assert "raw" in str(error.value)


def test_empty_folder_says_what_to_download(tmp_path):
    folder = tmp_path / "data" / "NOPE" / "raw"
    folder.mkdir(parents=True)
    with pytest.raises(DataFileError) as error:
        fetch.find_raw_export("NOPE", tmp_path / "data")
    assert "Export to Excel" in str(error.value)


# The consolidated hand-entered figures must never reach the standalone export:
# a parent-only statement has no minority interest, and its exceptional items
# are different numbers. Same fake file in both folders, so any difference in
# the loaded figures can only come from which manual block was used.
def test_standalone_export_reads_only_the_standalone_manual_block(
        company_data_dir, monkeypatch):
    data_dir, _ = company_data_dir()
    standalone = data_dir / "FAKE" / "standalone"
    standalone.mkdir()
    (standalone / "export.xlsx").write_bytes(
        (fetch.raw_dir("FAKE", data_dir) / "export.xlsx").read_bytes())
    label = fetch.load_financials("FAKE", data_dir).latest().label

    manual = {
        "minority_interest": {label: {"value": 999.0, "source": "consolidated"}},
        "exceptional_items": {label: {"value": -11.0, "source": "consolidated"}},
        "standalone": {
            "exceptional_items": {label: {"value": -77.0, "source": "standalone"}},
        },
    }
    monkeypatch.setattr(fetch.config, "manual_figures_for",
                        lambda ticker, config_dir=None: manual)

    consolidated = fetch.load_financials("FAKE", data_dir).latest()
    parent = fetch.load_financials("FAKE", data_dir,
                                   subfolder="standalone").latest()

    assert consolidated.minority_interest == 999.0
    assert consolidated.exceptional_items == -11.0
    assert parent.minority_interest is None
    assert parent.exceptional_items == -77.0


# -------------------------------------------------------------- price snapshot


# A small hand-made price history: one year of rising prices.
def fake_prices(last_close=500.0, days=400):
    end = dt.date(2026, 4, 1)
    rows = []
    for i in range(days):
        day = end - dt.timedelta(days=days - 1 - i)
        rows.append({"date": day, "close": last_close - (days - 1 - i) * 0.5})
    return pd.DataFrame(rows)


def test_market_cap_is_price_times_shares_in_crore(fake_table):
    prices = fake_prices(last_close=500.0)
    snapshot = fetch.build_price_snapshot("FAKE", "FAKE.NS", prices, fake_table,
                                          "test")

    shares = fake_table.latest().shares_outstanding
    assert snapshot.close == 500.0
    assert snapshot.as_of == dt.date(2026, 4, 1)
    assert snapshot.market_cap_cr == pytest.approx(500.0 * shares)
    assert snapshot.shares_outstanding_cr == shares
    assert "FAKE.NS" in snapshot.source


def test_52_week_high_and_low_come_from_the_last_year_only(fake_table):
    prices = fake_prices(last_close=500.0, days=400)
    snapshot = fetch.build_price_snapshot("FAKE", "FAKE.NS", prices, fake_table,
                                          "test")
    # Prices rise by 0.5 a day, so the low is the close 365 days back,
    # not the oldest price in the 400-day file.
    assert snapshot.week52_high == pytest.approx(500.0)
    assert snapshot.week52_low == pytest.approx(500.0 - 365 * 0.5)


def test_stale_prices_are_flagged(fake_table, assumptions):
    prices = fake_prices(last_close=500.0)
    snapshot = fetch.build_price_snapshot("FAKE", "FAKE.NS", prices, fake_table,
                                          "test")
    limit = assumptions["price"]["max_staleness_days"]
    fresh_day = snapshot.as_of + dt.timedelta(days=limit)
    stale_day = snapshot.as_of + dt.timedelta(days=limit + 1)

    assert not fetch.price_is_stale(snapshot, assumptions, today=fresh_day)
    assert fetch.price_is_stale(snapshot, assumptions, today=stale_day)


def test_offline_mode_reads_cached_prices(company_data_dir):
    data_dir, _ = company_data_dir()
    clean = fetch.clean_dir("FAKE", data_dir)
    clean.mkdir(parents=True, exist_ok=True)
    fake_prices().to_csv(clean / "prices.csv", index=False)

    prices, source = fetch.load_price_history("FAKE", "FAKE.NS", 5, data_dir,
                                              offline=True)
    assert source == "cache"
    assert len(prices) == 400


def test_offline_mode_without_a_cache_stops(company_data_dir):
    data_dir, _ = company_data_dir()
    with pytest.raises(DataFileError) as error:
        fetch.load_price_history("FAKE", "FAKE.NS", 5, data_dir, offline=True)
    assert "no cached prices" in str(error.value)


# ---------------------------------------------------------------------- cache


def test_load_company_caches_everything(company_data_dir):
    data_dir, years = company_data_dir()
    data = fetch.load_company("FAKE", data_dir=data_dir, with_prices=False)

    assert data.validation.ok
    assert data.financials.latest().revenue == years[-1]["sales"]

    clean = fetch.clean_dir("FAKE", data_dir)
    for name in ("financials.csv", "financials.json", "validation.json",
                 "manifest.json"):
        assert (clean / name).exists(), name

    table = pd.read_csv(clean / "financials.csv")
    assert list(table["label"]) == data.financials.labels()
    assert "source" in table.columns


def test_manifest_records_the_source_and_both_dates(company_data_dir):
    data_dir, _ = company_data_dir()
    fetch.load_company("FAKE", data_dir=data_dir, with_prices=False)

    manifest = json.loads(
        (fetch.clean_dir("FAKE", data_dir) / "manifest.json").read_text())

    assert manifest["ticker"] == "FAKE"
    assert manifest["source_file"] == "export.xlsx"
    assert len(manifest["source_sha256"]) == 64
    assert manifest["downloaded_on"]
    assert manifest["parsed_on"]
    assert manifest["unit"] == "INR_crore"
    assert manifest["validation_ok"] is True
    assert manifest["years"][-1] == "FY26"


def test_bad_data_is_still_cached_but_raises(company_data_dir):
    def break_net_profit(years):
        years[-1]["net_profit"] = years[-1]["net_profit"] * 3

    data_dir, _ = company_data_dir(edit=break_net_profit)

    with pytest.raises(DataValidationError) as error:
        fetch.load_company("FAKE", data_dir=data_dir, with_prices=False)

    # The report is saved first, so the app can show which check failed.
    report = json.loads(
        (fetch.clean_dir("FAKE", data_dir) / "validation.json").read_text())
    failed = [c["name"] for c in report["checks"] if not c["passed"]]
    assert "pbt_minus_tax_equals_net_profit" in failed
    assert "pbt_minus_tax_equals_net_profit" in str(error.value)


def test_no_prices_are_fetched_when_validation_fails(company_data_dir):
    def break_net_profit(years):
        years[-1]["net_profit"] = years[-1]["net_profit"] * 3

    data_dir, _ = company_data_dir(edit=break_net_profit)
    with pytest.raises(DataValidationError):
        fetch.load_company("FAKE", data_dir=data_dir, with_prices=True)

    # with_prices was True but the data was bad, so nothing was downloaded.
    assert not (fetch.clean_dir("FAKE", data_dir) / "prices.csv").exists()


def test_raise_on_fail_false_returns_the_report_instead(company_data_dir):
    def break_net_profit(years):
        years[-1]["net_profit"] = years[-1]["net_profit"] * 3

    data_dir, _ = company_data_dir(edit=break_net_profit)
    data = fetch.load_company("FAKE", data_dir=data_dir, with_prices=False,
                              raise_on_fail=False)
    assert not data.validation.ok
    assert data.cache_dir is not None
