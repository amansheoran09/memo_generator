"""
Tests for reading the Screener export into our standard table (Step 2.2).

Every number the parser produces is checked against the number the fake file
was built from, and every derived field is checked against its formula.
"""

import datetime as dt

import pytest

from src.clean import (
    build_financials,
    fiscal_year_from_date,
    fy_label,
    months_between,
    parse_period_end,
)
from src.schema import DataFileError


# ---------------------------------------------------------------- small helpers


def test_fiscal_year_is_named_after_the_march_it_ends_in():
    assert fiscal_year_from_date(dt.date(2026, 3, 31), 3) == 2026
    assert fiscal_year_from_date(dt.date(2025, 3, 31), 3) == 2025
    # A December year end falls in the financial year ending next March.
    assert fiscal_year_from_date(dt.date(2025, 12, 31), 3) == 2026


def test_fy_label():
    assert fy_label(2026) == "FY26"
    assert fy_label(2009) == "FY09"


def test_parse_period_end_handles_dates_and_text():
    assert parse_period_end(dt.date(2026, 3, 31)) == dt.date(2026, 3, 31)
    assert parse_period_end(dt.datetime(2026, 3, 31, 0, 0)) == dt.date(2026, 3, 31)
    assert parse_period_end("2026-03-31") == dt.date(2026, 3, 31)
    assert parse_period_end("Mar 2026") == dt.date(2026, 3, 1)
    assert parse_period_end("not a date") is None
    assert parse_period_end(None) is None


# ---------------------------------------------------------------------- parsing


def test_all_years_are_read_oldest_first(fake_table):
    assert fake_table.labels() == ["FY21", "FY22", "FY23", "FY24", "FY25", "FY26"]
    assert fake_table.latest().label == "FY26"
    assert fake_table.latest().period_end == dt.date(2026, 3, 31)


def test_company_name_comes_from_the_company_name_row(fake_table):
    # The real export writes it as a label/value pair:
    #   COMPANY NAME | INFOSYS LTD
    assert fake_table.company_name == "FAKECO LIMITED"


def test_company_name_falls_back_to_the_first_line_of_text(build_fake_table):
    table, _ = build_fake_table(name_row=False)
    assert table.company_name == "FAKECO LIMITED"


def test_given_company_name_wins_over_the_file(make_screener_file, screener_map,
                                               assumptions):
    path, _ = make_screener_file()
    table = build_financials(path, "FAKE", screener_map, assumptions,
                             company_name="Fake Company Ltd")
    assert table.company_name == "Fake Company Ltd"


def test_figures_read_straight_from_the_file(build_fake_table):
    table, years = build_fake_table()
    for row, expected in zip(table.years, years):
        assert row.revenue == expected["sales"]
        assert row.depreciation == expected["depreciation"]
        assert row.interest == expected["interest"]
        assert row.pbt == expected["pbt"]
        assert row.tax == expected["tax"]
        assert row.net_profit == expected["net_profit"]
        assert row.total_debt == expected["borrowings"]
        assert row.cash == expected["cash"]
        assert row.operating_cash_flow == expected["operating_cash_flow"]
        assert row.debtors == expected["receivables"]
        assert row.inventory == expected["inventory"]
        assert row.other_income == expected["other_income"]
        assert row.face_value == expected["face_value"]
        assert row.dividend_amount == expected["dividend"]


def test_ebitda_is_sales_minus_the_expense_rows(build_fake_table):
    table, years = build_fake_table()
    for row, expected in zip(table.years, years):
        assert row.ebitda == pytest.approx(expected["ebitda"], abs=0.01)
        assert "ebitda" in row.derived


def test_change_in_inventory_is_subtracted_not_added(build_fake_table):
    # Goods made but not sold are not a cost of this year's sales, so the row
    # reduces expenses. Adding it instead understates EBITDA by twice the
    # figure - which is what happened on the real files until it was caught.
    table, years = build_fake_table()
    for row, expected in zip(table.years, years):
        added_by_mistake = (expected["sales"]
                            - (expected["raw_material"] + expected["power_and_fuel"]
                               + expected["other_mfr"] + expected["employee"]
                               + expected["selling_admin"] + expected["other_expenses"]
                               + expected["change_in_inventory"]))
        assert row.ebitda == pytest.approx(
            added_by_mistake + 2 * expected["change_in_inventory"], abs=0.02)
    assert any("+ Change in Inventory" in note for note in table.notes)


def test_ebitda_reconciles_to_reported_pbt(build_fake_table, assumptions):
    # The real test of the expense signs: EBITDA + Other Income - Depreciation
    # - Interest must come back to the PBT printed in the file.
    table, _ = build_fake_table()
    for row in table.years:
        implied = (row.ebitda + (row.other_income or 0.0)
                   - row.depreciation - row.interest)
        assert implied == pytest.approx(row.pbt, abs=0.05)


def test_blank_expense_cells_are_read_as_nil(build_fake_table):
    # TCS reports Change in Inventory in FY17 only; the other nine years are
    # blank and must not cost us the whole year.
    table, years = build_fake_table(
        blank_rows={"Change in Inventory": [1, 2, 3, 4, 5],
                    "Power and Fuel": list(range(6))})
    assert len(table.years) == 6
    expected_latest = (years[-1]["sales"]
                       - (years[-1]["raw_material"] + years[-1]["other_mfr"]
                          + years[-1]["employee"] + years[-1]["selling_admin"]
                          + years[-1]["other_expenses"]))
    assert table.latest().ebitda == pytest.approx(expected_latest, abs=0.02)
    assert any("Blank expense cells read as nil" in note for note in table.notes)


def test_total_equity_is_share_capital_plus_reserves(build_fake_table):
    table, years = build_fake_table()
    for row, expected in zip(table.years, years):
        assert row.total_equity == pytest.approx(
            expected["equity_capital"] + expected["reserves"], abs=0.01)
        assert row.derived["total_equity"] == "Equity Share Capital + Reserves"


def test_capex_is_derived_from_the_change_in_fixed_assets(build_fake_table):
    table, years = build_fake_table()

    # The oldest year has no previous year, so capex stays unknown rather than
    # being guessed.
    assert table.years[0].capex is None
    assert table.years[0].free_cash_flow is None

    for i in range(1, len(years)):
        now, before = years[i], years[i - 1]
        expected = ((now["net_block"] + now["cwip"])
                    - (before["net_block"] + before["cwip"])
                    + now["depreciation"])
        assert table.years[i].capex == pytest.approx(expected, abs=0.01)
        assert "capex" in table.years[i].derived


def test_a_reported_capex_row_is_used_instead_of_the_formula(
        make_screener_file, screener_map, assumptions):
    # The standard Screener export has no capex row, so the derived formula is
    # the normal path. If a file does have one, the config alias must win.
    from openpyxl import load_workbook

    path, years = make_screener_file()
    workbook = load_workbook(path)
    sheet = workbook["Data Sheet"]

    # Add "Fixed assets purchased" just under the operating cash flow row, so
    # it sits inside the CASH FLOW section.
    target = None
    for row in range(1, sheet.max_row + 1):
        if sheet.cell(row=row, column=2).value == "Cash from Operating Activity":
            target = row
            break
    assert target is not None

    sheet.insert_rows(target + 1)
    sheet.cell(row=target + 1, column=2, value="Fixed assets purchased")
    for offset in range(len(years)):
        sheet.cell(row=target + 1, column=3 + offset, value=-123.0)
    workbook.save(path)

    table = build_financials(path, "FAKE", screener_map, assumptions)
    # The sign in cash flow statements is negative; capex is stored positive.
    assert table.latest().capex == 123.0
    assert "capex" not in table.latest().derived


def test_share_count_comes_from_the_derived_section(build_fake_table):
    # The DERIVED block has no "Report Date" row in the real export, so this
    # also proves the year columns are borrowed from the profit and loss block.
    table, years = build_fake_table()
    for row, expected in zip(table.years, years):
        assert row.shares_outstanding == expected["shares"]


def test_share_count_also_works_when_derived_has_its_own_date_row(build_fake_table):
    table, years = build_fake_table(derived_date_row=True)
    assert table.latest().shares_outstanding == years[-1]["shares"]


def test_absolute_share_count_is_converted_to_crore(build_fake_table):
    # Without the DERIVED row the parser falls back to "No. of Equity Shares",
    # which Screener gives as an absolute count (1,000,000,000 here for 100 cr
    # shares). The face value identity has to spot that and divide by 1e7.
    table, years = build_fake_table(drop_labels=["Adjusted Equity Shares in Cr"])
    assert table.latest().shares_outstanding == pytest.approx(years[-1]["shares"])
    assert any("1e7" in note for note in table.notes)
    assert any("not restated" in note for note in table.notes)


def test_year_end_price_is_read(build_fake_table):
    table, years = build_fake_table()
    for row, expected in zip(table.years, years):
        assert row.year_end_price == expected["year_end_price"]


def test_quarterly_section_is_not_mistaken_for_a_year(build_fake_table):
    # The fake file has a Quarters block with Sales of 999999.
    table, _ = build_fake_table()
    assert all(row.revenue != 999999.0 for row in table.years)


def test_source_and_dates_travel_with_every_row(build_fake_table):
    table, _ = build_fake_table()
    for row in table.years:
        assert "fake_export.xlsx" in row.source
        assert row.label in row.source
        assert str(table.downloaded_on) in row.source
        assert row.unit == "INR_crore"
        assert row.fetched_on == table.fetched_on


def test_derived_properties(fake_table):
    row = fake_table.latest()
    assert row.ebit == pytest.approx(row.ebitda - row.depreciation)
    assert row.net_debt == pytest.approx(row.total_debt - row.cash)
    assert row.free_cash_flow == pytest.approx(
        row.operating_cash_flow - row.capex)


def test_year_lookup(fake_table):
    assert fake_table.year("FY24").label == "FY24"
    assert fake_table.year("FY99") is None
    assert [r.label for r in fake_table.last_n(3)] == ["FY24", "FY25", "FY26"]


# ----------------------------------------------------------- refusing bad files


def test_missing_required_row_stops_everything(build_fake_table):
    with pytest.raises(DataFileError) as error:
        build_fake_table(drop_labels=["Cash from Operating Activity"])
    assert "operating_cash_flow" in str(error.value)


def test_missing_share_count_stops_everything(build_fake_table):
    with pytest.raises(DataFileError) as error:
        build_fake_table(drop_labels=["Adjusted Equity Shares in Cr",
                                      "No. of Equity Shares"])
    assert "per-share" in str(error.value)


def test_missing_expense_rows_stops_everything(build_fake_table):
    with pytest.raises(DataFileError) as error:
        build_fake_table(drop_labels=["Raw Material Cost", "Change in Inventory",
                                      "Power and Fuel", "Other Mfr. Exp",
                                      "Employee Cost", "Selling and admin",
                                      "Other Expenses"])
    assert "EBITDA" in str(error.value)


def test_wrong_sheet_name_stops_everything(tmp_path, screener_map, assumptions):
    from openpyxl import Workbook

    path = tmp_path / "wrong.xlsx"
    workbook = Workbook()
    workbook.active.title = "Sheet1"
    workbook.save(path)

    with pytest.raises(DataFileError) as error:
        build_financials(path, "FAKE", screener_map, assumptions)
    assert "Data Sheet" in str(error.value)


def test_tax_reported_as_a_percentage_is_converted(build_fake_table):
    percent_table, years = build_fake_table(tax_as_percent=True)
    for row, expected in zip(percent_table.years, years):
        # expected["tax"] is the percentage in the file; the table must hold
        # the amount in Rs crore.
        assert row.tax == pytest.approx(row.pbt * expected["tax"] / 100.0, abs=0.01)
        assert row.pbt - row.tax == pytest.approx(row.net_profit, abs=0.5)
    assert any("percentage" in note for note in percent_table.notes)


def test_period_length_is_measured_from_the_previous_year_end(build_fake_table):
    table, _ = build_fake_table()
    # The oldest year has nothing to measure from.
    assert table.years[0].period_months is None
    for row in table.years[1:]:
        assert row.period_months == 12


def test_a_changed_year_end_gives_a_fifteen_month_period(build_fake_table):
    # Nestle India's shape: December year ends, then a 15-month period to
    # March 2024, then ordinary March years.
    period_ends = [dt.date(2021, 12, 31), dt.date(2022, 12, 31),
                   dt.date(2024, 3, 31), dt.date(2025, 3, 31),
                   dt.date(2026, 3, 31)]
    table, _ = build_fake_table(period_ends=period_ends)

    by_label = {row.label: row for row in table.years}
    assert by_label["FY24"].period_months == 15
    assert not by_label["FY24"].is_full_year
    assert by_label["FY25"].period_months == 12
    assert by_label["FY23"].period_months == 12


def test_months_between_period_ends():
    assert months_between(dt.date(2022, 12, 31), dt.date(2024, 3, 31)) == 15
    assert months_between(dt.date(2024, 3, 31), dt.date(2025, 3, 31)) == 12
    # Day-of-month differences are noise: 30 Sep to 31 Mar is still 6 months.
    assert months_between(dt.date(2025, 9, 30), dt.date(2026, 3, 31)) == 6


def test_blank_debt_and_interest_cells_are_read_as_zero(build_fake_table):
    # A debt-free company's Borrowings and Interest cells are empty, not 0 -
    # Infosys has nothing there before lease accounting started in FY20.
    # Those years must survive with zeros, not be dropped.
    table, years = build_fake_table(blank_rows={"Interest": [0, 1, 2],
                                                "Borrowings": [0, 1, 2]})
    assert table.labels() == ["FY21", "FY22", "FY23", "FY24", "FY25", "FY26"]
    for row in table.years[:3]:
        assert row.interest == 0.0
        assert row.total_debt == 0.0
    assert table.years[3].interest == years[3]["interest"]
    assert any("Blank cells read as zero" in note for note in table.notes)
    assert any("FY21, FY22, FY23" in note for note in table.notes)


def test_a_row_missing_altogether_still_fails_even_if_blanks_are_allowed(
        build_fake_table):
    # Blank cells in a row that exists mean nil. A row that is not in the file
    # at all means the export changed shape, which must fail loudly.
    with pytest.raises(DataFileError) as error:
        build_fake_table(drop_labels=["Interest"])
    assert "interest" in str(error.value)


def test_a_year_with_gaps_is_dropped_not_filled(build_fake_table):
    def blank_out_last_year_cash_flow(years):
        years[-1]["operating_cash_flow"] = None

    table, _ = build_fake_table(edit=blank_out_last_year_cash_flow)
    assert "FY26" not in table.labels()
    assert any("FY26" in note for note in table.notes)
