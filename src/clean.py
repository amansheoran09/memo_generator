"""
Step 2: parsing, cleaning and validation.

Takes one Screener.in "Export to Excel" file and turns it into our standard
table (one row per financial year), then runs the validation checks.

Rules this file follows:
  * no number is ever invented - if a row is missing we raise DataFileError;
  * anything computed instead of read is recorded in the row's `derived` dict
    together with the formula used;
  * every threshold comes from config/assumptions.yaml and every row label from
    config/screener_map.yaml.
"""

import datetime as dt
import math
from pathlib import Path

from openpyxl import load_workbook

from src.schema import (
    CheckResult,
    CompanyFinancials,
    DataFileError,
    DataValidationError,
    FinancialYear,
    ValidationReport,
)

# ---------------------------------------------------------------------------
# Reading the spreadsheet
# ---------------------------------------------------------------------------


# Turns a Screener "Report Date" cell into a date. Handles real date cells and
# the usual text forms. Returns None if the cell is not a date at all.
def parse_period_end(value):
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        text = value.strip()
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y",
                    "%b %Y", "%b-%y", "%b-%Y", "%B %Y", "%m/%d/%Y"):
            try:
                return dt.datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    return None


# Indian financial years are named after the March they end in, so 31-Mar-2026
# is FY26. A period ending after the year-end month belongs to the next FY.
def fiscal_year_from_date(period_end, end_month):
    if period_end.month <= end_month:
        return period_end.year
    return period_end.year + 1


# The label used everywhere in the memo: 2026 -> "FY26".
def fy_label(fiscal_year):
    return f"FY{fiscal_year % 100:02d}"


# Compound annual growth rate over n years, as a percent:
#     CAGR = (Value_latest / Value_n_years_ago) ^ (1 / n) - 1
# Returns None unless both ends are positive. A root of a negative number is
# not a real growth rate, and growth "from" a loss has no meaning - the plan
# calls for "n/m" here rather than a number that looks usable.
#
# Lives here rather than in metrics.py because the validation checks need it
# too, and metrics.py already imports from this module.
def cagr(start, end, years):
    if start is None or end is None or years <= 0:
        return None
    if start <= 0 or end <= 0:
        return None
    return ((end / start) ** (1.0 / years) - 1.0) * 100.0


# Revenue CAGR over the last n financial years of a table, using the years that
# actually elapsed between the two period ends. Returns None when the table is
# too short or either end is not positive.
def revenue_cagr_over(table, years):
    rows = table.years
    if len(rows) < years + 1:
        return None
    start_row, end_row = rows[-(years + 1)], rows[-1]
    elapsed = (end_row.period_end - start_row.period_end).days / 365.25
    return cagr(start_row.revenue * start_row.annual_factor,
                end_row.revenue * end_row.annual_factor, elapsed)


# Whole months from one period end to the next, which is how long the later
# period ran for: 31-Dec-2022 to 31-Mar-2024 is 15 months.
# Day-of-month differences (28, 30, 31) are rounding noise and ignored.
def months_between(earlier, later):
    return (later.year - earlier.year) * 12 + (later.month - earlier.month)


# Splits one spreadsheet row into its text label and its numbers.
# The label is the first non-empty text cell; the values are the cells to the
# right of it, kept against their column number. Returns (None, {}) for a row
# with no text label.
def split_label_and_values(row):
    label = None
    values = {}
    for cell in row:
        if cell.value is None:
            continue
        if label is None:
            if isinstance(cell.value, str) and cell.value.strip():
                label = cell.value.strip()
            continue
        values[cell.column] = cell.value
    return label, values


# Picks the Data Sheet out of the workbook, trying the names in config.
def pick_sheet(workbook, sheet_names):
    for name in sheet_names:
        if name in workbook.sheetnames:
            return workbook[name]
    raise DataFileError(
        f"None of the expected sheets {sheet_names} is in this file. "
        f"Sheets found: {workbook.sheetnames}. "
        "Use Screener.in's 'Export to Excel' button and do not edit the file."
    )


# Returns the section key if this label is a section heading, else None.
def match_section_heading(label, section_headings):
    text = label.strip().lower()
    for key, headings in section_headings.items():
        for heading in headings:
            if text == heading.strip().lower():
                return key
    return None


# True if this label is the one that carries the company name, e.g.
#   COMPANY NAME | INFOSYS LTD
def is_company_name_label(label, screener_map):
    wanted = [s.strip().lower()
              for s in screener_map.get("company_name_labels", [])]
    return label.strip().lower() in wanted


# Reads the Data Sheet into a simple structure:
#   sections[section_key] = {"dates": {column: date},
#                            "rows":  {lowercased label: {column: number}}}
# plus the company name, which Screener writes above the first section.
# Only the first row with a given label in a section is kept, because the
# export repeats labels like "Total".
def read_data_sheet(path, screener_map):
    try:
        workbook = load_workbook(path, data_only=True, read_only=True)
    except Exception as error:
        raise DataFileError(f"Could not open {path}: {error}") from error

    sheet = pick_sheet(workbook, screener_map["sheet_names"])
    section_headings = screener_map["section_headings"]
    date_labels = [s.strip().lower() for s in screener_map["date_row_labels"]]

    sections = {}
    current = None
    company_name = None

    for row in sheet.iter_rows():
        label, values = split_label_and_values(row)
        if label is None:
            continue

        heading = match_section_heading(label, section_headings)
        if heading is not None:
            current = heading
            sections.setdefault(heading, {"dates": {}, "rows": {}})
            continue

        # Above the first section heading sits the company name and a few
        # summary rows. The name is a label/value pair; if this export does not
        # use one, fall back to the first line of text.
        if current is None:
            if is_company_name_label(label, screener_map):
                for value in values.values():
                    if isinstance(value, str) and value.strip():
                        company_name = value.strip()
                        break
            elif company_name is None:
                company_name = label
            continue

        if label.strip().lower() in date_labels:
            if not sections[current]["dates"]:
                dates = {}
                for column, value in values.items():
                    parsed = parse_period_end(value)
                    if parsed is not None:
                        dates[column] = parsed
                sections[current]["dates"] = dates
            continue

        key = label.strip().lower()
        if key not in sections[current]["rows"]:
            numbers = {column: value for column, value in values.items()
                       if isinstance(value, (int, float)) and not isinstance(value, bool)}
            sections[current]["rows"][key] = numbers

    workbook.close()

    # The DERIVED block has no "Report Date" row of its own. The Data Sheet is
    # one grid, so a section without dates borrows them from the section named
    # in config. Without this, every row in DERIVED is unreadable.
    fallback = screener_map.get("fallback_date_section")
    if fallback and sections.get(fallback, {}).get("dates"):
        for data in sections.values():
            if not data["dates"]:
                data["dates"] = dict(sections[fallback]["dates"])

    return company_name, sections


# Finds one row and returns it as {fiscal_year: value}, using the date row of
# its own section to work out which column is which year. Tries each spelling
# in `labels` in order. Returns None if no spelling is in the file.
def row_series(sections, section, labels, end_month):
    section_data = sections.get(section)
    if not section_data or not section_data["dates"]:
        return None
    for label in labels:
        row = section_data["rows"].get(label.strip().lower())
        if row is None:
            continue
        series = {}
        for column, period_end in section_data["dates"].items():
            if column in row:
                series[fiscal_year_from_date(period_end, end_month)] = float(row[column])
        return series
    return None


# Period end date per financial year, taken from the profit and loss section.
def period_ends(sections, end_month):
    section_data = sections.get("profit_loss")
    if not section_data or not section_data["dates"]:
        raise DataFileError(
            "No 'Report Date' row found in the PROFIT & LOSS section, so the "
            "years cannot be identified."
        )
    out = {}
    for period_end in section_data["dates"].values():
        out[fiscal_year_from_date(period_end, end_month)] = period_end
    return out


# Total operating expenses per year, so that EBITDA = Sales - this:
#     total = sum of the `labels` rows - sum of the `subtract_labels` rows
# "Change in Inventory" is subtracted because the row holds the increase in
# inventory, and goods made but not sold are not a cost of this year's sales.
#
# A blank cell in a row that exists counts as nil: TCS reports Change in
# Inventory in FY17 only, and a services company has no raw material cost at
# all. A year with no expense rows whatsoever gets no total, so EBITDA stays
# unknown rather than being set equal to Sales.
#
# Returns (totals, labels used, years where some row was blank).
def expense_series(sections, screener_map, end_month):
    spec = screener_map["expense_fields"]
    added = {}
    subtracted = {}
    for label in spec.get("labels", []):
        series = row_series(sections, spec["section"], [label], end_month)
        if series:
            added[label] = series
    for label in spec.get("subtract_labels", []):
        series = row_series(sections, spec["section"], [label], end_month)
        if series:
            subtracted[label] = series

    if not added and not subtracted:
        return {}, [], []

    every = {**added, **subtracted}
    all_years = set()
    for series in every.values():
        all_years.update(series.keys())

    totals = {}
    partial = []
    for year in all_years:
        present = [s for s in every.values() if year in s]
        if not present:
            continue
        totals[year] = (sum(s[year] for s in added.values() if year in s)
                        - sum(s[year] for s in subtracted.values() if year in s))
        if len(present) < len(every):
            partial.append(year)

    labels_used = sorted(added) + [f"-{label}" for label in sorted(subtracted)]
    return totals, labels_used, sorted(partial)


# ---------------------------------------------------------------------------
# Cleaning
# ---------------------------------------------------------------------------


# Fills blank cells with zero for the fields listed under `blank_is_zero` in
# screener_map.yaml. A debt-free company's Borrowings and Interest cells are
# empty rather than 0, and dropping those years would throw away good history.
# Only rows that exist in the file are filled: a row that is missing altogether
# still fails loudly, because that means the export changed shape.
# Returns the list of fields that actually had a blank filled, for the notes.
def fill_blanks_with_zero(series, years, screener_map):
    filled = []
    for field in screener_map.get("blank_is_zero", []):
        values = series.get(field)
        if values is None:          # row absent from the file - leave it alone
            continue
        gaps = [year for year in years if year not in values]
        if not gaps:
            continue
        for year in gaps:
            values[year] = 0.0
        filled.append(f"{field} ({', '.join(fy_label(y) for y in sorted(gaps))})")
    return filled


# Works out whether a share count is in crore or in absolute numbers, and
# converts if needed.
#
# Screener reports "Adjusted Equity Shares in Cr" in crore but
# "No. of Equity Shares" as an absolute count (2,285,655,150 for Infosys). The
# test is the identity that must hold in the accounts:
#     Equity Share Capital (Rs crore) / Shares (crore) = Face Value (Rs/share)
# If the implied face value is out by a power of ten, the share count is in the
# wrong unit and is divided by that power of ten.
#
# Only the latest year is used to decide, because an adjusted share count is
# restated for later bonuses and splits while Equity Share Capital is not, so
# the identity legitimately breaks in earlier years.
# Returns (shares, note) where note is None if nothing was changed.
def fix_share_units_if_needed(shares, equity_capital, face_value):
    usable = [y for y in sorted(shares, reverse=True)
              if shares.get(y) and equity_capital.get(y) and face_value.get(y)]
    if not usable:
        return shares, None

    year = usable[0]
    implied = equity_capital[year] / shares[year]
    ratio = face_value[year] / implied
    if ratio <= 0:
        return shares, None

    power = round(math.log10(ratio))
    if power == 0:
        return shares, None

    # Only convert if the gap really is a clean power of ten; anything else is
    # a problem the units check should report rather than something to patch.
    if abs(ratio - 10 ** power) > 0.05 * (10 ** power):
        return shares, None

    converted = {y: v / (10 ** power) for y, v in shares.items()}
    note = (f"Share count was in units of 1e{power} shares, not crore; divided "
            f"by 1e{power} so that Equity Share Capital / Shares equals the "
            f"face value of Rs {face_value[year]:g} in {fy_label(year)}.")
    return converted, note


# Screener normally reports Tax as an amount in Rs crore, but a few exports give
# it as a percentage of PBT. Decides which it is by seeing which reading
# satisfies PBT - Tax = Net Profit in more years, and converts if needed using
# Tax amount = PBT x Tax% / 100.
# Returns (tax_series, note) where note is None if nothing was changed.
def fix_tax_units_if_needed(tax, pbt, net_profit, abs_tol, rel_tol):
    years = [y for y in tax if y in pbt and y in net_profit]
    if not years:
        return tax, None

    def close(a, b):
        return abs(a - b) <= max(abs_tol, rel_tol * abs(b))

    as_amount = sum(1 for y in years if close(pbt[y] - tax[y], net_profit[y]))
    as_percent = sum(1 for y in years
                     if 0 <= tax[y] <= 100
                     and close(pbt[y] - pbt[y] * tax[y] / 100.0, net_profit[y]))

    if as_percent > as_amount:
        converted = {y: pbt[y] * tax[y] / 100.0 for y in tax if y in pbt}
        note = ("Tax was reported as a percentage in this export; converted to "
                "Rs crore with Tax = PBT x Tax% / 100.")
        return converted, note
    return tax, None


# Capex for one year, in Rs crore.
# Screener's export has no capex row, so unless the file has one we derive it:
#   Capex = (Net Block + CWIP) this year - (Net Block + CWIP) last year
#           + Depreciation this year
# The oldest year has no previous year, so its capex stays None rather than
# being guessed.
def derive_capex(year, series):
    reported = series.get("capex_reported") or {}
    if year in reported:
        return abs(reported[year]), None

    net_block = series.get("net_block") or {}
    cwip = series.get("capital_work_in_progress") or {}
    depreciation = series.get("depreciation") or {}

    previous = year - 1
    if year not in net_block or previous not in net_block or year not in depreciation:
        return None, None

    gross_now = net_block[year] + cwip.get(year, 0.0)
    gross_before = net_block[previous] + cwip.get(previous, 0.0)
    capex = gross_now - gross_before + depreciation[year]
    formula = ("(Net Block + CWIP) this year - (Net Block + CWIP) last year "
               "+ Depreciation")
    return capex, formula


# Pulls one hand-entered figure for one year out of config/manual_figures.yaml.
# Returns (value, source), both None when nothing was supplied - which is not
# the same as a figure of zero, and the checks treat it differently.
def manual_figure(manual, field, label):
    entry = ((manual or {}).get(field) or {}).get(label)
    if not isinstance(entry, dict) or entry.get("value") is None:
        return None, None
    source = entry.get("source") or "manual entry, source not recorded"
    # An entry not yet confirmed from a filing says so everywhere its source is
    # printed, so it cannot pass quietly into a finished memo.
    if entry.get("provisional"):
        source = f"PROVISIONAL - {source}"
    return float(entry["value"]), source


# Reads only the revenue row and its year-end dates from a Screener export.
# Returns {FY label: {"revenue", "period_end", "months"}}, months being None
# for the oldest year (nothing to measure it from).
#
# For uses that need one figure, such as the sum-of-the-parts revenue
# reconciliation. A lender's export (L&T Finance is an NBFC) can lack rows the
# full schema requires - receivables, operating expense lines - so
# build_financials may rightly refuse it, while its revenue is perfectly
# readable. The revenue row is still found by the same labels from
# screener_map.yaml ("Sales", "Revenue", ...), so nothing is guessed.
def read_revenue(path, screener_map):
    _, sections = read_data_sheet(Path(path), screener_map)
    end_month = screener_map["fiscal_year_end_month"]
    spec = screener_map["direct_fields"]["revenue"]
    series = row_series(sections, spec["section"], spec["labels"], end_month)
    if not series:
        raise DataFileError(
            f"{Path(path).name} has no revenue row (tried {spec['labels']}).")
    ends = period_ends(sections, end_month)
    ordered = sorted(ends)
    out = {}
    for index, year in enumerate(ordered):
        if year not in series:
            continue
        months = (months_between(ends[ordered[index - 1]], ends[year])
                  if index > 0 else None)
        out[fy_label(year)] = {"revenue": series[year],
                               "period_end": ends[year], "months": months}
    return out


# Builds the standard table for one company from its Screener export.
# Raises DataFileError if a required row is missing - it never fills a gap.
# `manual` holds the hand-entered figures for this company (minority interest,
# exceptional items) from config/manual_figures.yaml.
def build_financials(path, ticker, screener_map, assumptions,
                     company_name=None, downloaded_on=None, fetched_on=None,
                     manual=None):
    path = Path(path)
    fetched_on = fetched_on or dt.date.today()
    downloaded_on = downloaded_on or dt.date.fromtimestamp(path.stat().st_mtime)

    name_in_file, sections = read_data_sheet(path, screener_map)
    end_month = screener_map["fiscal_year_end_month"]
    notes = []

    # Read every row named in the config. Missing rows come back as None.
    series = {}
    for field, spec in screener_map["direct_fields"].items():
        series[field] = row_series(sections, spec["section"], spec["labels"], end_month)

    ends = period_ends(sections, end_month)

    # Blank cells that mean nil, before anything decides a year is unusable.
    filled = fill_blanks_with_zero(series, sorted(ends), screener_map)
    if filled:
        notes.append("Blank cells read as zero: " + "; ".join(filled))

    missing = [f for f in screener_map["required_fields"] if not series.get(f)]
    if missing:
        wanted = {f: screener_map["direct_fields"][f]["labels"] for f in missing}
        raise DataFileError(
            f"{path.name} is missing these required rows: {wanted}. "
            "Re-download the Screener 'Export to Excel' file without editing it."
        )

    # Shares outstanding: the DERIVED sheet's split-adjusted count if present,
    # otherwise the balance sheet count. The adjusted row is in crore; the
    # balance sheet row is an absolute count, so the unit is checked against
    # the face value and converted if needed.
    adjusted_shares = series.get("adjusted_shares") or {}
    raw_shares = series.get("share_count_raw") or {}
    if not adjusted_shares and not raw_shares:
        raise DataFileError(
            f"{path.name} has neither 'Adjusted Equity Shares in Cr' nor "
            "'No. of Equity Shares', so per-share numbers cannot be computed."
        )
    if not adjusted_shares:
        notes.append("'Adjusted Equity Shares in Cr' is not in this export, so "
                     "the balance sheet share count is used; it is not restated "
                     "for bonuses or splits, so per-share history may jump.")

    share_source = adjusted_shares or raw_shares
    share_source, share_note = fix_share_units_if_needed(
        share_source,
        series.get("equity_share_capital") or {},
        series.get("face_value") or {},
    )
    if share_note:
        notes.append(share_note)

    # Operating expenses, for EBITDA.
    expenses, expense_labels_used, partial_expense_years = expense_series(
        sections, screener_map, end_month)
    operating_profit = series.get("operating_profit") or {}
    if not expenses and not operating_profit:
        raise DataFileError(
            f"{path.name} has no operating expense rows and no 'Operating "
            "Profit' row, so EBITDA cannot be computed."
        )
    if expense_labels_used:
        added = [s for s in expense_labels_used if not s.startswith("-")]
        taken_off = [s[1:] for s in expense_labels_used if s.startswith("-")]
        formula = "EBITDA = Sales - (" + " + ".join(added) + ")"
        if taken_off:
            formula += " + " + " + ".join(taken_off)
        notes.append(formula)
    if partial_expense_years:
        notes.append(
            "Blank expense cells read as nil in: "
            + ", ".join(fy_label(y) for y in partial_expense_years)
            + " (not every company reports every expense line)")

    # Tax units.
    tolerances = assumptions["validation"]["pbt_tax_check"]
    series["tax"], tax_note = fix_tax_units_if_needed(
        series["tax"], series["pbt"], series["net_profit"],
        tolerances["abs_tolerance_cr"], tolerances["rel_tolerance"],
    )
    if tax_note:
        notes.append(tax_note)

    source_label = f"Screener.in export '{path.name}' (Data Sheet)"

    rows = []
    skipped = []
    ordered_years = sorted(ends)
    for index, year in enumerate(ordered_years):
        # How long this period ran for, measured from the previous period end.
        # Unknown for the oldest year in the file.
        if index > 0:
            period_months = months_between(ends[ordered_years[index - 1]],
                                           ends[year])
        else:
            period_months = None

        equity_capital = (series.get("equity_share_capital") or {}).get(year)
        reserves = (series.get("reserves") or {}).get(year)
        shares = share_source.get(year)

        # Everything we cannot do without, for this year.
        needed = {
            "revenue": series["revenue"].get(year),
            "depreciation": series["depreciation"].get(year),
            "interest": series["interest"].get(year),
            "pbt": series["pbt"].get(year),
            "tax": series["tax"].get(year),
            "net_profit": series["net_profit"].get(year),
            "total_debt": series["total_debt"].get(year),
            "cash": series["cash"].get(year),
            "operating_cash_flow": series["operating_cash_flow"].get(year),
            "debtors": series["debtors"].get(year),
        }
        gaps = [k for k, v in needed.items() if v is None]
        if equity_capital is None or reserves is None:
            gaps.append("total_equity")
        if shares is None:
            gaps.append("shares_outstanding")

        if year in operating_profit:
            ebitda = operating_profit[year]
            ebitda_formula = None
        elif year in expenses:
            ebitda = needed["revenue"] - expenses[year] if needed["revenue"] is not None else None
            ebitda_formula = "Sales - operating expenses"
        else:
            ebitda = None
            ebitda_formula = None
        if ebitda is None:
            gaps.append("ebitda")

        if gaps:
            skipped.append(f"{fy_label(year)} (missing {', '.join(sorted(set(gaps)))})")
            continue

        derived = {}
        if ebitda_formula:
            derived["ebitda"] = ebitda_formula
        derived["total_equity"] = "Equity Share Capital + Reserves"
        derived["minority_and_associates"] = "PBT - Tax - Net Profit"

        # Hand-entered figures from the annual report, each with its source.
        label = fy_label(year)
        field_sources = {}
        minority_interest, minority_source = manual_figure(
            manual, "minority_interest", label)
        if minority_source:
            field_sources["minority_interest"] = minority_source
        exceptional_items, exceptional_source = manual_figure(
            manual, "exceptional_items", label)
        if exceptional_source:
            field_sources["exceptional_items"] = exceptional_source
        treasury, treasury_source = manual_figure(
            manual, "treasury_investments", label)
        if treasury_source:
            field_sources["treasury_investments"] = treasury_source

        capex, capex_formula = derive_capex(year, series)
        if capex_formula:
            derived["capex"] = capex_formula

        rows.append(FinancialYear(
            label=fy_label(year),
            fiscal_year=year,
            period_end=ends[year],
            period_months=period_months,
            revenue=needed["revenue"],
            ebitda=ebitda,
            depreciation=needed["depreciation"],
            interest=needed["interest"],
            pbt=needed["pbt"],
            tax=needed["tax"],
            net_profit=needed["net_profit"],
            total_equity=equity_capital + reserves,
            total_debt=needed["total_debt"],
            cash=needed["cash"],
            operating_cash_flow=needed["operating_cash_flow"],
            capex=capex,
            shares_outstanding=shares,
            debtors=needed["debtors"],
            other_income=(series.get("other_income") or {}).get(year),
            equity_share_capital=equity_capital,
            reserves=reserves,
            net_block=(series.get("net_block") or {}).get(year),
            capital_work_in_progress=(series.get("capital_work_in_progress") or {}).get(year),
            inventory=(series.get("inventory") or {}).get(year),
            face_value=(series.get("face_value") or {}).get(year),
            dividend_amount=(series.get("dividend_amount") or {}).get(year),
            year_end_price=(series.get("year_end_price") or {}).get(year),
            minority_and_associates=(needed["pbt"] - needed["tax"]
                                     - needed["net_profit"]),
            investments=(series.get("investments") or {}).get(year),
            minority_interest=minority_interest,
            exceptional_items=exceptional_items,
            treasury_investments=treasury,
            field_sources=field_sources,
            unit=assumptions["data"]["units"],
            source=f"{source_label}, {fy_label(year)}, downloaded {downloaded_on}",
            fetched_on=fetched_on,
            derived=derived,
        ))

    if skipped:
        notes.append("Years dropped because the file had gaps: " + "; ".join(skipped))

    if not rows:
        raise DataFileError(
            f"{path.name} produced no usable financial years. Dropped: "
            f"{'; '.join(skipped) if skipped else 'none'}"
        )

    max_years = assumptions["data"]["max_years"]
    rows = rows[-max_years:]

    # Say so when the bottom line is not simply PBT minus tax, because every
    # per-share figure and ROE downstream uses net profit attributable to
    # shareholders while the balance sheet may not be split the same way.
    latest = rows[-1]
    residual = latest.minority_and_associates or 0.0
    if abs(residual) > max(tolerances["abs_tolerance_cr"],
                           tolerances["rel_tolerance"] * abs(latest.net_profit)):
        share = residual / max(abs(latest.pbt - latest.tax), 1.0)
        notes.append(
            f"Net profit is after Rs {residual:,.0f} cr ({share:.1%} of "
            f"after-tax profit) of minority interest or associate profit in "
            f"{latest.label}; see the minority_and_associates column.")

    return CompanyFinancials(
        ticker=ticker.upper(),
        company_name=company_name or name_in_file or ticker.upper(),
        years=rows,
        source_file=str(path),
        downloaded_on=downloaded_on,
        fetched_on=fetched_on,
        unit=assumptions["data"]["units"],
        fiscal_year_end_month=end_month,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Validation (Step 2.3). Each check is its own function so it can be tested
# on its own, and each returns the numbers that made it pass or fail.
# ---------------------------------------------------------------------------


# PBT - Tax = Net Profit, within the tolerance in assumptions.yaml.
#
# In consolidated accounts the identity does not hold exactly: Screener's
# "Net profit" is after minority interest and after the share of profit of
# associates, while PBT and Tax are before. So a group with partly-owned
# subsidiaries has a real residual - L&T's is 15-17% of after-tax profit in
# every year, because LTIMindtree, LTTS and L&T Finance are not wholly owned.
#
# A residual is therefore accepted as minority interest when it behaves like
# ownership rather than like a mistake: the same sign in at least
# `min_consistent_years` of the window, and never more than
# `max_minority_share` of after-tax profit. A one-off, a sign flip or anything
# larger is a parse error and still fails.
def check_pbt_minus_tax(table, assumptions):
    settings = assumptions["validation"]["pbt_tax_check"]
    abs_tol = settings["abs_tolerance_cr"]
    rel_tol = settings["rel_tolerance"]
    max_share = settings["max_minority_share"]
    min_years = settings["min_consistent_years"]
    window = assumptions["data"]["window_years"]
    rows = table.last_n(window)

    details = {}
    breaches = []          # years outside the per-year tolerance
    material = []          # years with a residual worth explaining at all
    for row in rows:
        after_tax = row.pbt - row.tax
        residual = after_tax - row.net_profit
        allowed = max(abs_tol, rel_tol * abs(row.net_profit))
        share = residual / max(abs(after_tax), 1.0)
        details[row.label] = {"pbt": row.pbt, "tax": row.tax,
                              "pbt_minus_tax": round(after_tax, 2),
                              "net_profit": row.net_profit,
                              "residual": round(residual, 2),
                              "residual_share": round(share, 4),
                              "allowed": round(allowed, 2)}
        if abs(residual) > allowed:
            breaches.append(row.label)
        if abs(residual) > abs_tol:
            material.append(share)

    if not breaches:
        return CheckResult(
            name="pbt_minus_tax_equals_net_profit",
            passed=True,
            severity="fatal",
            message=f"PBT - Tax = Net Profit in all {len(rows)} years checked.",
            details=details,
        )

    # Does the residual look like ownership rather than a mistake?
    same_sign = (all(s > 0 for s in material) or all(s < 0 for s in material))
    biggest = max((abs(s) for s in material), default=0.0)
    if len(material) >= min_years and same_sign and biggest <= max_share:
        side = "minority interest in partly-owned subsidiaries" if material[0] > 0 \
            else "share of profit of associates added below the tax line"
        return CheckResult(
            name="pbt_minus_tax_equals_net_profit",
            passed=True,
            severity="fatal",
            message=(f"PBT - Tax differs from Net Profit by up to "
                     f"{biggest:.1%} of after-tax profit, with the same sign in "
                     f"{len(material)} of {len(rows)} years. Consistent with "
                     f"{side}, not a parse error; the gap is recorded as "
                     "minority_and_associates on every year."),
            details=details,
        )

    return CheckResult(
        name="pbt_minus_tax_equals_net_profit",
        passed=False,
        severity="fatal",
        message=("PBT minus Tax does not equal Net Profit in "
                 f"{', '.join(breaches)}, and the gap is too large or too "
                 f"erratic to be minority interest (largest {biggest:.1%} of "
                 f"after-tax profit, consistent in {len(material)} of "
                 f"{len(rows)} years). The profit and loss rows were read "
                 "wrongly or the file was edited."),
        details=details,
    )


# No year missing in the 5-year window: we need `window_years` rows and their
# fiscal years must run consecutively.
def check_no_missing_years(table, assumptions):
    window = assumptions["data"]["window_years"]
    rows = table.last_n(window)
    years = [row.fiscal_year for row in rows]

    if len(rows) < window:
        return CheckResult(
            name="no_missing_years",
            passed=False,
            severity="fatal",
            message=(f"Only {len(rows)} financial years are usable but {window} "
                     f"are needed. Years found: {[r.label for r in rows]}."),
            details={"years": [r.label for r in rows], "needed": window},
        )

    expected = list(range(years[0], years[0] + window))
    if years != expected:
        return CheckResult(
            name="no_missing_years",
            passed=False,
            severity="fatal",
            message=(f"The {window}-year window has a gap: years found "
                     f"{[fy_label(y) for y in years]}, expected "
                     f"{[fy_label(y) for y in expected]}."),
            details={"found": years, "expected": expected},
        )

    return CheckResult(
        name="no_missing_years",
        passed=True,
        severity="fatal",
        message=f"{window} consecutive years present: {[r.label for r in rows]}.",
        details={"years": [r.label for r in rows]},
    )


# Units are Rs crore. Two tests:
#   1. revenue sits inside the plausible band for a Nifty 100 company, in every
#      year of the window;
#   2. Equity Share Capital (Rs cr) / Shares (cr) = Face Value (Rs per share),
#      in the latest year, which catches a share count in the wrong unit.
#
# The face value test is applied to the latest year only. Screener's adjusted
# share count is restated for later bonuses and splits while Equity Share
# Capital is reported as it stood, so the identity legitimately breaks in
# earlier years - Infosys' 1:1 bonus in FY19 is one example. In the latest year
# there is nothing left to restate for, so it must hold.
def check_units_are_crore(table, assumptions):
    settings = assumptions["validation"]["units_check"]
    window = assumptions["data"]["window_years"]
    problems = {}

    for row in table.last_n(window):
        if not settings["revenue_min_cr"] <= row.revenue <= settings["revenue_max_cr"]:
            problems[f"{row.label}:revenue"] = {
                "revenue": row.revenue,
                "expected_between": [settings["revenue_min_cr"],
                                     settings["revenue_max_cr"]],
            }

    row = table.latest()
    if row.face_value and row.equity_share_capital and row.shares_outstanding:
        implied = row.equity_share_capital / row.shares_outstanding
        tolerance = settings["face_value_rel_tolerance"] * row.face_value
        if abs(implied - row.face_value) > tolerance:
            problems[f"{row.label}:face_value"] = {
                "equity_share_capital_cr": row.equity_share_capital,
                "shares_outstanding_cr": row.shares_outstanding,
                "implied_face_value": round(implied, 4),
                "reported_face_value": row.face_value,
            }

    if problems:
        return CheckResult(
            name="units_are_rs_crore",
            passed=False,
            severity="fatal",
            message=("Figures do not look like Rs crore: "
                     f"{', '.join(problems)}. Check the export's units."),
            details=problems,
        )
    return CheckResult(
        name="units_are_rs_crore",
        passed=True,
        severity="fatal",
        message="Revenue is inside the expected Rs crore band and the share "
                "count matches the face value.",
        details={"unit": table.unit},
    )


# No sudden 10x jumps. A year-on-year change bigger than max_ratio in any of
# the fields listed in config is almost always a units mistake. Tiny bases are
# ignored (ignore_below_cr) because small numbers jump for real reasons.
def check_no_sudden_jumps(table, assumptions):
    settings = assumptions["validation"]["jump_check"]
    window = assumptions["data"]["window_years"]
    rows = table.last_n(window)
    jumps = {}

    for field in settings["fields"]:
        if not hasattr(rows[0], field):
            raise DataFileError(
                f"assumptions.yaml lists '{field}' under validation.jump_check."
                "fields, but there is no such field in the financials table."
            )
        for before, after in zip(rows, rows[1:]):
            old = abs(getattr(before, field))
            new = abs(getattr(after, field))
            floor = settings["ignore_below_cr"]
            if max(old, new) < floor:
                continue
            if old == 0:
                continue
            ratio = new / old
            if ratio > settings["max_ratio"] or ratio < 1.0 / settings["max_ratio"]:
                jumps[f"{field}:{before.label}->{after.label}"] = {
                    "from": getattr(before, field),
                    "to": getattr(after, field),
                    "ratio": round(ratio, 2),
                    "max_ratio": settings["max_ratio"],
                }

    if jumps:
        return CheckResult(
            name="no_sudden_jumps",
            passed=False,
            severity="fatal",
            message=(f"Values jump by more than {settings['max_ratio']}x: "
                     f"{', '.join(jumps)}. This is usually a units error in the file."),
            details=jumps,
        )
    return CheckResult(
        name="no_sudden_jumps",
        passed=True,
        severity="fatal",
        message=f"No year-on-year change above {settings['max_ratio']}x in "
                f"{', '.join(settings['fields'])}.",
        details={"fields": settings["fields"]},
    )


# Warning only: EBITDA + Other Income - Depreciation - Interest should be close
# to PBT. Exceptional items legitimately break this, so it is reported but does
# not stop the memo.
def check_pl_bridge(table, assumptions):
    rel_tol = assumptions["validation"]["pl_bridge_check"]["rel_tolerance"]
    window = assumptions["data"]["window_years"]
    off = {}

    for row in table.last_n(window):
        built = row.ebitda + (row.other_income or 0.0) - row.depreciation - row.interest
        gap = built - row.pbt
        if abs(gap) > rel_tol * max(abs(row.pbt), 1.0):
            off[row.label] = {"ebitda": round(row.ebitda, 2),
                              "other_income": row.other_income,
                              "depreciation": row.depreciation,
                              "interest": row.interest,
                              "implied_pbt": round(built, 2),
                              "reported_pbt": row.pbt,
                              "gap": round(gap, 2)}

    if off:
        return CheckResult(
            name="profit_and_loss_bridge",
            passed=False,
            severity="warning",
            message=("EBITDA + Other Income - Depreciation - Interest differs "
                     f"from reported PBT in {', '.join(off)}. Usually "
                     "exceptional items; worth a look before trusting EBITDA."),
            details=off,
        )
    return CheckResult(
        name="profit_and_loss_bridge",
        passed=True,
        severity="warning",
        message="EBITDA, other income, depreciation and interest add up to PBT.",
        details={},
    )


# How much of one year's profit went to minorities, as a share of net profit.
# Positive only: a negative residual is profit added below the tax line (the
# share of associates), which needs nothing added to capital employed.
# Used by the minority interest check and by ROCE, so both agree on when a
# company counts as having minorities.
def minority_share_of_profit(row):
    residual = row.minority_and_associates or 0.0
    if residual <= 0:
        return 0.0
    return residual / max(abs(row.net_profit), 1.0)


# Warning only: capex is derived from the change in fixed assets, so anything
# that moves the asset base without cash being spent looks like capex. The
# clearest case is FY20, when Ind AS 116 put leases on the balance sheet and
# Net Block jumped for every company with leased offices.
#
# Capex far above depreciation in a single year is the signature of that, so it
# is flagged. The year's figures are still kept - this is a warning, because a
# genuine factory build looks the same - but free cash flow for that year
# should not be trusted, and the memo must say so. Every year in the table is
# checked, not just the 5-year window, because Step 3 reads the longer history.
# Is this year's capex believable as money actually spent?
# Returns (ok, reason) - reason is None when it is fine. Shared by the capex
# check and by Step 4, which must leave the bad years out of the free cash flow
# margin it projects from.
def capex_looks_like_spending(row, limit):
    if row.capex is None:
        return False, "capex is unknown for this year"
    # A figure read from a real cash flow row is actual spending, however large.
    if "capex" not in row.derived:
        return True, None
    if row.capex < 0:
        return False, "negative, so the asset base shrank (disposals or a demerger)"
    if row.depreciation > 0 and row.capex / row.depreciation > limit:
        return False, f"{row.capex / row.depreciation:.1f}x depreciation"
    return True, None


def check_derived_capex_is_plausible(table, assumptions):
    limit = assumptions["validation"]["capex_check"]["max_capex_to_depreciation"]
    odd = {}

    for row in table.years:
        # A year with no capex at all is not suspicious, just unknown.
        if row.capex is None:
            continue
        ok, reason = capex_looks_like_spending(row, limit)
        if ok:
            continue

        ratio = (row.capex / row.depreciation) if row.depreciation > 0 else None
        odd[row.label] = {"derived_capex": round(row.capex, 2),
                          "depreciation": row.depreciation,
                          "ratio": None if ratio is None else round(ratio, 2),
                          "max_ratio": limit,
                          "net_block": row.net_block,
                          "reason": reason,
                          "free_cash_flow": (None if row.free_cash_flow is None
                                             else round(row.free_cash_flow, 2))}

    if odd:
        years = ", ".join(f"{label} ({values['reason']})"
                          for label, values in odd.items())
        return CheckResult(
            name="derived_capex_is_plausible",
            passed=False,
            severity="warning",
            message=(f"Derived capex does not look like capital spending in "
                     f"{years}. The asset base moved for an accounting reason "
                     "(leases arriving on the balance sheet, a revaluation, an "
                     "acquisition, a disposal) rather than cash being spent, so "
                     "free cash flow for those years should not be averaged "
                     "into a projection."),
            details=odd,
        )
    return CheckResult(
        name="derived_capex_is_plausible",
        passed=True,
        severity="warning",
        message=(f"Derived capex is positive and no more than {limit}x "
                 "depreciation in every year."),
        details={},
    )


# Warning only: years distorted by an exceptional item.
#
# The Screener export has no exceptional items row and its PBT reconciles
# exactly without one, so there is nothing here to discover from the file: the
# figures come from config/manual_figures.yaml, typed in from annual reports.
# This check turns what you recorded there into something the memo has to
# mention, so a one-off charge is never read as a change in the business.
#
# Reported profit stays the basis for ROE and EPS, matching the company's own
# return-on-net-worth definition.
def check_exceptional_items(table, assumptions):
    limit = assumptions["validation"]["exceptional_items_check"]["max_share_of_net_profit"]
    flagged = {}

    for row in table.years:
        if row.exceptional_items is None:
            continue
        share = row.exceptional_items / max(abs(row.net_profit), 1.0)
        if abs(share) > limit:
            flagged[row.label] = {
                "exceptional_items": row.exceptional_items,
                "net_profit": row.net_profit,
                "net_profit_excluding_exceptionals":
                    round(row.net_profit_excluding_exceptionals, 2),
                "share_of_net_profit": round(share, 4),
                "source": row.field_sources.get("exceptional_items"),
            }

    if flagged:
        years = ", ".join(
            f"{label} ({values['share_of_net_profit']:+.1%} of net profit)"
            for label, values in flagged.items())
        return CheckResult(
            name="exceptional_items_are_flagged",
            passed=False,
            severity="warning",
            message=(f"Reported profit includes exceptional items in {years}. "
                     "Growth rates and margins through those years are not "
                     "comparable, and the memo must say so."),
            details=flagged,
        )
    return CheckResult(
        name="exceptional_items_are_flagged",
        passed=True,
        severity="warning",
        message="No year has an exceptional item above "
                f"{limit:.0%} of net profit on record.",
        details={},
    )


# Warning only: the company clearly has minority interest, but nobody has
# supplied the balance sheet figure.
#
# We know it exists because PBT - Tax - Net Profit is consistently positive.
# Without the balance sheet amount, ROCE is overstated (capital employed is
# missing the minority's share while EBIT includes all of the subsidiary's
# profit) and EV is understated. Both are fixed by adding the figure to
# config/manual_figures.yaml, so the check names the years it needs.
def check_minority_interest_supplied(table, assumptions):
    threshold = assumptions["validation"]["minority_interest_check"]["min_share_of_net_profit"]
    window = assumptions["data"]["window_years"]
    rows = table.last_n(window)

    details = {}
    shares_profit = []
    for row in rows:
        share = minority_share_of_profit(row)
        details[row.label] = {
            "minority_and_associates": round(row.minority_and_associates or 0.0, 2),
            "share_of_net_profit": round(share, 4),
            "minority_interest": row.minority_interest,
        }
        if share > threshold:
            shares_profit.append(row.label)

    if not shares_profit:
        return CheckResult(
            name="minority_interest_supplied",
            passed=True,
            severity="warning",
            message=(f"No year gives more than {threshold:.0%} of net profit to "
                     "minorities, so no balance sheet figure is needed for "
                     "ROCE or EV."),
            details=details,
        )

    # Minority interest sits on the balance sheet in every year, not only the
    # years where its share of profit happened to be large, so ask for all of
    # them once the company is known to have minorities.
    gaps = [row.label for row in rows if row.minority_interest is None]
    if gaps:
        return CheckResult(
            name="minority_interest_supplied",
            passed=False,
            severity="warning",
            message=(f"Minorities take more than {threshold:.0%} of net profit "
                     f"in {', '.join(shares_profit)}, but the balance sheet "
                     f"minority interest is missing for {', '.join(gaps)}. "
                     "Until it is added to config/manual_figures.yaml from the "
                     "annual report, ROCE is overstated and EV understated for "
                     "those years."),
            details=details,
        )
    return CheckResult(
        name="minority_interest_supplied",
        passed=True,
        severity="warning",
        message=("Balance sheet minority interest is supplied for every year "
                 "in the window, so ROCE and EV include it."),
        details=details,
    )


# Warning only: periods that are not ordinary 12-month years ending in the
# usual month.
#
# Two separate problems, both of which make a figure look like business
# performance when it is not:
#
#   * a long or short period. Nestle India moved its year end from December to
#     March, so the period ending March 2024 is 15 months: revenue, profit and
#     ROE are all inflated for that year, and the drop to the next 12-month
#     year reads as a 17% decline when the business did not shrink. Ratios are
#     annualised where that matters (Step 3) and the memo has to say so.
#   * a year end in a different month from everyone else. Nestle's pre-change
#     years end in December and Siemens' end in September, so their FY labels
#     are months out of step with a March-ending company's.
def check_reporting_periods(table, assumptions):
    expected_month = table.fiscal_year_end_month
    odd_length = {}
    odd_month = {}
    unknown = []

    for row in table.years:
        if row.period_months is None:
            unknown.append(row.label)
        elif row.period_months != 12:
            odd_length[row.label] = {"period_months": row.period_months,
                                     "period_end": str(row.period_end),
                                     "revenue": row.revenue}
        if row.period_end.month != expected_month:
            odd_month[row.label] = {"period_end": str(row.period_end),
                                    "expected_month": expected_month}

    if odd_length or odd_month:
        parts = []
        if odd_length:
            parts.append("periods that are not 12 months: " + ", ".join(
                f"{label} ({values['period_months']} months)"
                for label, values in odd_length.items()))
        if odd_month:
            parts.append(f"year ends outside month {expected_month}: "
                         + ", ".join(f"{label} ({values['period_end']})"
                                     for label, values in odd_month.items()))
        return CheckResult(
            name="reporting_periods_are_normal_years",
            passed=False,
            severity="warning",
            message=("; ".join(parts) + ". Growth rates and returns across "
                     "those years are not comparable unless annualised, and "
                     "the FY labels do not line up with other companies."),
            details={"odd_length": odd_length, "odd_month": odd_month,
                     "unknown_length": unknown},
        )
    return CheckResult(
        name="reporting_periods_are_normal_years",
        passed=True,
        severity="warning",
        message=f"Every year is 12 months and ends in month {expected_month}.",
        details={"unknown_length": unknown},
    )


# Warning only: the year the 5-year CAGR is measured from is an abnormal one,
# so every growth rate taken from that window is flattered.
#
# Maruti and Eicher both show 21% five-year revenue CAGRs measured from FY21, a
# COVID-depressed base; over longer windows they grow at 12-16%. A growth rate
# is only as good as the year it starts from, and that year is chosen by the
# window rather than by the business.
#
# Two tests, because a slump can arrive in one step or spread over two.
def check_growth_base_year_is_normal(table, assumptions):
    settings = assumptions["validation"]["growth_base_check"]
    window = assumptions["data"]["window_years"]
    rows = table.years

    # The base year of the window's CAGR is one year before the window starts.
    if len(rows) < window + 2:
        return CheckResult(
            name="growth_base_year_is_normal",
            passed=True,
            severity="warning",
            message=("Not enough history before the CAGR base year to judge "
                     "whether it was a normal year."),
            details={"years_in_file": len(rows)},
        )

    base = rows[-(window + 1)]
    earlier = rows[:-(window + 1)]
    prior = earlier[-1]
    peak = max(earlier, key=lambda row: row.revenue)

    from_prior = base.revenue / prior.revenue - 1 if prior.revenue else 0.0
    from_peak = base.revenue / peak.revenue - 1 if peak.revenue else 0.0

    # The third test, and the sharpest: how much the window's own CAGR exceeds
    # the one measured over the whole file. Across the ten test companies this
    # separates cleanly - Maruti 9.5 points and Eicher 7.5, against 4.7 for the
    # next highest and under 1 point for six of them. It catches a flattering
    # window directly, by its effect, rather than by guessing at the cause.
    window_cagr = revenue_cagr_over(table, window)
    full_cagr = revenue_cagr_over(table, len(rows) - 1)
    dispersion = (None if window_cagr is None or full_cagr is None
                  else window_cagr - full_cagr)

    details = {"base_year": base.label, "base_revenue": base.revenue,
               "prior_year": prior.label, "prior_revenue": prior.revenue,
               "decline_from_prior_year": round(from_prior, 4),
               "peak_year": peak.label, "peak_revenue": peak.revenue,
               "decline_from_peak": round(from_peak, 4),
               "window_cagr": None if window_cagr is None else round(window_cagr, 2),
               "full_file_cagr": None if full_cagr is None else round(full_cagr, 2),
               "cagr_dispersion": None if dispersion is None else round(dispersion, 2)}

    reasons = []
    if from_prior < -settings["max_decline_from_prior_year"]:
        reasons.append(f"its revenue was {from_prior:.0%} below {prior.label}")
    if from_peak < -settings["max_decline_from_peak"]:
        reasons.append(f"its revenue was {from_peak:.0%} below the "
                       f"{peak.label} peak")
    if dispersion is not None and dispersion > settings["max_cagr_dispersion_points"]:
        reasons.append(f"the {window}-year CAGR of {window_cagr:.1f}% is "
                       f"{dispersion:.1f} points above the {full_cagr:.1f}% "
                       "measured over the whole file")

    if reasons:
        return CheckResult(
            name="growth_base_year_is_normal",
            passed=False,
            severity="warning",
            message=(f"The {window}-year CAGR is measured from {base.label}, and "
                     + "; ".join(reasons) + ". Growth rates from that window are "
                     "flattered; the long-run figures are the safer basis."),
            details=details,
        )
    return CheckResult(
        name="growth_base_year_is_normal",
        passed=True,
        severity="warning",
        message=(f"{base.label}, the {window}-year CAGR base, looks like a "
                 f"normal year ({from_prior:+.0%} against {prior.label}, "
                 f"{from_peak:+.0%} against the {peak.label} peak"
                 + ("" if dispersion is None
                    else f", window CAGR {dispersion:+.1f} points against the "
                         "whole file") + ")."),
        details=details,
    )


# All the checks, in the order the app should show them.
ALL_CHECKS = [
    check_pbt_minus_tax,
    check_no_missing_years,
    check_units_are_crore,
    check_no_sudden_jumps,
    check_pl_bridge,
    check_derived_capex_is_plausible,
    check_exceptional_items,
    check_minority_interest_supplied,
    check_reporting_periods,
    check_growth_base_year_is_normal,
]


# Runs every check and collects the results into one report.
def validate_financials(table, assumptions, checked_on=None):
    results = [check(table, assumptions) for check in ALL_CHECKS]
    return ValidationReport(
        ticker=table.ticker,
        checked_on=checked_on or dt.date.today(),
        checks=results,
    )


# The checks that apply to a peer company (Step 4). Only its latest year is
# used, for a multiple, so the 5-year window check would reject a peer for no
# reason. The arithmetic and units checks still have to pass.
PEER_CHECKS = [
    check_pbt_minus_tax,
    check_units_are_crore,
    check_reporting_periods,
]


# Validates a company that is only being used as a peer.
def validate_peer(table, assumptions, checked_on=None):
    results = [check(table, assumptions) for check in PEER_CHECKS]
    return ValidationReport(
        ticker=table.ticker,
        checked_on=checked_on or dt.date.today(),
        checks=results,
    )


# Runs the checks and raises DataValidationError if a fatal one failed, so a
# caller that wants "clean data or nothing" can use this instead.
def validate_or_raise(table, assumptions, checked_on=None):
    report = validate_financials(table, assumptions, checked_on)
    if not report.ok:
        raise DataValidationError(report)
    return report
