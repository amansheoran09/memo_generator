"""
Tests for the validation checks (Step 2.3).

Each check has to pass on clean data and fail on data broken in exactly the way
it is meant to catch.
"""

import datetime as dt

import pytest

from src.clean import (
    check_derived_capex_is_plausible,
    check_growth_base_year_is_normal,
    check_no_missing_years,
    check_no_sudden_jumps,
    check_pbt_minus_tax,
    check_pl_bridge,
    check_units_are_crore,
    validate_financials,
    validate_or_raise,
)
from src.schema import DataValidationError


# Finds one check's result in a report by name.
def result(report, name):
    for check in report.checks:
        if check.name == name:
            return check
    raise AssertionError(f"no check called {name} in {[c.name for c in report.checks]}")


# ------------------------------------------------------------------ clean data


def test_clean_data_passes_everything(fake_table, assumptions):
    report = validate_financials(fake_table, assumptions)
    assert report.ok
    assert report.failures() == []
    assert report.warnings() == []
    assert all(check.passed for check in report.checks)
    assert "PASS" in report.summary()


def test_validate_or_raise_returns_the_report_on_clean_data(fake_table, assumptions):
    report = validate_or_raise(fake_table, assumptions)
    assert report.ok


# ------------------------------------------------- PBT - Tax = Net Profit check


def test_pbt_minus_tax_fails_when_net_profit_does_not_add_up(build_fake_table,
                                                             assumptions):
    def break_net_profit(years):
        years[-1]["net_profit"] = years[-1]["net_profit"] * 1.5

    table, _ = build_fake_table(edit=break_net_profit)
    check = check_pbt_minus_tax(table, assumptions)
    assert not check.passed
    assert check.severity == "fatal"
    assert "FY26" in check.message
    assert "FY26" in check.details
    assert not validate_financials(table, assumptions).ok


def test_consistent_minority_interest_is_accepted(build_fake_table, assumptions):
    # A group with partly-owned subsidiaries: net profit is after minority
    # interest, so PBT - Tax - Net Profit is a real 15% every year. This is
    # L&T's situation and it must not block the memo.
    def minority_interest_every_year(years):
        for year in years:
            after_tax = year["pbt"] - year["tax"]
            year["net_profit"] = round(after_tax * 0.85, 2)

    table, _ = build_fake_table(edit=minority_interest_every_year)
    check = check_pbt_minus_tax(table, assumptions)
    assert check.passed
    assert "minority interest" in check.message
    assert validate_financials(table, assumptions).ok

    # And the gap is recorded on every year rather than quietly dropped.
    for row in table.years:
        assert row.minority_and_associates == pytest.approx(
            row.pbt - row.tax - row.net_profit, abs=0.01)
        assert row.minority_and_associates > 0
    assert any("minority interest" in note for note in table.notes)


def test_associate_profit_added_below_the_tax_line_is_accepted(build_fake_table,
                                                               assumptions):
    # The opposite sign: profit added after tax, so net profit exceeds
    # PBT - Tax every year.
    def associate_income_every_year(years):
        for year in years:
            after_tax = year["pbt"] - year["tax"]
            year["net_profit"] = round(after_tax * 1.08, 2)

    table, _ = build_fake_table(edit=associate_income_every_year)
    check = check_pbt_minus_tax(table, assumptions)
    assert check.passed
    assert "associates" in check.message
    assert table.latest().minority_and_associates < 0


def test_a_minority_share_above_the_cap_still_fails(build_fake_table, assumptions):
    cap = assumptions["validation"]["pbt_tax_check"]["max_minority_share"]

    def too_much_to_be_minority_interest(years):
        for year in years:
            after_tax = year["pbt"] - year["tax"]
            year["net_profit"] = round(after_tax * (1 - cap - 0.1), 2)

    table, _ = build_fake_table(edit=too_much_to_be_minority_interest)
    assert not check_pbt_minus_tax(table, assumptions).passed


def test_a_one_off_gap_is_not_accepted_as_minority_interest(build_fake_table,
                                                            assumptions):
    # A residual in a single year is not ownership, it is a mistake - even a
    # small one, and even though it sits inside the minority interest cap.
    def break_one_year_slightly(years):
        years[-1]["net_profit"] = round(years[-1]["net_profit"] * 0.9, 2)

    table, _ = build_fake_table(edit=break_one_year_slightly)
    check = check_pbt_minus_tax(table, assumptions)
    assert not check.passed
    assert "erratic" in check.message


def test_a_sign_flipping_gap_is_not_accepted_as_minority_interest(build_fake_table,
                                                                  assumptions):
    def flip_flop(years):
        for i, year in enumerate(years):
            after_tax = year["pbt"] - year["tax"]
            factor = 0.9 if i % 2 == 0 else 1.1
            year["net_profit"] = round(after_tax * factor, 2)

    table, _ = build_fake_table(edit=flip_flop)
    assert not check_pbt_minus_tax(table, assumptions).passed


def test_pbt_minus_tax_allows_small_rounding_differences(build_fake_table,
                                                         assumptions):
    tolerance = assumptions["validation"]["pbt_tax_check"]["abs_tolerance_cr"]

    def nudge_net_profit(years):
        years[-1]["net_profit"] = round(years[-1]["net_profit"] + tolerance / 2, 2)

    table, _ = build_fake_table(edit=nudge_net_profit)
    assert check_pbt_minus_tax(table, assumptions).passed


# ------------------------------------------------------------- missing year check


def test_missing_year_in_the_window_is_caught(build_fake_table, assumptions):
    # FY23 is absent: 2021, 2022, 2024, 2025, 2026.
    years = [dt.date(y, 3, 31) for y in (2021, 2022, 2024, 2025, 2026)]
    table, _ = build_fake_table(period_ends=years)
    check = check_no_missing_years(table, assumptions)
    assert not check.passed
    assert "gap" in check.message
    assert check.details["expected"] != check.details["found"]


def test_too_few_years_is_caught(build_fake_table, assumptions):
    years = [dt.date(y, 3, 31) for y in (2023, 2024, 2025, 2026)]
    table, _ = build_fake_table(period_ends=years)
    check = check_no_missing_years(table, assumptions)
    assert not check.passed
    assert "needed" in check.details


def test_exactly_five_consecutive_years_passes(build_fake_table, assumptions):
    years = [dt.date(y, 3, 31) for y in (2022, 2023, 2024, 2025, 2026)]
    table, _ = build_fake_table(period_ends=years)
    assert check_no_missing_years(table, assumptions).passed


# ---------------------------------------------------------------- units check


def test_rupees_instead_of_crore_is_caught(build_fake_table, assumptions):
    # A whole file in rupees: every figure 1 crore times too big. Ratios between
    # years are unchanged, so only the units check can catch this.
    def to_rupees(years):
        for year in years:
            for key, value in year.items():
                if isinstance(value, (int, float)):
                    year[key] = value * 1e7

    table, _ = build_fake_table(edit=to_rupees)
    check = check_units_are_crore(table, assumptions)
    assert not check.passed
    assert check.severity == "fatal"
    assert any("revenue" in key for key in check.details)


def test_a_share_count_that_is_not_a_clean_unit_error_is_reported(build_fake_table,
                                                                  assumptions):
    # A share count out by a power of ten is repaired automatically (see
    # test_absolute_share_count_is_converted_to_crore). Out by 3.7x is not a
    # unit convention, it is a wrong number, so the check must fail rather than
    # patch it.
    def wrong_share_count(years):
        for year in years:
            year["shares"] = year["shares"] * 3.7

    table, _ = build_fake_table(edit=wrong_share_count)
    check = check_units_are_crore(table, assumptions)
    assert not check.passed
    assert any("face_value" in key for key in check.details)
    assert not validate_financials(table, assumptions).ok


def test_the_face_value_test_looks_only_at_the_latest_year(build_fake_table,
                                                           assumptions):
    # Screener restates the adjusted share count for later bonuses and splits
    # but leaves Equity Share Capital as reported, so the identity legitimately
    # breaks in earlier years. Infosys' 1:1 bonus in FY19 does exactly this.
    # Only the latest year, where nothing is left to restate for, must hold.
    def bonus_issue_in_the_middle(years):
        for year in years[:3]:
            year["equity_capital"] = year["equity_capital"] / 2

    table, _ = build_fake_table(edit=bonus_issue_in_the_middle)
    assert check_units_are_crore(table, assumptions).passed


def test_units_check_passes_on_clean_data(fake_table, assumptions):
    check = check_units_are_crore(fake_table, assumptions)
    assert check.passed


# ----------------------------------------------------------------- jump check


def test_a_ten_times_jump_in_one_year_is_caught(build_fake_table, assumptions):
    def inflate_one_year_of_sales(years):
        years[-1]["sales"] = years[-1]["sales"] * 12

    table, _ = build_fake_table(edit=inflate_one_year_of_sales)
    check = check_no_sudden_jumps(table, assumptions)
    assert not check.passed
    assert "revenue:FY25->FY26" in check.details
    assert check.details["revenue:FY25->FY26"]["ratio"] > 10


def test_a_collapse_by_more_than_ten_times_is_also_caught(build_fake_table,
                                                          assumptions):
    def shrink_one_year_of_sales(years):
        years[-1]["sales"] = years[-1]["sales"] / 15

    table, _ = build_fake_table(edit=shrink_one_year_of_sales)
    assert not check_no_sudden_jumps(table, assumptions).passed


def test_normal_growth_does_not_trip_the_jump_check(fake_table, assumptions):
    assert check_no_sudden_jumps(fake_table, assumptions).passed


# ------------------------------------------- warning: profit and loss bridge


def test_profit_and_loss_bridge_is_a_warning_not_a_blocker(build_fake_table,
                                                           assumptions):
    # Other income large enough that EBITDA + OI - D - I no longer equals PBT.
    # Real companies do this with exceptional items, so the memo still runs.
    def inflate_other_income(years):
        years[-1]["other_income"] = years[-1]["sales"] * 0.5

    table, _ = build_fake_table(edit=inflate_other_income)
    check = check_pl_bridge(table, assumptions)
    assert not check.passed
    assert check.severity == "warning"

    report = validate_financials(table, assumptions)
    assert report.ok                      # warnings never block the memo
    assert result(report, "profit_and_loss_bridge").passed is False
    assert len(report.warnings()) == 1
    assert "WARN" in report.summary()


# ------------------------------------- warning: capex that is not really capex


def test_a_lease_style_jump_in_fixed_assets_is_flagged(build_fake_table,
                                                       assumptions):
    # What Ind AS 116 did in FY20: leased offices arrive on the balance sheet,
    # Net Block jumps, and the derived capex counts it as money spent.
    def leases_arrive_on_the_balance_sheet(years):
        for year in years[3:]:
            year["net_block"] = year["net_block"] + 500.0

    table, _ = build_fake_table(edit=leases_arrive_on_the_balance_sheet)
    check = check_derived_capex_is_plausible(table, assumptions)
    assert not check.passed
    assert check.severity == "warning"
    assert "FY24" in check.details
    assert check.details["FY24"]["ratio"] > 3.0

    # A warning, so the memo still runs - the year is suspect, not wrong.
    assert validate_financials(table, assumptions).ok


def test_negative_derived_capex_is_flagged(build_fake_table, assumptions):
    # L&T FY26: the asset base shrank, so the derivation returns a negative
    # capex. That is disposals, not spending, and it inflates free cash flow.
    def sell_off_half_the_asset_base(years):
        years[-1]["net_block"] = years[-1]["net_block"] / 2

    table, _ = build_fake_table(edit=sell_off_half_the_asset_base)
    assert table.latest().capex < 0

    check = check_derived_capex_is_plausible(table, assumptions)
    assert not check.passed
    assert "negative" in check.details["FY26"]["reason"]
    assert validate_financials(table, assumptions).ok      # warning, not fatal


def test_normal_capex_does_not_trip_the_check(fake_table, assumptions):
    assert check_derived_capex_is_plausible(fake_table, assumptions).passed


def test_capex_read_from_a_cash_flow_row_is_never_flagged(fake_table,
                                                          assumptions):
    # Only derived capex can be distorted by the asset base moving. A figure
    # read straight from the file is real spending, however large.
    for row in fake_table.years:
        row.capex = row.depreciation * 50
        row.derived.pop("capex", None)
    assert check_derived_capex_is_plausible(fake_table, assumptions).passed


# ------------------------------------- warning: an abnormal CAGR base year


def test_a_covid_style_slump_in_the_cagr_base_year_is_flagged(build_fake_table,
                                                              assumptions):
    # The 5-year CAGR is measured from the sixth-newest year. If that year was
    # a slump, every growth rate from the window is flattered - Maruti's and
    # Eicher's 21% both start from a depressed FY21.
    def slump_in_the_base_year(years):
        years[-6]["sales"] = years[-6]["sales"] * 0.75     # 25% below trend

    table, _ = build_fake_table(period_ends=[dt.date(y, 3, 31)
                                             for y in range(2019, 2027)],
                                edit=slump_in_the_base_year)
    check = check_growth_base_year_is_normal(table, assumptions)
    assert not check.passed
    assert check.severity == "warning"
    assert "FY21" in check.message
    assert check.details["decline_from_prior_year"] < -0.15
    # A warning: the data is right, it is the window that misleads.
    assert validate_financials(table, assumptions).ok


def test_a_slump_spread_over_two_years_is_also_caught(build_fake_table,
                                                      assumptions):
    # Maruti's shape: the fall arrives in two steps, so no single year-on-year
    # drop breaches 15%, but the base year still sits far below the earlier
    # peak. Written as explicit revenues so the shape is plain.
    #            FY18  FY19  FY20  FY21  FY22  FY23  FY24  FY25  FY26  FY27
    revenues = [1000, 1100, 1250, 1000, 950, 1000, 1100, 1200, 1300, 1400]

    def two_step_decline(years):
        for year, sales in zip(years, revenues):
            year["sales"] = float(sales)

    table, _ = build_fake_table(period_ends=[dt.date(y, 3, 31)
                                             for y in range(2018, 2028)],
                                edit=two_step_decline)
    check = check_growth_base_year_is_normal(table, assumptions)

    # The CAGR base is the sixth-newest year, at 950 - only 5% below the year
    # before it, but 24% below the 1,250 peak two years earlier.
    assert check.details["base_revenue"] == pytest.approx(950.0)
    assert check.details["decline_from_prior_year"] == pytest.approx(-0.05, abs=0.01)
    assert check.details["decline_from_peak"] == pytest.approx(-0.24, abs=0.01)
    assert not check.passed
    assert "peak" in check.message


def test_a_normal_base_year_passes(build_fake_table, assumptions):
    table, _ = build_fake_table(period_ends=[dt.date(y, 3, 31)
                                             for y in range(2019, 2027)])
    check = check_growth_base_year_is_normal(table, assumptions)
    assert check.passed
    assert "normal year" in check.message


def test_too_little_history_to_judge_the_base_year(fake_table, assumptions):
    # Six years of data cannot say whether the base year was normal, because
    # there is nothing before it to compare with.
    check = check_growth_base_year_is_normal(fake_table, assumptions)
    assert check.passed
    assert "Not enough history" in check.message


# -------------------------------------------------------- refusing to go on


def test_validate_or_raise_raises_and_carries_the_report(build_fake_table,
                                                         assumptions):
    def break_net_profit(years):
        years[-1]["net_profit"] = years[-1]["net_profit"] * 2

    table, _ = build_fake_table(edit=break_net_profit)
    with pytest.raises(DataValidationError) as error:
        validate_or_raise(table, assumptions)

    assert "pbt_minus_tax_equals_net_profit" in str(error.value)
    assert error.value.report.ok is False
    assert len(error.value.report.failures()) >= 1


def test_every_check_runs_even_when_one_fails(build_fake_table, assumptions):
    def break_everything(years):
        years[-1]["net_profit"] = years[-1]["net_profit"] * 2
        years[-1]["sales"] = years[-1]["sales"] * 20

    table, _ = build_fake_table(edit=break_everything)
    report = validate_financials(table, assumptions)
    names = [check.name for check in report.checks]
    assert names == [
        "pbt_minus_tax_equals_net_profit",
        "no_missing_years",
        "units_are_rs_crore",
        "no_sudden_jumps",
        "profit_and_loss_bridge",
        "derived_capex_is_plausible",
        "exceptional_items_are_flagged",
        "minority_interest_supplied",
        "reporting_periods_are_normal_years",
        "growth_base_year_is_normal",
    ]
    assert len(report.failures()) >= 2


def test_negative_revenue_in_the_file_is_rejected_by_the_schema(build_fake_table):
    def negative_sales(years):
        years[-1]["sales"] = -500.0

    with pytest.raises(Exception) as error:
        build_fake_table(edit=negative_sales)
    assert "revenue" in str(error.value)
