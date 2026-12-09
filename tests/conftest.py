"""
Shared test fixtures.

The tests do not use real company data. They build a fake Screener.in export
whose numbers are made up but internally consistent (PBT - Tax = Net Profit,
EBITDA = Sales - expenses, Equity Share Capital / Shares = Face Value), so the
parser and the validation checks can be tested without downloading anything.

Nothing in here is ever imported by the app.
"""

import datetime as dt

import pytest
from openpyxl import Workbook

from src import config
from src.clean import build_financials

LABEL_COLUMN = 2        # Screener puts the row labels in column B
FIRST_VALUE_COLUMN = 3  # and the numbers from column C onwards


# One year of made-up but internally consistent figures, in Rs crore.
# `index` is how many years after the first one this is, so everything grows.
def fake_numbers(index):
    sales = round(1000.0 * (1.12 ** index), 2)

    raw_material = round(0.45 * sales, 2)
    power_and_fuel = round(0.03 * sales, 2)
    other_mfr = round(0.02 * sales, 2)
    employee = round(0.20 * sales, 2)
    selling_admin = round(0.05 * sales, 2)
    other_expenses = round(0.03 * sales, 2)
    # Screener's "Change in Inventory" row holds the increase in inventory over
    # the year, which reduces the cost of what was sold, so it is subtracted.
    change_in_inventory = round(0.01 * sales, 2)

    expenses = (raw_material + power_and_fuel + other_mfr + employee
                + selling_admin + other_expenses - change_in_inventory)
    ebitda = round(sales - expenses, 2)

    other_income = round(0.01 * sales, 2)
    depreciation = round(0.04 * sales, 2)
    interest = round(0.01 * sales, 2)
    pbt = round(ebitda + other_income - depreciation - interest, 2)
    tax = round(0.25 * pbt, 2)
    net_profit = round(pbt - tax, 2)

    return {
        "sales": sales,
        "raw_material": raw_material,
        "change_in_inventory": change_in_inventory,
        "power_and_fuel": power_and_fuel,
        "other_mfr": other_mfr,
        "employee": employee,
        "selling_admin": selling_admin,
        "other_expenses": other_expenses,
        "ebitda": ebitda,
        "other_income": other_income,
        "depreciation": depreciation,
        "interest": interest,
        "pbt": pbt,
        "tax": tax,
        "net_profit": net_profit,
        "dividend": round(0.2 * net_profit, 2),

        # Balance sheet. Equity capital 100 cr / 100 cr shares = Rs 1 face value.
        "equity_capital": 100.0,
        "reserves": round(800.0 * (1.12 ** index), 2),
        "borrowings": round(0.20 * sales, 2),
        "other_liabilities": round(0.25 * sales, 2),
        "net_block": round(0.30 * sales, 2),
        "cwip": round(0.02 * sales, 2),
        "investments": round(0.10 * sales, 2),
        "other_assets": round(0.30 * sales, 2),
        "receivables": round(0.15 * sales, 2),
        "inventory": round(0.10 * sales, 2),
        "cash": round(0.15 * sales, 2),
        "shares": 100.0,
        "bonus_shares": 0.0,
        "face_value": 1.0,

        # Cash flow
        "operating_cash_flow": round(0.90 * (net_profit + depreciation), 2),
        "investing_cash_flow": round(-0.50 * (net_profit + depreciation), 2),
        "financing_cash_flow": round(-0.30 * net_profit, 2),
        "net_cash_flow": round(0.10 * net_profit, 2),

        # Screener's PRICE: row - the share price at each year end.
        "year_end_price": round(300.0 * (1.10 ** index), 2),
    }


# The balance sheet's "No. of Equity Shares" is an absolute count in the real
# export (2,285,655,210 for Infosys), while "Adjusted Equity Shares in Cr" is
# in crore. The fake file copies that, so the share-unit repair is exercised.
SHARES_PER_CRORE = 1e7


# The default set of year ends: six 31-March year ends up to FY26.
def default_period_ends():
    return [dt.date(year, 3, 31) for year in range(2021, 2027)]


# Writes a fake Screener "Data Sheet" to `path`, laid out like the real export:
# the COMPANY NAME label/value pair and a short summary block, then the
# PROFIT & LOSS, Quarters, BALANCE SHEET, CASH FLOW and DERIVED sections.
#
# The quirks of the real file are copied on purpose, because they are what the
# parser has to cope with:
#   * the DERIVED block has no "Report Date" row of its own;
#   * "No. of Equity Shares" is an absolute count, "Adjusted Equity Shares in
#     Cr" is in crore;
#   * "Total" appears twice in the balance sheet;
#   * the Quarters block has its own, quarterly, dates.
#
# `period_ends` chooses the years. `edit` receives the list of per-year dicts
# and may change them, `drop_labels` leaves rows out, and `blank_rows` empties
# particular years of a row - which is how the tests break the data on purpose.
def write_fake_screener_file(path, period_ends=None, edit=None,
                             company_name="FAKECO LIMITED", tax_as_percent=False,
                             drop_labels=(), blank_rows=None,
                             derived_date_row=False, name_row=True):
    period_ends = period_ends or default_period_ends()
    years = [fake_numbers(i) for i in range(len(period_ends))]

    if tax_as_percent:
        for year in years:
            year["tax"] = round(100.0 * year["tax"] / year["pbt"], 2)
    if edit:
        edit(years)

    blank_rows = blank_rows or {}
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data Sheet"
    next_row = [1]
    dropped = {label.strip().lower() for label in drop_labels}

    def write_row(label, values=None):
        if label.strip().lower() in dropped:
            return
        row = next_row[0]
        sheet.cell(row=row, column=LABEL_COLUMN, value=label)
        if values is not None:
            blanks = blank_rows.get(label, [])
            for offset, value in enumerate(values):
                if offset in blanks:
                    continue
                sheet.cell(row=row, column=FIRST_VALUE_COLUMN + offset, value=value)
        next_row[0] += 1

    def blank_row():
        next_row[0] += 1

    def value_row(label, key, scale=1.0):
        # A None value writes an empty cell, which is how the tests blank out
        # a single year.
        write_row(label, [None if year[key] is None else year[key] * scale
                          for year in years])

    # The real export opens with a label/value summary block above the first
    # section heading.
    if name_row:
        write_row("COMPANY NAME", [company_name])
    else:
        write_row(company_name)
    write_row("CURRENT VERSION", [2.1])
    write_row("Face Value", [years[-1]["face_value"]])
    write_row("Current Price", [years[-1]["year_end_price"]])
    blank_row()

    write_row("PROFIT & LOSS")
    write_row("Report Date", list(period_ends))
    value_row("Sales", "sales")
    value_row("Raw Material Cost", "raw_material")
    value_row("Change in Inventory", "change_in_inventory")
    value_row("Power and Fuel", "power_and_fuel")
    value_row("Other Mfr. Exp", "other_mfr")
    value_row("Employee Cost", "employee")
    value_row("Selling and admin", "selling_admin")
    value_row("Other Expenses", "other_expenses")
    value_row("Other Income", "other_income")
    value_row("Depreciation", "depreciation")
    value_row("Interest", "interest")
    value_row("Profit before tax", "pbt")
    value_row("Tax", "tax")
    value_row("Net profit", "net_profit")
    value_row("Dividend Amount", "dividend")
    blank_row()

    # The quarterly block exists in the real export and must not be mistaken
    # for the yearly one.
    write_row("Quarters")
    write_row("Report Date", [dt.date(2026, 3, 31), dt.date(2026, 6, 30)])
    write_row("Sales", [999999.0, 999999.0])
    blank_row()

    write_row("BALANCE SHEET")
    write_row("Report Date", list(period_ends))
    value_row("Equity Share Capital", "equity_capital")
    value_row("Reserves", "reserves")
    value_row("Borrowings", "borrowings")
    value_row("Other Liabilities", "other_liabilities")
    value_row("Total", "other_liabilities")          # repeated label, as in the real file
    value_row("Net Block", "net_block")
    value_row("Capital Work in Progress", "cwip")
    value_row("Investments", "investments")
    value_row("Other Assets", "other_assets")
    value_row("Total", "other_assets")               # repeated label again
    value_row("Receivables", "receivables")
    value_row("Inventory", "inventory")
    value_row("Cash & Bank", "cash")
    # Absolute share count, exactly as the real export gives it.
    value_row("No. of Equity Shares", "shares", scale=SHARES_PER_CRORE)
    value_row("New Bonus Shares", "bonus_shares")
    value_row("Face value", "face_value")
    blank_row()

    write_row("CASH FLOW:")
    write_row("Report Date", list(period_ends))
    value_row("Cash from Operating Activity", "operating_cash_flow")
    value_row("Cash from Investing Activity", "investing_cash_flow")
    value_row("Cash from Financing Activity", "financing_cash_flow")
    value_row("Net Cash Flow", "net_cash_flow")
    # The year-end share price sits in the cash flow block in the real export.
    value_row("PRICE:", "year_end_price")
    blank_row()

    # In the real export this section has NO "Report Date" row - it borrows the
    # year columns from the profit and loss block.
    write_row("DERIVED:")
    if derived_date_row:
        write_row("Report Date", list(period_ends))
    value_row("Adjusted Equity Shares in Cr", "shares")

    workbook.save(path)
    return path, years


# Factory the tests call to get a fake export file on disk.
@pytest.fixture
def make_screener_file(tmp_path):
    def build(**kwargs):
        path = tmp_path / kwargs.pop("filename", "fake_export.xlsx")
        return write_fake_screener_file(path, **kwargs)
    return build


# The project's real config, so the tests check the shipped thresholds.
@pytest.fixture
def assumptions():
    return config.load_assumptions()


@pytest.fixture
def screener_map():
    return config.load_screener_map()


# Builds the table from a fake file. Tests pass the same kwargs as
# write_fake_screener_file.
@pytest.fixture
def build_fake_table(make_screener_file, screener_map, assumptions):
    def build(**kwargs):
        path, years = make_screener_file(**kwargs)
        table = build_financials(path, "FAKE", screener_map, assumptions)
        return table, years
    return build


@pytest.fixture
def fake_table(build_fake_table):
    table, _ = build_fake_table()
    return table


# Lays out a temporary data folder the way the real one looks:
#   <tmp>/data/<TICKER>/raw/export.xlsx
# and returns (data_dir, per-year numbers) so the cache can be tested without
# touching the project's own data folder.
@pytest.fixture
def company_data_dir(tmp_path):
    def build(ticker="FAKE", **kwargs):
        data_dir = tmp_path / "data"
        raw = data_dir / ticker.upper() / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        _, years = write_fake_screener_file(raw / "export.xlsx", **kwargs)
        return data_dir, years
    return build
