"""
Tests for the valuation engine (Step 4).

The DCF is checked against a present value worked out by hand, so the test
proves the arithmetic rather than restating it. The scenario deltas, the growth
fade, the terminal value guard, the sensitivity grid and the peer median all
have their own tests.
"""

import datetime as dt

import pytest

from src import metrics, valuation
from src.schema import DataFileError, PeerMultiple
from tests.test_metrics import FakeTable, a_price, a_year


# Valuation settings with round numbers, so expected answers can be worked out
# by hand: a 10% discount rate (risk free 10%, beta 0) and 5% terminal growth.
def settings(**changes):
    values = {
        # Bond yield 12% less a 2% default spread gives a 10% riskless rate,
        # so the round numbers below still hold.
        "government_bond_yield": 0.12,
        "government_bond_yield_source": "test",
        "government_bond_yield_as_of": "test",
        "country_default_spread": 0.02,
        "country_default_spread_source": "test",
        "country_default_spread_as_of": "test",
        "equity_risk_premium": 0.05,
        "equity_risk_premium_source": "test",
        "equity_risk_premium_as_of": "test",
        "default_beta": 0.0,
        "betas": {},
        "beta": {"window_years": 3, "frequency": "weekly",
                 "index_symbol": "^NSEI", "index_name": "Nifty 50",
                 "blume_weight": 0.67, "min_beta": 0.3, "max_beta": 2.5},
        "terminal_growth": 0.05,
        "min_spread_over_growth": 0.02,
        "ronic_cap": 0.25,
        "ronic_floor_spread": 0.005,
        "ronic_overrides": {},
        "tax_rate_min": 0.15,
        "tax_rate_max": 0.40,
        "tax_rate_fallback": 0.25,
        "projection_years": 5,
        "fade_years": 5,
        "growth_cap": 0.20,
        "growth_floor": -0.05,
        "industry_growth": {"it": 0.09, "default": 0.08},
        "min_clean_years_for_margin": 2,
        "max_fcf_margin": 0.40,
        "min_fcf_margin": -0.10,
        "flag_investments_above_market_cap_share": 0.10,
        "scenarios": {
            "bear": {"growth_delta": -0.03, "margin_delta": -0.02,
                     "discount_delta": 0.01},
            "base": {"growth_delta": 0.0, "margin_delta": 0.0,
                     "discount_delta": 0.0},
            "bull": {"growth_delta": 0.03, "margin_delta": 0.02,
                     "discount_delta": -0.01},
        },
        "sensitivity": {"discount_rate_steps": [-0.01, 0.0, 0.01],
                        "terminal_growth_steps": [-0.01, 0.0, 0.01]},
        "min_peers_for_median": 2,
        "implied_rate_bounds": [0.075, 0.600],
        "implied_growth_bounds": [-0.20, 0.60],
    }
    values.update(changes)
    return values


# The per-company drivers every scenario shares. Round numbers again: a 10%
# free cash flow margin, a 20% EBIT margin, 25% tax, and a return on capital
# of 20% both now and in perpetuity.
def drivers(**changes):
    values = {
        "fcf_margin": 0.10,
        "ebit_margin": 0.20,
        "tax_rate": 0.25,
        "start_growth": 0.0,
        "fade_to_growth": 0.0,
        "ronic": 0.20,
        "ronic_source": "test",
        "current_roic": 0.20,
        "beta": None,
        "beta_source": None,
    }
    values.update(changes)
    return values


# A flat company: revenue 1,000 every year, free cash flow 100, so the margin
# is 10%. No debt, no cash, 50 crore shares.
def a_flat_table(years=6, **changes):
    rows = []
    for i in range(years):
        rows.append(a_year(
            label=f"FY{21 + i}",
            period_end=dt.date(2021 + i, 3, 31),
            period_months=None if i == 0 else 12,
            revenue=1000.0, operating_cash_flow=160.0, capex=60.0,
            depreciation=50.0, total_debt=0.0, cash=0.0,
            shares_outstanding=50.0, **changes))
    return FakeTable(rows)


# ------------------------------------------------------------- discount rate


# A 8% bond yield less a 2% default spread gives a 6% riskless rate.
def rates_6_percent(**extra):
    return settings(government_bond_yield=0.08, country_default_spread=0.02,
                    equity_risk_premium=0.05, **extra)


def test_the_riskless_rate_strips_the_country_default_spread():
    # A rupee G-sec yield carries India's own default risk, and the India ERP
    # already includes the country risk premium. Leaving the spread in would
    # charge that risk twice.
    assert valuation.riskless_rate(
        settings(government_bond_yield=0.0730,
                 country_default_spread=0.0187)) == pytest.approx(0.0543)


def test_capm_discount_rate():
    # r = 6% + 1.2 x 5% = 12%
    rate, beta, source = valuation.capm_discount_rate(
        rates_6_percent(betas={"FAKE": 1.2}), "FAKE")
    assert rate == pytest.approx(0.12)
    assert beta == pytest.approx(1.2)
    assert "assumptions.yaml" in source


def test_capm_falls_back_to_the_default_beta_and_says_so():
    rate, beta, source = valuation.capm_discount_rate(
        rates_6_percent(default_beta=1.0), "FAKE")
    assert rate == pytest.approx(0.11)
    assert beta == pytest.approx(1.0)
    assert "default beta" in source


def test_a_computed_beta_is_used_when_no_override_is_set():
    rate, beta, source = valuation.capm_discount_rate(
        rates_6_percent(), "FAKE",
        drivers(beta=0.80, beta_source="beta of 0.80 from weekly returns"))
    assert rate == pytest.approx(0.10)
    assert beta == pytest.approx(0.80)
    assert "weekly returns" in source


def test_a_hand_set_beta_beats_a_computed_one():
    rate, beta, source = valuation.capm_discount_rate(
        rates_6_percent(betas={"FAKE": 1.30}), "FAKE", drivers(beta=0.80))
    assert beta == pytest.approx(1.30)
    assert "assumptions.yaml" in source


def test_the_implied_beta_uses_the_riskless_rate_not_the_bond_yield():
    # The implied beta is (implied rate - riskless) / ERP. Using the raw bond
    # yield would understate it by the default spread divided by the premium.
    table = a_flat_table()
    priced_at = valuation.run_dcf(table, "base", settings(), drivers(),
                                  rate_override=0.12).fair_value_per_share
    rate, beta, note = valuation.implied_discount_rate(
        table, settings(), drivers(), priced_at)
    # riskless is 12% - 2% = 10%, premium 5%, so 12% implies a beta of 0.4
    assert beta == pytest.approx((0.12 - 0.10) / 0.05, abs=0.01)


# ----------------------------------------------------------------- the fade


def test_growth_fades_in_a_straight_line():
    path = valuation.growth_path(0.20, 0.08, 5, cap=0.5, floor=-0.5)
    assert path[0] == pytest.approx(0.20)
    assert path[-1] == pytest.approx(0.08)
    assert path[2] == pytest.approx(0.14)          # halfway
    # Monotonic: no year grows faster than the one before.
    assert path == sorted(path, reverse=True)


def test_growth_is_held_inside_the_cap_and_floor():
    path = valuation.growth_path(0.60, 0.40, 5, cap=0.20, floor=-0.05)
    assert all(g <= 0.20 for g in path)
    path = valuation.growth_path(-0.30, -0.20, 5, cap=0.20, floor=-0.05)
    assert all(g >= -0.05 for g in path)


def test_a_fade_upwards_works_too():
    # A company growing more slowly than its industry fades up, not down.
    path = valuation.growth_path(0.02, 0.08, 5, cap=0.2, floor=-0.1)
    assert path[0] == pytest.approx(0.02)
    assert path[-1] == pytest.approx(0.08)


# ------------------------------------------------------------- the margin


def test_fcf_margin_is_the_average_over_the_window():
    table = a_flat_table()
    margin, used, notes = valuation.average_fcf_margin(table, settings(), 3.0, 5)
    # Free cash flow 160 - 60 = 100 on revenue of 1,000
    assert margin == pytest.approx(0.10)
    assert used == 5


def test_years_with_implausible_capex_are_left_out_of_the_margin():
    table = a_flat_table()
    # One year where the asset base jumped: capex 10x depreciation, derived.
    table.years[-1] = a_year(
        label="FY26", period_end=dt.date(2026, 3, 31), period_months=12,
        revenue=1000.0, operating_cash_flow=160.0, capex=500.0,
        depreciation=50.0, total_debt=0.0, cash=0.0, shares_outstanding=50.0,
        derived={"capex": "a formula"})

    margin, used, notes = valuation.average_fcf_margin(table, settings(), 3.0, 5)
    # The distorted year would have dragged the margin down to 2%.
    assert margin == pytest.approx(0.10)
    assert used == 4
    assert any("FY26" in note for note in notes)


def test_too_few_clean_years_falls_back_loudly():
    table = a_flat_table()
    for i in (-1, -2, -3, -4):
        table.years[i] = a_year(
            label=table.years[i].label, period_end=table.years[i].period_end,
            period_months=12, revenue=1000.0, operating_cash_flow=160.0,
            capex=500.0, depreciation=50.0, total_debt=0.0, cash=0.0,
            shares_outstanding=50.0, derived={"capex": "a formula"})

    margin, used, notes = valuation.average_fcf_margin(table, settings(), 3.0, 5)
    assert any("Treat the fair value as weak" in note for note in notes)


def test_no_usable_free_cash_flow_at_all_stops_the_dcf():
    table = a_flat_table()
    for row in table.years:
        row.capex = None
    with pytest.raises(DataFileError) as error:
        valuation.average_fcf_margin(table, settings(), 3.0, 5)
    assert "no DCF" in str(error.value)


# ------------------------------------------------- tax rate, RONIC, EBIT


def test_effective_tax_rate_is_the_average_over_the_window():
    table = a_flat_table()          # tax 30 on PBT 120 = 25% every year
    rate, note = valuation.effective_tax_rate(table, settings(), 5)
    assert rate == pytest.approx(0.25)
    assert note is None


def test_an_extreme_tax_rate_is_clamped_and_reported():
    table = a_flat_table()
    for row in table.years:
        row.tax = 6.0               # 5% of PBT, below the 15% floor
    rate, note = valuation.effective_tax_rate(table, settings(), 5)
    assert rate == pytest.approx(0.15)
    assert "clamped" in note


def test_loss_making_years_are_skipped_for_the_tax_rate():
    table = a_flat_table()
    for row in table.years:
        row.pbt = -100.0
    rate, note = valuation.effective_tax_rate(table, settings(), 5)
    assert rate == pytest.approx(0.25)          # the fallback
    assert "fallback" in note


def test_average_ebit_margin():
    # EBITDA 200 less depreciation 50 is EBIT of 150, on revenue of 1,000.
    assert valuation.average_ebit_margin(a_flat_table(), 5) == pytest.approx(0.15)


def test_ronic_is_the_average_roce_capped(monkeypatch):
    table = a_flat_table()
    metric_set = metrics.compute_all(table, price=a_price(), window=5)
    ronic, source, note = valuation.ronic_for("FAKE", metric_set, settings())

    history = [m.value for m in metric_set.series("roce") if m.value is not None]
    expected = min(sum(history) / len(history) / 100.0, 0.25)
    assert ronic == pytest.approx(expected)
    assert "average ROCE" in source


def test_a_high_roce_company_has_its_ronic_capped():
    table = a_flat_table()
    # Tiny capital base, so ROCE comes out far above the cap.
    for row in table.years:
        row.total_equity = 100.0
        row.total_debt = 0.0
    metric_set = metrics.compute_all(table, price=a_price(), window=5)
    ronic, source, note = valuation.ronic_for("FAKE", metric_set, settings())
    assert ronic == pytest.approx(0.25)
    assert "capped" in note


def test_a_ronic_override_wins():
    table = a_flat_table()
    metric_set = metrics.compute_all(table, price=a_price(), window=5)
    ronic, source, note = valuation.ronic_for(
        "FAKE", metric_set, settings(ronic_overrides={"FAKE": 0.18}))
    assert ronic == pytest.approx(0.18)
    assert "assumptions.yaml" in source


def test_terminal_growth_is_capped_by_ronic():
    # A company earning only 6% on new capital cannot grow at 5.5% without
    # reinvesting almost everything, so growth is capped just under RONIC.
    growth, notes = valuation.usable_terminal_growth(0.055, 0.12, 0.06,
                                                     settings())
    assert growth == pytest.approx(0.055)       # 5.5% < 6% - 0.5%, just fits

    growth, notes = valuation.usable_terminal_growth(0.055, 0.12, 0.05,
                                                     settings())
    assert growth == pytest.approx(0.045)       # capped at RONIC - 0.5%
    assert any("RONIC" in note for note in notes)


def test_terminal_growth_is_capped_by_the_discount_rate():
    growth, notes = valuation.usable_terminal_growth(0.055, 0.065, 0.20,
                                                     settings())
    assert growth == pytest.approx(0.045)       # r - 2%
    assert any("discount rate" in note for note in notes)


# ---------------------------------------------- the value driver formula


def test_value_driver_terminal_value():
    # NOPAT 100 next year, growing 5% for ever, earning 20% on new capital:
    # reinvest 5/20 = 25% of profit, leaving 75 of free cash flow, discounted
    # at 10% - 5% = 5% spread, so 75 / 0.05 = 1,500.
    value, reinvestment = valuation.terminal_value(100.0, 0.05, 0.10, 0.20)
    assert reinvestment == pytest.approx(0.25)
    assert value == pytest.approx(1500.0)


def test_growth_is_worth_nothing_when_ronic_equals_the_discount_rate():
    # The point of the value driver formula: a company earning exactly its cost
    # of capital on new investment gains nothing by growing. Its value is the
    # same whether it grows at 5% or stands still.
    growing, _ = valuation.terminal_value(100.0, 0.05, 0.10, 0.10)
    still, _ = valuation.terminal_value(100.0, 0.0, 0.10, 0.10)
    assert growing == pytest.approx(still)
    assert growing == pytest.approx(1000.0)     # 100 / 0.10


def test_growth_is_worth_more_when_ronic_is_higher():
    poor, _ = valuation.terminal_value(100.0, 0.05, 0.10, 0.12)
    good, _ = valuation.terminal_value(100.0, 0.05, 0.10, 0.30)
    assert good > poor


# ---------------------------------------------------------------- the DCF


def test_the_dcf_matches_the_formula_recomputed_independently():
    # The same model written out as a plain loop, with no model objects, so a
    # bookkeeping mistake in either implementation shows up as a difference.
    #
    # Flat company: revenue 1,000, no growth, 10% FCF margin, 20% EBIT margin,
    # 25% tax, r = 10%, terminal growth 5%, RONIC 20%, no debt, 50 cr shares.
    table = a_flat_table()
    result = valuation.run_dcf(table, "base", settings(), drivers())

    r, g, ronic = 0.10, 0.05, 0.20
    pv_explicit = sum(100.0 / (1 + r) ** t for t in range(1, 6))

    nopat = 1000.0 * 0.20 * (1 - 0.25)          # EBIT margin x (1 - tax)
    pv_fade = 0.0
    for step in range(1, 6):
        growth = g * step / 5                   # 0 -> 5% in five steps
        nopat = nopat * (1 + growth)
        free_cash_flow = nopat * (1 - growth / ronic)
        pv_fade += free_cash_flow / (1 + r) ** (5 + step)

    terminal = (nopat * (1 + g)) * (1 - g / ronic) / (r - g)
    pv_terminal = terminal / (1 + r) ** 10
    expected = (pv_explicit + pv_fade + pv_terminal) / 50.0

    assert result.present_value_of_projections == pytest.approx(pv_explicit, abs=0.01)
    assert result.present_value_of_fade == pytest.approx(pv_fade, abs=0.01)
    assert result.present_value_of_terminal == pytest.approx(pv_terminal, abs=0.01)
    assert result.fair_value_per_share == pytest.approx(expected, abs=0.001)


def test_the_two_stages_and_the_terminal_add_up():
    table = a_flat_table()
    result = valuation.run_dcf(table, "base", settings(), drivers())
    assert result.enterprise_value == pytest.approx(
        result.present_value_of_projections + result.present_value_of_fade
        + result.present_value_of_terminal)


def test_every_projected_year_is_kept_with_its_working():
    table = a_flat_table()
    result = valuation.run_dcf(table, "base", settings(), drivers())

    # Five explicit years then five fade years.
    assert len(result.projections) == 10
    explicit = [p for p in result.projections if p.stage == "explicit"]
    fade = [p for p in result.projections if p.stage == "fade"]
    assert len(explicit) == 5 and len(fade) == 5

    first = explicit[0]
    assert first.revenue == pytest.approx(1000.0)
    assert first.free_cash_flow == pytest.approx(100.0)
    assert first.discount_factor == pytest.approx(1 / 1.1)
    assert first.present_value == pytest.approx(100 / 1.1)

    # The fade stage charges growth for the capital it needs.
    for year in fade:
        assert year.reinvestment_rate == pytest.approx(year.growth / year.roic)
        assert year.free_cash_flow == pytest.approx(
            year.nopat * (1 - year.reinvestment_rate))
    # And ends at the long-run growth rate.
    assert fade[-1].growth == pytest.approx(result.terminal_growth)


def test_nopat_starts_from_ebit_margin_after_tax():
    table = a_flat_table()
    result = valuation.run_dcf(table, "base", settings(), drivers())
    first_fade = [p for p in result.projections if p.stage == "fade"][0]
    # 1,000 of revenue x 20% EBIT margin x 75% after tax = 150, grown 1%
    assert first_fade.nopat == pytest.approx(150.0 * 1.01)


def test_the_return_on_capital_fades_to_ronic():
    table = a_flat_table()
    result = valuation.run_dcf(table, "base", settings(),
                               drivers(current_roic=0.40, ronic=0.20))
    fade = [p for p in result.projections if p.stage == "fade"]
    # 40% fading to 20% in five equal steps
    assert fade[0].roic == pytest.approx(0.36)
    assert fade[-1].roic == pytest.approx(0.20)


def test_net_debt_and_minority_interest_are_deducted():
    # The projected cash flows belong to the whole business, so lenders and the
    # minorities in part-owned subsidiaries are paid before shareholders.
    table = a_flat_table()
    plain = valuation.run_dcf(table, "base", settings(), drivers())

    table.years[-1].total_debt = 200.0
    table.years[-1].cash = 50.0
    table.years[-1].minority_interest = 100.0
    result = valuation.run_dcf(table, "base", settings(), drivers())

    assert result.net_debt == pytest.approx(150.0)
    assert result.minority_interest == pytest.approx(100.0)
    assert result.equity_value == pytest.approx(
        plain.equity_value - 150.0 - 100.0, abs=0.01)


def test_treasury_investments_are_netted_off_debt():
    table = a_flat_table()
    table.years[-1].total_debt = 200.0
    table.years[-1].cash = 50.0
    table.years[-1].investments = 400.0
    # Unclassified: not counted, because the row mixes treasury with strategic.
    assert valuation.run_dcf(table, "base", settings(),
                             drivers()).net_debt == pytest.approx(150.0)

    # Once identified as treasury from the annual report, it is cash.
    table.years[-1].treasury_investments = 300.0
    assert valuation.run_dcf(table, "base", settings(),
                             drivers()).net_debt == pytest.approx(-150.0)


def test_missing_minority_interest_is_reported_on_the_dcf():
    table = a_flat_table()
    result = valuation.run_dcf(table, "base", settings(), drivers())
    assert any("minority interest" in note for note in result.notes)


def test_scenarios_move_the_answer_the_right_way():
    table = a_flat_table()
    results = {name: valuation.run_dcf(table, name, settings(),
                                       drivers(start_growth=0.05,
                                               fade_to_growth=0.05))
               for name in ("bear", "base", "bull")}

    # Bear: lower growth, lower margin, higher discount rate - so lower value.
    assert results["bear"].fair_value_per_share < results["base"].fair_value_per_share
    assert results["bull"].fair_value_per_share > results["base"].fair_value_per_share

    assert results["bear"].discount_rate == pytest.approx(0.11)
    assert results["bull"].discount_rate == pytest.approx(0.09)
    assert results["bear"].fcf_margin == pytest.approx(0.08)
    assert results["bull"].fcf_margin == pytest.approx(0.12)
    # The margin delta moves the EBIT margin too, so NOPAT moves with it.
    assert results["bear"].ebit_margin == pytest.approx(0.18)
    assert results["bull"].ebit_margin == pytest.approx(0.22)
    assert results["bear"].start_growth == pytest.approx(0.02)
    assert results["bull"].start_growth == pytest.approx(0.08)


def test_terminal_share_is_reported():
    table = a_flat_table()
    result = valuation.run_dcf(table, "base", settings(), drivers())
    assert 0.4 < result.terminal_share < 0.8
    assert result.terminal_share == pytest.approx(
        result.present_value_of_terminal / result.enterprise_value)


def test_a_long_final_year_is_annualised_before_projecting():
    table = a_flat_table()
    table.years[-1].period_months = 15
    table.years[-1].revenue = 1250.0            # 15 months at 1,000 a year

    result = valuation.run_dcf(table, "base", settings(), drivers())
    # The projection must start from 1,000, not 1,250.
    assert result.projections[0].revenue == pytest.approx(1000.0)
    assert any("annualised" in note for note in result.notes)


# -------------------------------------------------------- sensitivity grid


def test_sensitivity_grid_shape_and_direction():
    table = a_flat_table()
    grid = valuation.sensitivity_grid(table, settings(), drivers())

    assert grid.discount_rates == [pytest.approx(0.09), pytest.approx(0.10),
                                   pytest.approx(0.11)]
    assert len(grid.values) == 3
    assert all(len(row) == 3 for row in grid.values)

    middle = grid.values[1][1]                  # base rate, base growth
    # A lower discount rate is worth more; a higher one less.
    assert grid.values[0][1] > middle
    assert grid.values[2][1] < middle
    # Higher terminal growth is worth more.
    assert grid.values[1][2] > middle
    assert grid.values[1][0] < middle


def test_sensitivity_leaves_impossible_cells_empty():
    # Terminal growth of 6% against a discount rate of 7% breaks the 2%
    # minimum spread, so that cell has no answer rather than a wrong one.
    table = a_flat_table()
    grid = valuation.sensitivity_grid(
        table, settings(government_bond_yield=0.09,
                        country_default_spread=0.02,
                        sensitivity={"discount_rate_steps": [0.0],
                                     "terminal_growth_steps": [0.01]}),
        drivers())
    assert grid.values[0][0] is None


def test_one_point_on_the_discount_rate_moves_value_sensibly():
    # A sense check from the plan (Step 8): the answer should move by a
    # meaningful but not absurd amount.
    table = a_flat_table()
    grid = valuation.sensitivity_grid(table, settings(), drivers())
    base = grid.values[1][1]
    one_point_higher = grid.values[2][1]
    change = abs(one_point_higher / base - 1)
    assert 0.05 < change < 0.40, change


# --------------------------------------------------------- reverse DCF


def test_implied_discount_rate_recovers_the_rate_it_was_given():
    # Price the share at exactly the fair value a 12% discount rate produces,
    # then ask what rate the price implies. It must come back as 12%.
    table = a_flat_table()
    priced_at = valuation.run_dcf(table, "base", settings(), drivers(),
                                  rate_override=0.12).fair_value_per_share

    rate, beta, note = valuation.implied_discount_rate(
        table, settings(), drivers(), priced_at)

    assert rate == pytest.approx(0.12, abs=1e-4)
    assert note is None
    # risk free 10%, premium 5%, so 12% implies a beta of 0.4
    assert beta == pytest.approx(0.4, abs=0.01)


def test_implied_discount_rate_says_so_when_no_rate_explains_the_price():
    # A price far above anything the projection can justify.
    table = a_flat_table()
    rate, beta, note = valuation.implied_discount_rate(
        table, settings(), drivers(), price=100_000.0)
    assert rate is None
    assert "no discount rate explains the price" in note


def test_implied_discount_rate_without_a_price():
    table = a_flat_table()
    rate, beta, note = valuation.implied_discount_rate(
        table, settings(), drivers(), price=None)
    assert rate is None
    assert "no price" in note


def test_implied_growth_recovers_the_growth_it_was_given():
    # Price the share at the fair value an 8% starting growth produces, then
    # ask what growth the price implies.
    table = a_flat_table()
    priced_at = valuation.run_dcf(
        table, "base", settings(), drivers(),
        start_growth_override=0.08).fair_value_per_share

    start, average, note = valuation.implied_growth_rate(
        table, settings(), drivers(), priced_at)

    assert start == pytest.approx(0.08, abs=1e-4)
    assert note is None
    # The average across the ten projected years is lower, because growth fades.
    assert average is not None and average < start


def test_implied_years_of_growth_rises_with_the_price():
    # The question the other two cannot always answer: how long would the
    # company have to keep this up to be worth the price?
    table = a_flat_table()
    growing = drivers(start_growth=0.15, fade_to_growth=0.15)
    cheap = valuation.run_dcf(table, "base", settings(), growing,
                              explicit_path_override=[0.15] * 3)
    dear = valuation.run_dcf(table, "base", settings(), growing,
                             explicit_path_override=[0.15] * 12)

    years_cheap, _, _ = valuation.implied_years_of_growth(
        table, settings(), growing, cheap.fair_value_per_share)
    years_dear, _, _ = valuation.implied_years_of_growth(
        table, settings(), growing, dear.fair_value_per_share)

    assert years_cheap == pytest.approx(3.0, abs=0.3)
    assert years_dear == pytest.approx(12.0, abs=0.3)
    assert years_dear > years_cheap


def test_implied_years_is_zero_when_the_price_needs_no_growth_run():
    table = a_flat_table()
    growing = drivers(start_growth=0.15, fade_to_growth=0.15)
    years, note, ceiling = valuation.implied_years_of_growth(
        table, settings(), growing, price=1.0)
    assert years == pytest.approx(0.0)
    assert "without assuming" in note


def test_implied_years_reports_the_growth_cap_when_it_binds():
    table = a_flat_table()
    # A 30% historical rate, capped at 20% by config.
    fast = drivers(start_growth=0.30, fade_to_growth=0.30)
    reference = valuation.run_dcf(table, "base", settings(), fast,
                                  explicit_path_override=[0.20] * 6)
    years, note, ceiling = valuation.implied_years_of_growth(
        table, settings(), fast, reference.fair_value_per_share)
    assert years == pytest.approx(6.0, abs=0.3)
    assert "capped at 20.0%" in note


def test_implied_years_names_the_ceiling_when_growth_is_below_the_rate():
    # Growth of 0% against a 10% discount rate: each extra year is discounted
    # harder than it grows, so the value converges and no runway reaches a high
    # price. The ceiling is the useful output.
    table = a_flat_table()
    years, note, ceiling = valuation.implied_years_of_growth(
        table, settings(), drivers(), price=1_000_000.0, max_years=10)
    assert years is None
    assert ceiling is not None and ceiling < 1_000_000.0
    assert "converges to a ceiling" in note
    assert "not the length of the runway" in note


def test_implied_growth_says_so_when_no_growth_explains_the_price():
    table = a_flat_table()
    start, average, note = valuation.implied_growth_rate(
        table, settings(), drivers(), price=500_000.0)
    assert start is None
    assert "no growth rate in range" in note


# ------------------------------------------------------------------- peers


def a_peer(ticker, pe, ev_ebitda, period_end=dt.date(2026, 3, 31)):
    return PeerMultiple(ticker=ticker, company_name=ticker, period="FY26",
                        period_end=period_end, market_cap_cr=1000.0, pe=pe,
                        ev_ebitda=ev_ebitda, source="test")


def test_peer_median_and_implied_values(monkeypatch):
    table = a_flat_table()
    table.years[-1].net_profit = 100.0
    table.years[-1].ebitda = 200.0
    metric_set = metrics.compute_all(table, price=a_price(2000.0), window=5)

    # Three peers on P/E 18, 20, 30 - the median is 20.
    peers = {"A": a_peer("A", 18.0, 9.0), "B": a_peer("B", 20.0, 10.0),
             "C": a_peer("C", 30.0, 14.0)}
    monkeypatch.setattr(valuation.config, "peers_for",
                        lambda *a, **k: list(peers))
    monkeypatch.setattr(valuation, "load_peer",
                        lambda t, *a, **k: (peers[t], None))

    result = valuation.compare_with_peers(
        table, metric_set, {"valuation": settings(),
                            "price": {"history_years": 5}})

    assert result.median_pe == pytest.approx(20.0)
    assert result.median_ev_ebitda == pytest.approx(10.0)
    # Implied value = median P/E x EPS = 20 x (100 / 50) = 40
    assert result.implied_value_from_pe == pytest.approx(40.0)
    # EV/EBITDA: 10 x 200 = 2,000 of EV, no debt, so 2,000 / 50 = 40
    assert result.implied_value_from_ev_ebitda == pytest.approx(40.0)


def test_a_peer_group_that_is_too_small_gives_no_median(monkeypatch):
    table = a_flat_table()
    metric_set = metrics.compute_all(table, price=a_price(), window=5)
    monkeypatch.setattr(valuation.config, "peers_for", lambda *a, **k: ["A"])
    monkeypatch.setattr(valuation, "load_peer",
                        lambda t, *a, **k: (a_peer("A", 18.0, 9.0), None))

    result = valuation.compare_with_peers(
        table, metric_set, {"valuation": settings(),
                            "price": {"history_years": 5}})
    assert result.median_pe is None
    assert any("fewer than" in note for note in result.notes)


def test_peers_without_data_are_listed_not_hidden(monkeypatch):
    table = a_flat_table()
    metric_set = metrics.compute_all(table, price=a_price(), window=5)
    monkeypatch.setattr(valuation.config, "peers_for",
                        lambda *a, **k: ["A", "B"])
    monkeypatch.setattr(valuation, "load_peer",
                        lambda t, *a, **k: (None, "no Screener file"))

    result = valuation.compare_with_peers(
        table, metric_set, {"valuation": settings(),
                            "price": {"history_years": 5}})
    assert result.unavailable == {"A": "no Screener file", "B": "no Screener file"}
    assert result.median_pe is None
    assert any("no usable data" in note for note in result.notes)


def test_a_peer_with_a_distant_year_end_is_flagged(monkeypatch):
    table = a_flat_table()
    metric_set = metrics.compute_all(table, price=a_price(), window=5)
    # Siemens' situation: a September year end against a March one.
    peers = {"A": a_peer("A", 18.0, 9.0, dt.date(2025, 9, 30)),
             "B": a_peer("B", 20.0, 10.0)}
    monkeypatch.setattr(valuation.config, "peers_for",
                        lambda *a, **k: list(peers))
    monkeypatch.setattr(valuation, "load_peer",
                        lambda t, *a, **k: (peers[t], None))

    result = valuation.compare_with_peers(
        table, metric_set, {"valuation": settings(),
                            "price": {"history_years": 5}})
    assert any("year ends more than" in note for note in result.notes)


def test_premium_to_peer_median():
    comparison = valuation.PeerComparison(own_pe=30.0, median_pe=20.0)
    assert comparison.premium_to_peer_pe == pytest.approx(0.5)


# -------------------------------------------------------------- everything


def an_assumptions_dict(**changes):
    return {"valuation": settings(**changes), "data": {"window_years": 5},
            "validation": {"capex_check": {"max_capex_to_depreciation": 3.0}},
            "price": {"history_years": 5}}


def test_value_company_produces_a_range_and_an_upside():
    table = a_flat_table()
    price = a_price(market_cap=1500.0)
    metric_set = metrics.compute_all(table, price=price, window=5)

    result = valuation.value_company(table, metric_set, an_assumptions_dict(),
                                     price=price, sector="it", with_peers=False)

    low, base, high = result.fair_value_range()
    assert low < base < high
    assert result.base().fair_value_per_share == pytest.approx(base)
    assert result.current_price == pytest.approx(36.0)
    assert result.upside_to_base() == pytest.approx(base / 36.0 - 1)
    assert result.sensitivity is not None
    assert any("fades from" in note for note in result.notes)
    assert any("Return on new capital fades" in note for note in result.notes)


def test_value_company_reports_both_halves_of_the_reverse_dcf():
    table = a_flat_table()
    price = a_price(market_cap=1500.0)
    metric_set = metrics.compute_all(table, price=price, window=5)

    result = valuation.value_company(table, metric_set, an_assumptions_dict(),
                                     price=price, sector="it", with_peers=False)

    # One or the other must be answerable, and the historical figure is always
    # carried so the memo can print the pair.
    assert (result.implied_discount_rate is not None
            or result.implied_rate_note is not None)
    assert (result.implied_average_growth is not None
            or result.implied_growth_note is not None)
    assert result.historical_growth is not None
    assert result.historical_growth_period


def test_both_runway_paces_are_reported():
    # A company whose 5-year window is flattered by a depressed base year. The
    # memo shows the runway at both paces rather than picking one.
    table = a_flat_table(years=9)
    for index, row in enumerate(table.years):
        row.revenue = 1000.0 + 40.0 * index
    table.years[-6].revenue = 600.0               # the slump the window starts from

    price = a_price(market_cap=1500.0)
    metric_set = metrics.compute_all(table, price=price, window=5)
    result = valuation.value_company(table, metric_set, an_assumptions_dict(),
                                     price=price, sector="it", with_peers=False)

    assert len(result.runways) == 2
    recent, long_run = result.runways
    assert recent.label.startswith("recent pace (5y CAGR)")
    assert long_run.label.startswith("long-run pace (full-file CAGR)")
    # The window flatters, so the recent pace is the higher of the two.
    assert recent.growth > long_run.growth
    assert recent.growth == pytest.approx(
        metric_set.get("revenue_cagr_5y").value / 100.0, abs=1e-6)
    assert long_run.growth == pytest.approx(
        metric_set.get("revenue_cagr_full").value / 100.0, abs=1e-6)
    # Each pace either answers or names its ceiling.
    for runway in result.runways:
        assert runway.years is not None or runway.ceiling is not None


def test_large_unclassified_investments_are_flagged():
    table = a_flat_table()
    # Investments worth 40% of market cap, with no treasury split supplied.
    table.years[-1].investments = 600.0
    price = a_price(market_cap=1500.0)
    metric_set = metrics.compute_all(table, price=price, window=5)

    result = valuation.value_company(table, metric_set, an_assumptions_dict(),
                                     price=price, sector="it", with_peers=False)
    assert any("not split into treasury and strategic" in note
               for note in result.notes)


def test_small_unclassified_investments_are_not_flagged():
    table = a_flat_table()
    table.years[-1].investments = 50.0          # about 3% of market cap
    price = a_price(market_cap=1500.0)
    metric_set = metrics.compute_all(table, price=price, window=5)

    result = valuation.value_company(table, metric_set, an_assumptions_dict(),
                                     price=price, sector="it", with_peers=False)
    assert not any("not split into treasury" in note for note in result.notes)


def test_value_company_without_a_usable_cagr_stops():
    # One year of data: there is nothing to project growth from.
    table = FakeTable([a_year(label="FY26", period_end=dt.date(2026, 3, 31))])
    metric_set = metrics.compute_all(table, price=None, window=5)

    with pytest.raises(DataFileError) as error:
        valuation.value_company(table, metric_set, an_assumptions_dict(),
                                sector="it", with_peers=False)
    assert "project growth" in str(error.value)
