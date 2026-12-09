"""
Sum of the parts, for a group whose parent owns listed subsidiaries (L&T).

    equity value = core DCF equity       the parent's own business, valued from
                                         its STANDALONE export, starting at EBIT
                 + listed stakes         L&T's share of each subsidiary's market
                   x (1 - discount)      cap, less a holding company discount
                 + unlisted subsidiaries at the book value of L&T's investment
                   and JVs
    Treasury investments enter through the core's net debt, as cash.

Why each piece is built the way it is (the details are in NOTES.md):

  * The core starts from EBIT = EBITDA - Depreciation, so Other Income - which
    in the standalone accounts is mostly dividends from the very subsidiaries
    valued separately - never reaches its cash flows.
  * The core's return on capital excludes the standalone Investments row from
    capital: those stakes earn no EBIT, and counting them would make the core
    look as if it destroyed value merely by owning its subsidiaries.
  * The standalone Investments row is never netted off as cash wholesale. It
    is split three ways from the annual report, and any part not yet split is
    valued at zero, with the memo saying so.
  * Nothing is deducted for minority interest: the parent alone has none,
    listed subsidiaries enter as L&T's stake only, and unlisted ones at the
    book value of L&T's own investment.
  * The parts are checked against consolidated revenue, one-sided. Parts
    above the group mean a double count, and the combined figure is withheld.
    Parts below it are expected (unlisted subsidiaries, eliminations), and the
    shortfall is printed as not separately valued, never filled with a plug.
  * The core is taxed at the statutory rate: the parent's effective rate is
    depressed by relief on the subsidiary dividends the core excludes.
"""

import datetime as dt

from src import config, fetch, metrics, valuation
from src.clean import manual_figure
from src.metrics import growth_metric
from src.schema import (
    CheckResult,
    DataFileError,
    InvestmentsSplit,
    SumOfTheParts,
)

# How far the components of a split line may be from the line itself: the
# annual report prints both to two decimals, so anything beyond rounding is a
# typing error.
COMPONENT_ROUNDING_CR = 0.5

# The three lines of the investments split, in the order they are printed.
SPLIT_LINES = {
    "listed_subsidiaries_at_cost": "listed subsidiaries at cost",
    "unlisted_subsidiaries_and_jvs": "unlisted subsidiaries and JVs",
    "treasury": "treasury investments",
}


# ---------------------------------------------------------------------------
# The core's capital and return
# ---------------------------------------------------------------------------


# Capital employed by the parent's own business:
#     core capital employed = Equity + Debt - Investments
# The standalone Investments row is mostly the subsidiary stakes, held at cost.
# They earn no EBIT (their income is dividends, in Other Income, which the core
# leaves out), and they are valued separately - so they are not core capital.
def core_capital_employed(row):
    return row.total_equity + row.total_debt - (row.investments or 0.0)


# Core ROCE, in percent:
#     core ROCE = EBIT / core capital employed x 100
# None when core capital is zero or negative, where a return means nothing.
def core_roce(row):
    capital = core_capital_employed(row)
    if capital <= 0:
        return None
    return row.ebit / capital * 100.0


# Equity in the parent's own business, ex-investments:
#     core equity = Equity - Investments
# The same deduction as core capital employed, for the same reason.
def core_equity(row):
    return row.total_equity - (row.investments or 0.0)


# Core ROE, in percent:
#     core ROE = (EBIT - Interest) x (1 - tax rate) / average core equity x 100
# EBIT leaves out Other Income (dividends and treasury income), so the
# investments are out of the numerator as well as the denominator. Taxed at
# the statutory core rate. Averaged over opening and closing core equity when
# the earlier year is there, as the group ROE is. None when core equity is
# zero or negative.
def core_roe(row, previous, tax_rate):
    equity = core_equity(row)
    if previous is not None:
        equity = (core_equity(previous) + equity) / 2.0
    if equity <= 0:
        return None, equity
    return (row.ebit - row.interest) * (1 - tax_rate) / equity * 100.0, equity


# Core debt / equity, a multiple, on NET debt:
#     core D/E = (Debt - Cash - cash-like) / core equity
# Net rather than gross because core equity has had the treasury investments
# taken out with the rest of the Investments row; leaving the debt gross would
# count them against the company twice. Cash-like (treasury plus assets held
# for sale) is known only for the year the investments split was read from the
# annual report; earlier years net off cash alone, which is conservative.
# Negative means net cash.
def core_debt_to_equity(row, cash_like=0.0):
    equity = core_equity(row)
    net = row.total_debt - row.cash - cash_like
    if equity <= 0:
        return None, net, equity
    return net / equity, net, equity


# The metric set that L&T's quality, balance sheet and red-flag pillars read:
# every Step 3 ratio computed on the standalone export, with ROE, ROCE and
# debt / equity replaced by their core (ex-investments) versions above. The
# consolidated figures carry L&T Finance's lending book - its borrowings and
# its low return on a large balance sheet - which the sum of the parts already
# values at market, so scoring them would count it twice.
#
# `result` is the SumOfTheParts, for the cash-like items of the latest year.
def core_metric_set(standalone, result, assumptions):
    window = assumptions["data"]["window_years"]
    tax = assumptions["valuation"]["sum_of_the_parts"]["core_tax_rate"]
    base = metrics.compute_all(
        standalone, price=None, window=window,
        minority_threshold_share=assumptions["validation"]
        ["minority_interest_check"]["min_share_of_net_profit"])

    latest_label = standalone.latest().label
    cash_like = ((result.investments.treasury_cr or 0.0)
                 + (result.held_for_sale_cr or 0.0))
    source = f"{standalone.source_file} (standalone)"
    replaced = []
    for row in standalone.last_n(window):
        index = standalone.years.index(row)
        previous = standalone.years[index - 1] if index > 0 else None

        value, capital = core_roce(row), core_capital_employed(row)
        replaced.append(metrics.metric(
            "roce", "Core ROCE", value, "%", row.label,
            "EBIT / (Equity + Debt - Investments) x 100, standalone",
            {"ebit": round(row.ebit, 2), "total_equity": row.total_equity,
             "total_debt": row.total_debt, "investments": row.investments,
             "core_capital_employed": round(capital, 2)}, source))

        value, equity = core_roe(row, previous, tax)
        replaced.append(metrics.metric(
            "roe", "Core ROE", value, "%", row.label,
            "(EBIT - Interest) x (1 - statutory tax) / average (Equity - "
            "Investments) x 100, standalone",
            {"ebit": round(row.ebit, 2), "interest": row.interest,
             "tax_rate": tax, "average_core_equity": round(equity, 2)},
            source,
            note=None if value is not None else "n/m: core equity is not positive"))

        here = cash_like if row.label == latest_label else 0.0
        value, net, equity = core_debt_to_equity(row, here)
        replaced.append(metrics.metric(
            "debt_to_equity", "Core net debt / equity", value, "x", row.label,
            "(Debt - Cash - treasury and held for sale) / (Equity - "
            "Investments), standalone",
            {"total_debt": row.total_debt, "cash": row.cash,
             "cash_like": here, "core_net_debt": round(net, 2),
             "core_equity": round(equity, 2)},
            source,
            note=("treasury and held for sale netted off" if here else
                  "cash only: the investments split is known for "
                  f"{latest_label} only")))

    keep = [m for m in base.metrics
            if m.key not in ("roce", "roe", "debt_to_equity")]
    return base.model_copy(update={
        "metrics": keep + replaced,
        "notes": base.notes + [
            "Core (standalone, ex-investments) figures: ROE, ROCE and debt / "
            "equity exclude the Investments row; the subsidiaries are valued "
            "in the sum of the parts"],
    })


# ---------------------------------------------------------------------------
# The investments split
# ---------------------------------------------------------------------------


# Reads the three-way split of the parent's Investments row for its latest
# year, and works out what is left unclassified.
#
#     unclassified = Investments - (listed at cost + unlisted + treasury)
#
# Every figure supplied must carry a source. The parts supplied may not add up
# to more than the row (within `tolerance` of it), and when all three are
# supplied they must add up to it - otherwise the split is wrong and nothing
# is valued from it. Any line not supplied is valued at zero, and `gap_note`
# says so in the words the memo prints.
def split_investments(row, split_spec, tolerance):
    total = row.investments or 0.0
    spec = (split_spec or {}).get(row.label) or {}
    provisional = bool(spec.get("provisional", True))

    values, sources, components = {}, {}, {}
    for key, name in SPLIT_LINES.items():
        entry = spec.get(key) or {}
        value = entry.get("value")
        if value is None:
            values[key] = None
            continue
        source = entry.get("source")
        if not source:
            raise DataFileError(
                f"{row.label} investments split: '{key}' has a value but no "
                "source. Every hand-entered figure needs the document it came "
                "from.")
        if provisional or entry.get("provisional"):
            source = f"PROVISIONAL - {source}"
        values[key] = float(value)
        sources[key] = source

        # The items a line is made of, printed beneath it. They must add up
        # to the line, or one of the two was typed wrongly.
        parts = entry.get("components") or []
        if parts:
            added = sum(float(p["value"]) for p in parts)
            if abs(added - values[key]) > COMPONENT_ROUNDING_CR:
                raise DataFileError(
                    f"{row.label} investments split: the components of '{key}' "
                    f"add up to Rs {added:,.2f} cr, not the Rs "
                    f"{values[key]:,.2f} cr given for the line.")
            components[key] = [{"name": p["name"], "value": float(p["value"])}
                               for p in parts]

    classified = sum(v for v in values.values() if v is not None)
    allowed = tolerance * total
    if classified > total + allowed:
        raise DataFileError(
            f"{row.label} investments split adds up to Rs {classified:,.0f} cr, "
            f"more than the Rs {total:,.0f} cr Investments row. Check the "
            "figures against the annual report note.")
    if None not in values.values() and abs(classified - total) > allowed:
        raise DataFileError(
            f"{row.label} investments split adds up to Rs {classified:,.0f} cr "
            f"against an Investments row of Rs {total:,.0f} cr, more than "
            f"{tolerance:.0%} apart. All three lines are supplied, so they must "
            "account for the whole row.")

    unclassified = max(0.0, total - classified)
    notes = []
    if values["listed_subsidiaries_at_cost"] is not None:
        notes.append(f"Rs {values['listed_subsidiaries_at_cost']:,.0f} cr of "
                     "listed subsidiaries at cost excluded: they are valued at "
                     "market instead")

    # What the memo has to say about the parts valued at zero.
    unvalued = [SPLIT_LINES[k] for k in ("unlisted_subsidiaries_and_jvs",
                                         "treasury") if values[k] is None]
    gap_note = None
    if unvalued:
        gap_note = (f"{' and '.join(unvalued)} valued at zero pending "
                    "annual-report split")
        gap_note = gap_note[0].upper() + gap_note[1:]
        if unvalued == [SPLIT_LINES["unlisted_subsidiaries_and_jvs"],
                        SPLIT_LINES["treasury"]]:
            # The wording asked for, when nothing has been split yet.
            gap_note = ("Unlisted subsidiaries and treasury investments valued "
                        "at zero pending annual-report split")
        gap_note += (f" (Rs {unclassified:,.0f} cr of the Rs {total:,.0f} cr "
                     f"{row.label} Investments row is unclassified). This is a "
                     "known conservative gap: the fair value is understated by "
                     "whatever those parts are worth.")
    elif unclassified > allowed:
        gap_note = (f"Rs {unclassified:,.0f} cr of the {row.label} Investments "
                    "row is in none of the three split lines and is valued at "
                    "zero.")

    return InvestmentsSplit(
        period=row.label,
        total_cr=total,
        listed_at_cost_cr=values["listed_subsidiaries_at_cost"],
        unlisted_at_book_cr=values["unlisted_subsidiaries_and_jvs"],
        treasury_cr=values["treasury"],
        unclassified_cr=unclassified,
        provisional=provisional,
        sources=sources,
        components=components,
        gap_note=gap_note,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Reconciliation to the consolidated accounts
# ---------------------------------------------------------------------------


# One listed subsidiary's revenue for the given year, for the reconciliation.
# From its own Screener export in data/<TICKER>/raw/ when that is there and
# covers the same 12 months, otherwise from a `revenue` entry with a source in
# manual_figures.yaml. Returns (value, source) or (None, why not).
#
# Only the revenue row is read, not the full schema: L&T Finance is a lender,
# and its export may lack rows (receivables, expense lines) that the full
# parse requires, while its revenue is all the reconciliation needs.
def subsidiary_revenue(entry, label, period_end, data_dir=None, config_dir=None):
    ticker = entry["ticker"]
    try:
        years, path = fetch.load_revenue(ticker, data_dir, config_dir)
        row = years.get(label)
        if row is None:
            problem = f"its Screener export has no {label} revenue"
        elif row["period_end"] != period_end:
            problem = f"its {label} ended {row['period_end']}, not {period_end}"
        elif row["months"] is not None and row["months"] != 12:
            problem = f"its {label} covers {row['months']} months"
        else:
            return row["revenue"], f"Screener.in export '{path.name}', {label} revenue"
    except DataFileError as error:
        problem = str(error)

    value, source = manual_figure(entry, "revenue", label)
    if value is not None:
        return value, source
    return None, problem


# Checks the parts against the group, one-sided:
#     gap = (consolidated revenue - (standalone + listed subsidiaries' revenue))
#           / consolidated revenue
#   * gap below -max_above (parts exceed the group by more than that): FAIL,
#     because something is being counted twice;
#   * gap above zero (parts fall short): WARN. The shortfall is the revenue of
#     unlisted subsidiaries, net of intercompany eliminations - expected, and
#     printed in the memo as not separately valued;
#   * anything between: PASS.
# Also fatal when any subsidiary's revenue is missing or the two exports end
# in different years, because then the double count cannot be ruled out.
def check_revenue_reconciliation(standalone_row, consolidated_row, subsidiaries,
                                 max_above):
    name = "parts_reconcile_to_consolidated_revenue"
    label = standalone_row.label

    if (consolidated_row.label != label
            or consolidated_row.period_end != standalone_row.period_end):
        return CheckResult(
            name=name, passed=False, severity="fatal",
            message=(f"The standalone export ends at {label} "
                     f"({standalone_row.period_end}) and the consolidated one "
                     f"at {consolidated_row.label} "
                     f"({consolidated_row.period_end}): download both for the "
                     "same year."),
            details={"standalone": label, "consolidated": consolidated_row.label})

    missing = {n: why for n, value, why in subsidiaries if value is None}
    if missing:
        return CheckResult(
            name=name, passed=False, severity="fatal",
            message=(f"Cannot reconcile {label}: no revenue for "
                     + "; ".join(f"{n} ({why})" for n, why in missing.items())
                     + ". Put each subsidiary's Screener export in "
                     "data/<TICKER>/raw/, or enter its revenue with a source "
                     "under listed_subsidiaries in manual_figures.yaml."),
            details={"missing": missing})

    consolidated = consolidated_row.revenue
    parts = standalone_row.revenue + sum(v for _, v, _ in subsidiaries)
    gap = (consolidated - parts) / consolidated
    working = " + ".join([f"standalone {standalone_row.revenue:,.0f}"]
                         + [f"{n} {v:,.0f}" for n, v, _ in subsidiaries])
    message = (f"{label}: {working} = Rs {parts:,.0f} cr against consolidated "
               f"Rs {consolidated:,.0f} cr.")
    details = {"standalone": standalone_row.revenue,
               "subsidiaries": {n: v for n, v, _ in subsidiaries},
               "subsidiary_sources": {n: s for n, _, s in subsidiaries},
               "sum_of_parts": parts, "consolidated": consolidated,
               "gap_cr": consolidated - parts, "gap_share": gap,
               "max_parts_above_consolidated": max_above}

    if gap < -max_above:
        return CheckResult(
            name=name, passed=False, severity="fatal", details=details,
            message=(f"{message} The parts EXCEED the group by Rs "
                     f"{parts - consolidated:,.0f} cr ({-gap:.1%}), more than "
                     f"the {max_above:.0%} allowed: something is counted "
                     "twice, so the combined fair value is withheld."))
    if gap > 0:
        return CheckResult(
            name=name, passed=False, severity="warning", details=details,
            message=(f"{message} The parts fall short by Rs "
                     f"{consolidated - parts:,.0f} cr ({gap:.1%}): revenue of "
                     "unlisted subsidiaries and eliminations, not separately "
                     "valued."))
    return CheckResult(
        name=name, passed=True, severity="fatal", details=details,
        message=(f"{message} The parts exceed the group by {-gap:.1%}, within "
                 f"the {max_above:.0%} allowed for intercompany sales."))


# ---------------------------------------------------------------------------
# The core DCF
# ---------------------------------------------------------------------------


# Assets held for sale on the parent's balance sheet, counted as cash-like
# (expected sale proceeds) under their own label. Returns (value, label,
# source, open question). Value is None until it has been read from the
# balance sheet; the open question is then printed as a known gap.
def held_for_sale(spec, label):
    entry = (spec or {}).get(label) or {}
    value = entry.get("value")
    if value is not None and not entry.get("source"):
        raise DataFileError(f"{label} assets held for sale has a value but no "
                            "source.")
    source = entry.get("source")
    if source and entry.get("provisional"):
        source = f"PROVISIONAL - {source}"
    return (None if value is None else float(value),
            entry.get("label", "assets held for sale"), source,
            entry.get("open_question"))


# The standalone table as the core DCF sees it: the latest year carries the
# cash-like items netted off debt - the treasury part of the investments split
# and any assets held for sale - and a minority interest of zero, because a
# parent-company statement has none.
#
# Refuses a table that already carries `treasury_investments`: on the
# standalone export that mechanism would net the subsidiary stakes off as cash
# and count them twice.
def core_table(table, split, held_for_sale_cr=None, held_for_sale_source=None):
    for row in table.years:
        if row.treasury_investments is not None:
            raise DataFileError(
                f"{table.ticker} standalone {row.label} carries "
                "treasury_investments. Use standalone.investments_split in "
                "manual_figures.yaml instead: the standalone Investments row "
                "is mostly subsidiary stakes, which are valued separately.")

    latest = table.latest()
    sources = dict(latest.field_sources)
    sources["minority_interest"] = ("standalone (parent-company) statement: "
                                    "there is no minority interest at this level")
    cash_like = [v for v in (split.treasury_cr, held_for_sale_cr) if v is not None]
    named = []
    if split.treasury_cr is not None:
        named.append(f"treasury: {split.sources['treasury']}")
    if held_for_sale_cr is not None:
        named.append(f"assets held for sale: {held_for_sale_source}")
    if named:
        sources["treasury_investments"] = "; ".join(named)
    updated = latest.model_copy(update={
        "minority_interest": 0.0,
        "treasury_investments": sum(cash_like) if cash_like else None,
        "field_sources": sources,
    })
    return table.model_copy(update={"years": table.years[:-1] + [updated]})


# Everything the core DCF projects from, all measured on the standalone export:
#   start growth   its own 5-year revenue CAGR
#   EBIT margin    5-year average of (EBITDA - Depreciation) / Revenue,
#                  so Other Income is left out
#   tax rate       the statutory rate from config
#   current ROIC   latest core ROCE; RONIC its 5-year average, capped
# The cash-flow margin the other companies use is returned for the one-line
# sensitivity but not used in the base: the export cannot show whether
# operating cash flow includes dividends and interest received.
def core_drivers(table, assumptions, beta=None, beta_source=None, sector=None,
                 config_dir=None):
    settings = assumptions["valuation"]
    sotp_settings = settings["sum_of_the_parts"]
    window = assumptions["data"]["window_years"]
    capex_limit = assumptions["validation"]["capex_check"]["max_capex_to_depreciation"]
    notes = []

    cagr = growth_metric(table, f"revenue_cagr_{window}y",
                         f"Standalone revenue CAGR {window}y",
                         lambda row: row.revenue, window)
    if cagr.value is None:
        raise DataFileError(f"{table.ticker} standalone: no usable revenue "
                            f"CAGR ({cagr.note})")
    start_growth = cagr.value / 100.0

    industry = settings["industry_growth"]
    sector = sector or config.company_info(table.ticker, config_dir).get("sector")
    fade_to = industry.get(sector, industry["default"])

    ebit_margin = valuation.average_ebit_margin(table, window)
    if ebit_margin is None:
        raise DataFileError(f"{table.ticker} standalone: no EBIT margin history.")

    # The statutory rate, not the parent's effective rate: that is depressed
    # by tax relief on subsidiary dividends, which the core leaves out.
    tax_rate = sotp_settings["core_tax_rate"]
    effective, _ = valuation.effective_tax_rate(table, settings, window)
    tax_note = (f"Core tax rate {tax_rate:.2%}: "
                f"{sotp_settings['core_tax_rate_source']}. The parent's "
                f"{window}-year effective rate of {effective:.1%} is not used")
    if sotp_settings.get("core_tax_rate_to_confirm"):
        tax_note += f". TO CONFIRM: {sotp_settings['core_tax_rate_to_confirm']}"
    notes.append(tax_note)

    history = [core_roce(row) for row in table.last_n(window)]
    history = [value for value in history if value is not None]
    ronic, ronic_source, ronic_note = valuation.ronic_from_history(
        table.ticker, history, settings, label="core ROCE")
    if ronic_note:
        notes.append(ronic_note)
    latest_roce = core_roce(table.latest())
    current_roic = latest_roce / 100.0 if latest_roce is not None else ronic

    cash_margin, cash_years, _ = valuation.average_fcf_margin(
        table, settings, capex_limit, window)

    notes.append(f"Core growth fades from {start_growth:.1%} (standalone "
                 f"{cagr.period} CAGR) to {fade_to:.1%} ({sector}), then to "
                 f"{settings['terminal_growth']:.1%}")
    notes.append(f"Core EBIT margin {ebit_margin:.1%} = 5-year average of "
                 "(EBITDA - Depreciation) / Revenue; Other Income, which holds "
                 "the subsidiary dividends, is left out")
    notes.append(f"Core return on capital {current_roic:.1%} (latest core ROCE "
                 f"= EBIT / (Equity + Debt - Investments)) fading to RONIC "
                 f"{ronic:.1%} ({ronic_source})")

    drivers = {
        "explicit_basis": "nopat",
        "fcf_margin": cash_margin,
        "ebit_margin": ebit_margin,
        "tax_rate": tax_rate,
        "start_growth": start_growth,
        "fade_to_growth": fade_to,
        "ronic": ronic,
        "ronic_source": ronic_source,
        "current_roic": current_roic,
        "beta": beta,
        "beta_source": beta_source,
    }
    return drivers, notes, (cash_margin, cash_years)


# ---------------------------------------------------------------------------
# Putting it together
# ---------------------------------------------------------------------------


# One combined fair value per share:
#     (core equity + listed stakes x (1 - discount) + unlisted at book) / shares
def combined_per_share(core_equity, listed_gross, discount, unlisted_book, shares):
    return (core_equity + listed_gross * (1 - discount) + unlisted_book) / shares


# The plain-English line for each business kept out of the core.
def excluded_lines(entries):
    lines, gaps = [], []
    for entry in entries or []:
        prefix = "PROVISIONAL - " if entry.get("provisional") else ""
        head = f"{prefix}{entry['name']} ({entry.get('reason', 'no reason given')})"
        if entry.get("basis"):
            line = f"{head}: excluded from core cash flows - {entry['basis']}"
            if entry.get("source"):
                line += f" [{entry['source']}]"
            lines.append(line)
        else:
            lines.append(f"{head}: how it is kept out of the core is not "
                         "recorded, so its exclusion is unconfirmed")
            gaps.append(f"{entry['name']}: exclusion from the core is "
                        "unconfirmed")
    return lines, gaps


# Values the group as the sum of its parts. `standalone` and `consolidated`
# are the two validated tables; `price` is the consolidated price snapshot;
# `beta`/`beta_source` come from the consolidated metrics (it is one share).
#
# The combined per-share figure is withheld - None, with the reason - when the
# revenue reconciliation fails or a listed stake could not be valued, unless
# `include_unreconciled` asks for it anyway, in which case it is labelled.
def value_sum_of_the_parts(standalone, consolidated, assumptions, price=None,
                           beta=None, beta_source=None, manual=None,
                           data_dir=None, config_dir=None, offline=True,
                           include_unreconciled=False, computed_on=None):
    ticker = standalone.ticker
    settings = assumptions["valuation"]
    sotp_settings = settings["sum_of_the_parts"]
    manual = (config.manual_figures_for(ticker, config_dir)
              if manual is None else manual)
    spec = manual.get("sum_of_the_parts") or {}
    standalone_manual = manual.get("standalone") or {}
    latest = standalone.latest()
    notes = []

    # 1. What the parent's Investments row is worth, line by line.
    split = split_investments(latest,
                              standalone_manual.get("investments_split"),
                              sotp_settings["investments_split_tolerance"])
    known_gaps = [split.gap_note] if split.gap_note else []
    sale_value, sale_label, sale_source, sale_question = held_for_sale(
        standalone_manual.get("assets_held_for_sale"), latest.label)
    if sale_value is None and sale_question:
        known_gaps.append(sale_question)

    # 2. The core business.
    core = core_table(standalone, split, sale_value, sale_source)
    drivers, core_notes, (cash_margin, cash_years) = core_drivers(
        standalone, assumptions, beta, beta_source, config_dir=config_dir)
    scenarios = {name: valuation.run_dcf(core, name, settings, drivers)
                 for name in settings["scenarios"]}
    # The one-line sensitivity: the base case with the explicit stage on the
    # historical OCF - capex margin instead of EBIT, everything else unchanged.
    cash_basis = valuation.run_dcf(core, "base", settings,
                                   {**drivers, "explicit_basis": "fcf_margin"})

    excluded, exclusion_gaps = excluded_lines(
        standalone_manual.get("exclude_from_core"))
    known_gaps.extend(exclusion_gaps)

    # 3. The listed stakes, at market.
    subsidiaries = spec.get("listed_subsidiaries") or []
    parts, totals, stake_notes = valuation.listed_stakes_value(
        ticker, manual, data_dir, offline, discounts=(0.0,))
    notes.extend(stake_notes)
    gross = totals.get(0.0, 0.0)
    complete = bool(subsidiaries) and len(parts) == len(subsidiaries)

    # 4. Do the parts describe the group?
    revenues = []
    for entry in subsidiaries:
        value, source = subsidiary_revenue(entry, latest.label, latest.period_end,
                                           data_dir, config_dir)
        revenues.append((entry.get("name", entry["ticker"]), value, source))
    reconciliation = check_revenue_reconciliation(
        latest, consolidated.latest(), revenues,
        sotp_settings["max_parts_above_consolidated"])
    shortfall = reconciliation.details.get("gap_cr")
    if not reconciliation.passed and reconciliation.severity == "warning":
        known_gaps.append(
            f"Rs {shortfall:,.0f} cr ({reconciliation.details['gap_share']:.1%} "
            f"of {latest.label} consolidated revenue): revenue of unlisted "
            "subsidiaries and eliminations, not separately valued")

    # 5. The combined value, at each holding company discount.
    headline = float(spec.get("holding_company_discount", 0.0))
    discounts = sorted(set(sotp_settings["holding_discounts_shown"] + [headline]))
    unlisted = split.unlisted_at_book_cr or 0.0
    shares = latest.shares_outstanding

    withheld = []
    if not reconciliation.passed and reconciliation.severity == "fatal":
        withheld.append("the revenue reconciliation failed")
    if not complete:
        withheld.append("not every listed stake could be valued")

    per_share = None
    if not withheld or include_unreconciled:
        per_share = {
            name: {f"{d:.0%}": combined_per_share(result.equity_value, gross, d,
                                                  unlisted, shares)
                   for d in discounts}
            for name, result in scenarios.items()}
        if withheld:
            notes.append("UNRECONCILED - shown on request only, because "
                         + " and ".join(withheld))
    if spec.get("provisional"):
        known_gaps.append("Listed stakes are PROVISIONAL")
    # The discount is a judgement no document will confirm, so it is labelled
    # ASSUMPTION rather than PROVISIONAL: nothing is pending.
    if spec.get("holding_company_discount_is_assumption", True):
        shown = ", ".join(f"{d:.0%}" for d in discounts)
        known_gaps.append(
            f"ASSUMPTION: the {headline:.0%} holding company discount on the "
            f"listed stakes is a judgement, not a fact; the value is shown at "
            f"{shown} so its effect is visible")

    sensitivity = {
        "label": "explicit stage on the historical OCF - capex margin instead "
                 "of EBIT",
        "fcf_margin": cash_margin,
        "clean_years": cash_years,
        "ebit_basis_year1_margin": scenarios["base"].fcf_margin,
        "core_equity_cr": cash_basis.equity_value,
        "holding_discount": headline,
        "per_share": combined_per_share(cash_basis.equity_value, gross,
                                        headline, unlisted, shares),
    }

    return SumOfTheParts(
        ticker=ticker,
        company_name=standalone.company_name,
        computed_on=computed_on or dt.date.today(),
        current_price=price.close if price else None,
        shares_outstanding=shares,
        core=scenarios,
        core_notes=core_notes,
        cash_basis_sensitivity=sensitivity,
        listed_stakes=parts,
        listed_stakes_gross_cr=gross,
        listed_stakes_complete=complete,
        holding_company_discount=headline,
        holding_discounts_shown=discounts,
        investments=split,
        held_for_sale_cr=sale_value,
        held_for_sale_label=sale_label,
        held_for_sale_source=sale_source,
        excluded_from_core=excluded,
        reconciliation=reconciliation,
        per_share=per_share,
        per_share_withheld_reason=("; ".join(withheld) if withheld else None),
        known_gaps=known_gaps,
        notes=notes,
    )
