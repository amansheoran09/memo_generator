"""
Tests for the sum of the parts (src/sotp.py): the core's capital and return,
the investments split, the revenue reconciliation, the EBIT-based core DCF and
the combination.

All on the fake Screener table from conftest.py, with figures changed by hand
where a test needs a particular number. No real company data is read.
"""

import copy

import pytest

from src import sotp, valuation
from src.schema import DataFileError


# Replaces fields on the latest year of a table and returns the new table.
def with_latest(table, **changes):
    latest = table.latest().model_copy(update=changes)
    return table.model_copy(update={"years": table.years[:-1] + [latest]})


# Replaces fields on every year of a table.
def with_every_year(table, **changes):
    years = [row.model_copy(update=changes) for row in table.years]
    return table.model_copy(update={"years": years})


# A split spec for the fake table's latest year.
def split_spec(label, listed=None, unlisted=None, treasury=None,
               provisional=True, source="Annual report note 5"):
    def line(value):
        return {"value": value, "source": source if value is not None else None}
    return {label: {"provisional": provisional,
                    "listed_subsidiaries_at_cost": line(listed),
                    "unlisted_subsidiaries_and_jvs": line(unlisted),
                    "treasury": line(treasury)}}


# ------------------------------------------------------- core capital and ROCE


# core capital = 100 + 50 - 60 = 90; EBIT = 30 - 12 = 18; ROCE = 18 / 90 = 20%
def test_core_capital_leaves_out_the_investments(fake_table):
    row = fake_table.latest().model_copy(update={
        "total_equity": 100.0, "total_debt": 50.0, "investments": 60.0,
        "ebitda": 30.0, "depreciation": 12.0})
    assert sotp.core_capital_employed(row) == 90.0
    assert sotp.core_roce(row) == pytest.approx(20.0)


def test_core_roce_is_not_meaningful_without_positive_capital(fake_table):
    row = fake_table.latest().model_copy(update={
        "total_equity": 10.0, "total_debt": 0.0, "investments": 10.0})
    assert sotp.core_roce(row) is None


# ------------------------------------------------------------ investments split


def test_an_unsplit_row_is_valued_at_zero_and_the_memo_says_so(fake_table):
    row = with_latest(fake_table, investments=1000.0).latest()
    split = sotp.split_investments(row, None, 0.02)

    assert split.unclassified_cr == 1000.0
    assert split.treasury_cr is None and split.unlisted_at_book_cr is None
    assert split.gap_note.startswith(
        "Unlisted subsidiaries and treasury investments valued at zero "
        "pending annual-report split")


def test_a_full_split_that_ties_is_used_and_marked_provisional(fake_table):
    row = with_latest(fake_table, investments=1000.0).latest()
    split = sotp.split_investments(
        row, split_spec(row.label, listed=600, unlisted=300, treasury=100), 0.02)

    assert (split.listed_at_cost_cr, split.unlisted_at_book_cr,
            split.treasury_cr) == (600.0, 300.0, 100.0)
    assert split.unclassified_cr == 0.0
    assert split.gap_note is None
    assert split.sources["treasury"].startswith("PROVISIONAL")


def test_a_full_split_that_does_not_add_up_is_refused(fake_table):
    row = with_latest(fake_table, investments=1000.0).latest()
    with pytest.raises(DataFileError, match="account for the whole row"):
        sotp.split_investments(
            row, split_spec(row.label, listed=600, unlisted=300, treasury=50),
            0.02)


def test_a_split_larger_than_the_row_is_refused(fake_table):
    row = with_latest(fake_table, investments=1000.0).latest()
    with pytest.raises(DataFileError, match="more than"):
        sotp.split_investments(row, split_spec(row.label, listed=1100), 0.02)


def test_a_split_figure_without_a_source_is_refused(fake_table):
    row = with_latest(fake_table, investments=1000.0).latest()
    spec = split_spec(row.label, treasury=100)
    spec[row.label]["treasury"]["source"] = None
    with pytest.raises(DataFileError, match="no source"):
        sotp.split_investments(row, spec, 0.02)


def test_a_partial_split_names_only_what_is_still_missing(fake_table):
    row = with_latest(fake_table, investments=1000.0).latest()
    split = sotp.split_investments(row, split_spec(row.label, treasury=100), 0.02)

    assert split.treasury_cr == 100.0
    assert split.unclassified_cr == 900.0
    assert split.gap_note.startswith("Unlisted subsidiaries and JVs valued at zero")
    assert "treasury" not in split.gap_note.split("(")[0]


# ------------------------------------------------------- revenue reconciliation


def subsidiaries(*values):
    return [(f"SUB{i}", value, "src" if value is not None else "no export")
            for i, value in enumerate(values)]


# Standalone 600 plus the subsidiaries, against consolidated 1,000, with the
# 5% double-count limit.
def reconcile(fake_table, *sub_values):
    standalone = with_latest(fake_table, revenue=600.0).latest()
    consolidated = with_latest(fake_table, revenue=1000.0).latest()
    return sotp.check_revenue_reconciliation(
        standalone, consolidated, subsidiaries(*sub_values), 0.05)


# 600 + 150 + 100 = 850: short by 150 (15%). Expected - unlisted subsidiaries
# and eliminations - so a warning, worded for the memo, not a failure.
def test_parts_below_the_group_warn_and_name_the_shortfall(fake_table):
    check = reconcile(fake_table, 150.0, 100.0)
    assert not check.passed and check.severity == "warning"
    assert check.details["gap_cr"] == pytest.approx(150.0)
    assert ("revenue of unlisted subsidiaries and eliminations, not "
            "separately valued") in check.message


# 600 + 300 + 100 = 1,000 exactly, and 600 + 300 + 130 = 1,030 (3% over,
# inside the 5% allowed for intercompany sales): both pass.
def test_parts_at_or_slightly_above_the_group_pass(fake_table):
    assert reconcile(fake_table, 300.0, 100.0).passed
    assert reconcile(fake_table, 300.0, 130.0).passed


# 600 + 400 + 100 = 1,100: 10% more than the group. Something is counted
# twice, which is fatal.
def test_parts_well_above_the_group_fail_as_a_double_count(fake_table):
    check = reconcile(fake_table, 400.0, 100.0)
    assert not check.passed and check.severity == "fatal"
    assert "counted twice" in check.message
    assert check.details["gap_share"] == pytest.approx(-0.10)


def test_reconciliation_fails_when_a_subsidiary_revenue_is_missing(fake_table):
    row = fake_table.latest()
    check = sotp.check_revenue_reconciliation(
        row, row, subsidiaries(150.0, None), 0.05)
    assert not check.passed and check.severity == "fatal"
    assert "SUB1" in check.message and "no export" in check.message


def test_reconciliation_fails_when_the_two_exports_end_in_different_years(fake_table):
    consolidated = fake_table.years[-2]
    check = sotp.check_revenue_reconciliation(
        fake_table.latest(), consolidated, subsidiaries(1.0), 0.05)
    assert not check.passed and check.severity == "fatal"
    assert "same year" in check.message


# A lender's export: revenue labelled "Revenue", no operating expense rows and
# receivables blank in every year. The full parse rightly refuses it; the
# revenue the reconciliation needs is still read, from the same labels.
def test_a_lender_export_still_gives_its_revenue(tmp_path, screener_map,
                                                 assumptions):
    from openpyxl import load_workbook
    from src import clean
    from tests.conftest import write_fake_screener_file

    raw = tmp_path / "data" / "LENDER" / "raw"
    raw.mkdir(parents=True)
    expense_rows = ["Raw Material Cost", "Change in Inventory", "Power and Fuel",
                    "Other Mfr. Exp", "Employee Cost", "Selling and admin",
                    "Other Expenses"]
    path, years = write_fake_screener_file(
        raw / "lender.xlsx", drop_labels=expense_rows,
        blank_rows={"Receivables": list(range(6))})
    book = load_workbook(path)
    sheet = book["Data Sheet"]
    for row in sheet.iter_rows():
        if row[1].value == "Sales":
            row[1].value = "Revenue"
            break
    book.save(path)

    with pytest.raises(DataFileError):
        clean.build_financials(path, "LENDER", screener_map, assumptions)

    revenue = clean.read_revenue(path, screener_map)
    assert revenue["FY26"]["revenue"] == years[-1]["sales"]
    assert revenue["FY26"]["months"] == 12

    entry = {"ticker": "LENDER"}
    value, source = sotp.subsidiary_revenue(
        entry, "FY26", revenue["FY26"]["period_end"], tmp_path / "data")
    assert value == years[-1]["sales"]
    assert "lender.xlsx" in source


# A subsidiary with no Screener export falls back to its hand-entered revenue.
def test_subsidiary_revenue_falls_back_to_a_sourced_manual_entry(fake_table, tmp_path):
    row = fake_table.latest()
    entry = {"ticker": "NOSUCH",
             "revenue": {row.label: {"value": 321.0, "source": "AR p.10"}}}
    value, source = sotp.subsidiary_revenue(entry, row.label, row.period_end,
                                            tmp_path / "data")
    assert value == 321.0 and source == "AR p.10"

    value, why = sotp.subsidiary_revenue({"ticker": "NOSUCH"}, row.label,
                                         row.period_end, tmp_path / "data")
    assert value is None and "NOSUCH" in why


# -------------------------------------------------------------------- core DCF


def test_the_core_refuses_treasury_investments_on_the_standalone_export(fake_table):
    table = with_latest(fake_table, treasury_investments=50.0)
    split = sotp.split_investments(table.latest(), None, 0.02)
    with pytest.raises(DataFileError, match="investments_split"):
        sotp.core_table(table, split)


# The parent has no minority interest, and only the treasury line of the
# split is netted off debt - never the whole Investments row.
def test_core_net_debt_nets_off_only_the_treasury_line(fake_table):
    table = with_latest(fake_table, investments=1000.0, total_debt=500.0,
                        cash=100.0)
    split = sotp.split_investments(
        table.latest(), split_spec(table.latest().label, treasury=150), 0.02)
    core = sotp.core_table(table, split).latest()

    assert core.minority_interest == 0.0
    assert core.net_debt == pytest.approx(500.0 - 100.0 - 150.0)


# Year 1 on the EBIT basis, by hand:
#   revenue 1,000 x 1.10 = 1,100;  NOPAT = 1,100 x 10% x (1 - 25%) = 82.5
#   reinvestment = 10% / 20% = 50%;  FCF = 82.5 x 0.5 = 41.25
def test_the_explicit_stage_on_the_nopat_basis(fake_table, assumptions):
    table = with_latest(fake_table, revenue=1000.0)
    drivers = {"explicit_basis": "nopat", "fcf_margin": 0.5,
               "ebit_margin": 0.10, "tax_rate": 0.25, "start_growth": 0.10,
               "fade_to_growth": 0.10, "ronic": 0.15, "current_roic": 0.20,
               "beta": 1.0}
    result = valuation.run_dcf(table, "base", assumptions["valuation"], drivers)
    first = result.projections[0]

    assert result.explicit_basis == "nopat"
    assert first.revenue == pytest.approx(1100.0)
    assert first.nopat == pytest.approx(82.5)
    assert first.reinvestment_rate == pytest.approx(0.5)
    assert first.free_cash_flow == pytest.approx(41.25)
    # The historical cash margin of 50% is not what was projected.
    assert result.fcf_margin == pytest.approx(41.25 / 1100.0)


# Other Income - the subsidiary dividends - must not move the core at all.
def test_other_income_does_not_reach_the_core(fake_table, assumptions):
    split = sotp.split_investments(fake_table.latest(), None, 0.02)

    def core_value(table):
        drivers, _, _ = sotp.core_drivers(table, assumptions, beta=1.0,
                                          sector="capital_goods")
        core = sotp.core_table(table, split)
        return valuation.run_dcf(core, "base", assumptions["valuation"],
                                 drivers).equity_value

    plain = core_value(fake_table)
    rich = core_value(with_every_year(fake_table, other_income=99999.0))
    assert rich == pytest.approx(plain)


# The core is taxed at the statutory rate from config, whatever the parent's
# effective rate was: here every year is taxed at 10%, and the core still
# uses the config figure.
def test_the_core_uses_the_statutory_tax_rate(fake_table, assumptions):
    table = with_every_year(fake_table, tax=1.0)
    drivers, notes, _ = sotp.core_drivers(table, assumptions, beta=1.0,
                                          sector="capital_goods")
    statutory = assumptions["valuation"]["sum_of_the_parts"]["core_tax_rate"]
    assert drivers["tax_rate"] == statutory
    assert not any("TO CONFIRM" in note for note in notes)

    # While a rate is unconfirmed, every run says so.
    pending = copy.deepcopy(assumptions)
    pending["valuation"]["sum_of_the_parts"]["core_tax_rate_to_confirm"] = "x"
    _, notes, _ = sotp.core_drivers(table, pending, beta=1.0,
                                    sector="capital_goods")
    assert any("TO CONFIRM: x" in note for note in notes)


# Components must add up to their line: 600 + 400 = 1,000 is accepted and
# kept; 600 + 300 against 1,000 means one was typed wrongly.
def test_split_components_must_add_up_to_their_line(fake_table):
    row = with_latest(fake_table, investments=1000.0).latest()
    spec = split_spec(row.label, treasury=1000)
    spec[row.label]["treasury"]["components"] = [
        {"name": "Bonds", "value": 600.0}, {"name": "InvITs", "value": 400.0}]
    split = sotp.split_investments(row, spec, 0.02)
    assert [c["name"] for c in split.components["treasury"]] == ["Bonds", "InvITs"]

    spec[row.label]["treasury"]["components"][1]["value"] = 300.0
    with pytest.raises(DataFileError, match="components"):
        sotp.split_investments(row, spec, 0.02)


# Assets held for sale are netted off debt beside treasury: 500 - 100 - 150
# - 80 = 170. Until a figure is supplied, nothing is counted.
def test_assets_held_for_sale_are_cash_like(fake_table):
    table = with_latest(fake_table, investments=1000.0, total_debt=500.0,
                        cash=100.0)
    split = sotp.split_investments(
        table.latest(), split_spec(table.latest().label, treasury=150), 0.02)
    label = table.latest().label

    value, name, source, question = sotp.held_for_sale(
        {label: {"label": "Metro", "value": 80.0, "source": "BS p.1"}}, label)
    core = sotp.core_table(table, split, value, source).latest()
    assert core.net_debt == pytest.approx(170.0)
    assert "assets held for sale: BS p.1" in core.field_sources["treasury_investments"]

    value, _, _, question = sotp.held_for_sale(
        {label: {"value": None, "open_question": "is it there?"}}, label)
    assert value is None and question == "is it there?"
    with pytest.raises(DataFileError, match="no source"):
        sotp.held_for_sale({label: {"value": 80.0}}, label)


# --------------------------------------------------------------- listed stakes


# An exact share count is valued at the price, in Rs crore:
#   203,169,279 shares x Rs 4,546.80 / 10^7 = Rs 92,377.0 cr
# and the stake it implies is that over the market cap.
def test_a_share_count_is_valued_at_the_price(monkeypatch):
    from src import fetch

    record = {"name": "LTM", "price": 4546.8, "market_cap_cr": 134811.24,
              "source": "quote"}
    monkeypatch.setattr(fetch, "load_market_caps",
                        lambda symbols, *args, **kwargs:
                        ({s: dict(record) for s in symbols}, {}))
    manual = {"sum_of_the_parts": {"listed_subsidiaries": [
        {"ticker": "LTIM", "shares": 203169279, "yahoo_symbol": "LTM.NS"}]}}

    parts, totals, _ = valuation.listed_stakes_value("LT", manual)
    expected = 203169279 * 4546.8 / 1e7
    assert parts[0]["stake_value_cr"] == pytest.approx(expected)
    assert expected == pytest.approx(92377.0, abs=0.1)
    assert parts[0]["stake"] == pytest.approx(expected / 134811.24)
    assert totals[0.0] == pytest.approx(expected)


# ------------------------------------------------------------- the combination


# (1,000 + 2,000 x (1 - 20%) + 300) / 100 = 29.0
def test_combined_value_per_share():
    assert sotp.combined_per_share(1000.0, 2000.0, 0.20, 300.0, 100.0) == \
        pytest.approx(29.0)


def test_an_exclusion_without_a_basis_is_reported_as_unconfirmed():
    lines, gaps = sotp.excluded_lines([
        {"name": "A", "reason": "held for sale", "basis": "separate subsidiary"},
        {"name": "B", "reason": "held for sale", "provisional": True}])
    assert "separate subsidiary" in lines[0]
    assert lines[1].startswith("PROVISIONAL - B") and "unconfirmed" in lines[1]
    assert gaps == ["B: exclusion from the core is unconfirmed"]


# End to end on fake tables: the combined value is withheld when the parts do
# not reconcile, and given when they do.
def run_sotp(fake_table, assumptions, monkeypatch, tmp_path, sub_revenue,
             include_unreconciled=False):
    standalone = with_latest(fake_table, revenue=600.0, investments=1000.0)
    consolidated = with_latest(fake_table, revenue=1000.0)
    label = standalone.latest().label
    manual = {
        "standalone": {"investments_split": split_spec(label, unlisted=200.0)},
        "sum_of_the_parts": {
            "holding_company_discount": 0.20,
            "listed_subsidiaries": [{
                "ticker": "SUB", "name": "Sub", "stake": 0.5,
                "revenue": {label: {"value": sub_revenue, "source": "AR"}}}],
        },
    }
    monkeypatch.setattr(
        valuation, "listed_stakes_value",
        lambda *args, **kwargs: ([{"ticker": "SUB", "stake_value_cr": 500.0}],
                                 {0.0: 500.0}, []))
    return sotp.value_sum_of_the_parts(
        standalone, consolidated, assumptions, beta=1.0, manual=manual,
        data_dir=tmp_path / "data", include_unreconciled=include_unreconciled)


# 600 + 500 = 1,100 against 1,000: a double count, so withheld.
def test_the_combined_value_is_withheld_on_a_double_count(
        fake_table, assumptions, monkeypatch, tmp_path):
    result = run_sotp(fake_table, assumptions, monkeypatch, tmp_path, 500.0)
    assert result.reconciliation.severity == "fatal"
    assert result.per_share is None
    assert "reconciliation failed" in result.per_share_withheld_reason

    shown = run_sotp(fake_table, assumptions, monkeypatch, tmp_path, 500.0,
                     include_unreconciled=True)
    assert shown.per_share is not None
    assert any(note.startswith("UNRECONCILED") for note in shown.notes)


# 600 + 100 = 700 against 1,000: short, which is a warning. The value is
# given, and the shortfall goes in the memo's known gaps.
def test_a_shortfall_gives_the_value_and_names_the_gap(
        fake_table, assumptions, monkeypatch, tmp_path):
    result = run_sotp(fake_table, assumptions, monkeypatch, tmp_path, 100.0)
    assert result.reconciliation.severity == "warning"
    assert result.per_share is not None
    assert any("Rs 300 cr" in gap and "not separately valued" in gap
               for gap in result.known_gaps)


# The one-line sensitivity is the same base case on the OCF - capex margin.
def test_the_cash_basis_sensitivity(fake_table, assumptions, monkeypatch,
                                    tmp_path):
    result = run_sotp(fake_table, assumptions, monkeypatch, tmp_path, 400.0)
    cash = result.cash_basis_sensitivity
    assert cash["fcf_margin"] != pytest.approx(cash["ebit_basis_year1_margin"])
    assert cash["per_share"] == pytest.approx(
        (cash["core_equity_cr"] + 500.0 * 0.8 + 200.0)
        / result.shares_outstanding)
    assert cash["core_equity_cr"] != pytest.approx(
        result.core["base"].equity_value)


def test_the_combined_value_adds_the_parts(fake_table, assumptions,
                                           monkeypatch, tmp_path):
    result = run_sotp(fake_table, assumptions, monkeypatch, tmp_path, 400.0)
    assert result.reconciliation.passed                # 1,000 against 1,000
    core = result.core["base"].equity_value
    shares = result.shares_outstanding
    assert result.per_share["base"]["20%"] == pytest.approx(
        (core + 500.0 * 0.8 + 200.0) / shares)
    assert result.per_share["base"]["0%"] == pytest.approx(
        (core + 500.0 + 200.0) / shares)
    # Only the treasury line was missing from the split, and the memo says so.
    assert any(gap.startswith("Treasury investments valued at zero")
               for gap in result.known_gaps)
    # The holding discount is labelled a judgement, not a pending fact.
    assert any(gap.startswith("ASSUMPTION: the 20% holding company discount")
               for gap in result.known_gaps)
    assert not any("PROVISIONAL" in gap for gap in result.known_gaps)


# ------------------------------------------- core figures for the scorecard (L&T)

# core ROE = (EBIT - Interest) x (1 - t) / average (Equity - Investments)
def test_core_roe_formula(fake_table):
    previous = fake_table.years[-2].model_copy(update={
        "total_equity": 1500.0, "investments": 700.0})          # core 800
    row = fake_table.latest().model_copy(update={
        "total_equity": 1700.0, "investments": 500.0,           # core 1,200
        "interest": 20.0})
    value, equity = sotp.core_roe(row, previous, 0.25)
    assert equity == 1000.0
    assert value == pytest.approx((row.ebit - 20.0) * 0.75 / 1000.0 * 100)


def test_core_roe_not_meaningful_without_positive_core_equity(fake_table):
    row = fake_table.latest().model_copy(update={
        "total_equity": 500.0, "investments": 600.0})
    assert sotp.core_roe(row, None, 0.25)[0] is None


# core D/E = (Debt - Cash - cash-like) / (Equity - Investments); negative is
# net cash. L&T FY26: (12,658 - 7,544 - 29,169 - 1,400) / (74,533 - 56,606).
def test_core_debt_to_equity_nets_the_cash_like_items(fake_table):
    row = fake_table.latest().model_copy(update={
        "total_debt": 12657.97, "cash": 7544.32, "total_equity": 74532.90,
        "investments": 56606.47})
    value, net, equity = sotp.core_debt_to_equity(row, 29168.93 + 1400.00)
    assert net == pytest.approx(-25455.28, abs=0.01)
    assert value == pytest.approx(-25455.28 / 17926.43)


# The core metric set swaps ROE, ROCE and D/E for the core versions and keeps
# every other ratio from the standalone export.
def test_core_metric_set_replaces_three_ratios(
        fake_table, assumptions, monkeypatch, tmp_path):
    result = run_sotp(fake_table, assumptions, monkeypatch, tmp_path, 100.0)
    standalone = with_latest(fake_table, revenue=600.0, investments=1000.0)
    core = sotp.core_metric_set(standalone, result, assumptions)
    latest = standalone.latest()
    assert core.series("roce")[-1].name == "Core ROCE"
    assert core.series("roce")[-1].value == pytest.approx(sotp.core_roce(latest))
    de = core.series("debt_to_equity")[-1]
    assert de.inputs["cash_like"] == ((result.investments.treasury_cr or 0.0)
                                      + (result.held_for_sale_cr or 0.0))
    # earlier years net off cash only
    assert core.series("debt_to_equity")[0].inputs["cash_like"] == 0.0
    assert core.series("cash_conversion")          # kept from the standalone
    assert len(core.series("roe")) == assumptions["data"]["window_years"]
