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
  * The parts must reconcile to consolidated revenue, or the combined figure
    is withheld: a sum of parts that misses a large piece of the group is not
    a valuation of the group.
"""

import datetime as dt

from src import config, fetch, valuation
from src.clean import manual_figure
from src.metrics import growth_metric
from src.schema import (
    CheckResult,
    DataFileError,
    InvestmentsSplit,
    SumOfTheParts,
)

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

    values, sources = {}, {}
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
def subsidiary_revenue(entry, label, period_end, data_dir=None, config_dir=None):
    ticker = entry["ticker"]
    try:
        table = fetch.load_financials(ticker, data_dir, config_dir)
        row = table.year(label)
        if row is None:
            problem = f"its Screener export has no {label}"
        elif row.period_end != period_end:
            problem = (f"its {label} ended {row.period_end}, not {period_end}")
        elif not row.is_full_year:
            problem = f"its {label} covers {row.months} months"
        else:
            return row.revenue, f"{table.source_file}, {label} revenue"
    except DataFileError as error:
        problem = str(error)

    value, source = manual_figure(entry, "revenue", label)
    if value is not None:
        return value, source
    return None, problem


# Checks that the parts describe the group:
#     gap = (consolidated revenue - (standalone + listed subsidiaries' revenue))
#           / consolidated revenue
# The gap is what the parts leave out - unlisted subsidiaries, less the
# intercompany sales consolidation removes. Fatal above `max_gap`, and fatal
# when any subsidiary's revenue is missing, because then nothing is known.
def check_revenue_reconciliation(standalone_row, consolidated_row, subsidiaries,
                                 max_gap):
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
               f"Rs {consolidated:,.0f} cr, a gap of Rs {consolidated - parts:,.0f}"
               f" cr ({gap:.1%}); the limit is {max_gap:.0%}.")
    passed = abs(gap) <= max_gap
    if not passed:
        message += (" The parts do not describe the group: what they leave out "
                    "(unlisted subsidiaries, net of intercompany eliminations) "
                    "is too large, so the combined fair value is withheld.")
    return CheckResult(
        name=name, passed=passed, severity="fatal", message=message,
        details={"standalone": standalone_row.revenue,
                 "subsidiaries": {n: v for n, v, _ in subsidiaries},
                 "subsidiary_sources": {n: s for n, _, s in subsidiaries},
                 "sum_of_parts": parts, "consolidated": consolidated,
                 "gap_cr": consolidated - parts, "gap_share": gap,
                 "max_gap": max_gap})


# ---------------------------------------------------------------------------
# The core DCF
# ---------------------------------------------------------------------------


# The standalone table as the core DCF sees it: the latest year carries the
# treasury part of the investments split (netted off debt as cash) and a
# minority interest of zero, because a parent-company statement has none.
#
# Refuses a table that already carries `treasury_investments`: on the
# standalone export that mechanism would net the subsidiary stakes off as cash
# and count them twice.
def core_table(table, split):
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
    if split.treasury_cr is not None:
        sources["treasury_investments"] = split.sources["treasury"]
    updated = latest.model_copy(update={
        "minority_interest": 0.0,
        "treasury_investments": split.treasury_cr,
        "field_sources": sources,
    })
    return table.model_copy(update={"years": table.years[:-1] + [updated]})


# Everything the core DCF projects from, all measured on the standalone export:
#   start growth   its own 5-year revenue CAGR
#   EBIT margin    5-year average of (EBITDA - Depreciation) / Revenue,
#                  so Other Income is left out
#   tax rate       5-year average effective rate, without exceptional years
#   current ROIC   latest core ROCE; RONIC its 5-year average, capped
# The cash-flow margin the other companies use is printed beside it as a
# cross-check but not used: the export cannot show whether operating cash flow
# includes dividends and interest received.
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

    tax_rate, tax_note = valuation.effective_tax_rate(
        table, settings, window,
        skip_exceptional_years=sotp_settings["core_tax_skips_exceptional_years"])
    if tax_note:
        notes.append(f"Core {tax_note}")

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
            lines.append(f"{head}: excluded from core cash flows - {entry['basis']}")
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

    # 2. The core business.
    core = core_table(standalone, split)
    drivers, core_notes, (cash_margin, cash_years) = core_drivers(
        standalone, assumptions, beta, beta_source, config_dir=config_dir)
    scenarios = {name: valuation.run_dcf(core, name, settings, drivers)
                 for name in settings["scenarios"]}
    base = scenarios.get("base")
    if base is not None:
        core_notes.append(
            f"Cross-check: the cash-based FCF margin over {cash_years} clean "
            f"years is {cash_margin:.1%}, against {base.fcf_margin:.1%} in the "
            "first projected year on the EBIT basis used here")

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
        sotp_settings["max_revenue_reconciliation_gap"])

    # 5. The combined value, at each holding company discount.
    headline = float(spec.get("holding_company_discount", 0.0))
    discounts = sorted(set(sotp_settings["holding_discounts_shown"] + [headline]))
    unlisted = split.unlisted_at_book_cr or 0.0
    shares = latest.shares_outstanding

    withheld = []
    if not reconciliation.passed:
        withheld.append("the parts do not reconcile to consolidated revenue")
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
        known_gaps.append(f"Stakes and the {headline:.0%} holding company "
                          "discount are PROVISIONAL")

    return SumOfTheParts(
        ticker=ticker,
        company_name=standalone.company_name,
        computed_on=computed_on or dt.date.today(),
        current_price=price.close if price else None,
        shares_outstanding=shares,
        core=scenarios,
        core_notes=core_notes,
        listed_stakes=parts,
        listed_stakes_gross_cr=gross,
        listed_stakes_complete=complete,
        holding_company_discount=headline,
        holding_discounts_shown=discounts,
        investments=split,
        excluded_from_core=excluded,
        reconciliation=reconciliation,
        per_share=per_share,
        per_share_withheld_reason=("; ".join(withheld) if withheld else None),
        known_gaps=known_gaps,
        notes=notes,
    )
