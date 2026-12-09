"""
Tests for the sum of the parts (src/sotp.py): the core's capital and return,
the investments split, the revenue reconciliation, the EBIT-based core DCF and
the combination.

All on the fake Screener table from conftest.py, with figures changed by hand
where a test needs a particular number. No real company data is read.
"""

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


# standalone 600 + 150 + 100 = 850 against 1,000: a 15% gap passes at 15%...
def test_reconciliation_passes_inside_the_limit(fake_table):
    standalone = with_latest(fake_table, revenue=600.0).latest()
    consolidated = with_latest(fake_table, revenue=1000.0).latest()
    check = sotp.check_revenue_reconciliation(
        standalone, consolidated, subsidiaries(150.0, 100.0), 0.15)
    assert check.passed
    assert check.details["gap_share"] == pytest.approx(0.15)


# ...and 600 + 150 = 750 against 1,000, a 25% gap, fails loudly.
def test_reconciliation_fails_above_the_limit(fake_table):
    standalone = with_latest(fake_table, revenue=600.0).latest()
    consolidated = with_latest(fake_table, revenue=1000.0).latest()
    check = sotp.check_revenue_reconciliation(
        standalone, consolidated, subsidiaries(150.0), 0.15)
    assert not check.passed and check.severity == "fatal"
    assert check.details["gap_cr"] == pytest.approx(250.0)
    assert "withheld" in check.message


def test_reconciliation_fails_when_a_subsidiary_revenue_is_missing(fake_table):
    row = fake_table.latest()
    check = sotp.check_revenue_reconciliation(
        row, row, subsidiaries(150.0, None), 0.15)
    assert not check.passed
    assert "SUB1" in check.message and "no export" in check.message


def test_reconciliation_fails_when_the_two_exports_end_in_different_years(fake_table):
    consolidated = fake_table.years[-2]
    check = sotp.check_revenue_reconciliation(
        fake_table.latest(), consolidated, subsidiaries(1.0), 0.15)
    assert not check.passed
    assert "same year" in check.message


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


# Tax 25% in every year except one with an exceptional item at 60%: the core
# rate leaves that year out, the ordinary rate does not.
def test_the_core_tax_rate_leaves_out_exceptional_years(fake_table, assumptions):
    latest = fake_table.latest()
    table = with_latest(fake_table, exceptional_items=-100.0,
                        tax=0.60 * latest.pbt)
    settings = assumptions["valuation"]

    plain, _ = valuation.effective_tax_rate(table, settings, 5)
    core, note = valuation.effective_tax_rate(table, settings, 5,
                                              skip_exceptional_years=True)
    assert core == pytest.approx(0.25, abs=0.001)
    assert plain > 0.30
    assert latest.label in note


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


def test_the_combined_value_is_withheld_when_the_parts_do_not_reconcile(
        fake_table, assumptions, monkeypatch, tmp_path):
    result = run_sotp(fake_table, assumptions, monkeypatch, tmp_path, 100.0)
    assert not result.reconciliation.passed            # 700 against 1,000
    assert result.per_share is None
    assert "reconcile" in result.per_share_withheld_reason

    shown = run_sotp(fake_table, assumptions, monkeypatch, tmp_path, 100.0,
                     include_unreconciled=True)
    assert shown.per_share is not None
    assert any(note.startswith("UNRECONCILED") for note in shown.notes)


def test_the_combined_value_adds_the_parts(fake_table, assumptions,
                                           monkeypatch, tmp_path):
    result = run_sotp(fake_table, assumptions, monkeypatch, tmp_path, 350.0)
    assert result.reconciliation.passed                # 950 against 1,000
    core = result.core["base"].equity_value
    shares = result.shares_outstanding
    assert result.per_share["base"]["20%"] == pytest.approx(
        (core + 500.0 * 0.8 + 200.0) / shares)
    assert result.per_share["base"]["0%"] == pytest.approx(
        (core + 500.0 + 200.0) / shares)
    # Only the treasury line was missing from the split, and the memo says so.
    assert any(gap.startswith("Treasury investments valued at zero")
               for gap in result.known_gaps)
