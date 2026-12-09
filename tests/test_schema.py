"""
Tests for the data schema (Step 2.2): the shape every later step relies on.
"""

import datetime as dt

import pytest
from pydantic import ValidationError

from src.schema import (
    CheckResult,
    FinancialYear,
    ValidationReport,
)


# A valid row, with made-up numbers, that tests can change one field of.
def a_year(**changes):
    values = {
        "label": "FY26",
        "fiscal_year": 2026,
        "period_end": dt.date(2026, 3, 31),
        "revenue": 1000.0,
        "ebitda": 230.0,
        "depreciation": 40.0,
        "interest": 10.0,
        "pbt": 190.0,
        "tax": 47.5,
        "net_profit": 142.5,
        "total_equity": 900.0,
        "total_debt": 200.0,
        "cash": 150.0,
        "operating_cash_flow": 164.0,
        "capex": 100.0,
        "shares_outstanding": 100.0,
        "debtors": 150.0,
        "source": "test",
        "fetched_on": dt.date(2026, 4, 1),
    }
    values.update(changes)
    return FinancialYear(**values)


def test_a_valid_year_is_accepted():
    year = a_year()
    assert year.unit == "INR_crore"
    assert year.derived == {}


def test_negative_revenue_is_rejected():
    with pytest.raises(ValidationError) as error:
        a_year(revenue=-1.0)
    assert "revenue" in str(error.value)


def test_negative_cash_debt_and_debtors_are_rejected():
    for field in ("cash", "total_debt", "debtors", "depreciation", "interest"):
        with pytest.raises(ValidationError):
            a_year(**{field: -5.0})


def test_losses_and_negative_net_worth_are_allowed():
    # These are real situations, not parsing mistakes.
    year = a_year(net_profit=-100.0, pbt=-120.0, tax=-20.0, total_equity=-50.0)
    assert year.net_profit == -100.0
    assert year.total_equity == -50.0


def test_shares_outstanding_must_be_positive():
    with pytest.raises(ValidationError):
        a_year(shares_outstanding=0.0)


def test_unknown_fields_are_refused():
    # Catches a typo in a field name instead of silently ignoring it.
    with pytest.raises(ValidationError):
        a_year(net_profit_margin=12.0)


def test_ebit_is_ebitda_minus_depreciation():
    assert a_year().ebit == pytest.approx(230.0 - 40.0)


def test_net_debt_is_debt_minus_cash():
    assert a_year().net_debt == pytest.approx(200.0 - 150.0)
    # Net cash shows up as a negative net debt.
    assert a_year(cash=400.0).net_debt == pytest.approx(-200.0)


def test_free_cash_flow_is_operating_cash_flow_minus_capex():
    assert a_year().free_cash_flow == pytest.approx(164.0 - 100.0)


def test_free_cash_flow_is_unknown_when_capex_is_unknown():
    assert a_year(capex=None).free_cash_flow is None


def test_report_ok_only_when_no_fatal_check_failed():
    passing = CheckResult(name="a", passed=True, severity="fatal", message="fine")
    warning = CheckResult(name="b", passed=False, severity="warning", message="hmm")
    failing = CheckResult(name="c", passed=False, severity="fatal", message="bad")

    report = ValidationReport(ticker="FAKE", checked_on=dt.date(2026, 4, 1),
                              checks=[passing, warning])
    assert report.ok
    assert len(report.warnings()) == 1

    report = ValidationReport(ticker="FAKE", checked_on=dt.date(2026, 4, 1),
                              checks=[passing, warning, failing])
    assert not report.ok
    assert [c.name for c in report.failures()] == ["c"]
