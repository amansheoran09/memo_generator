"""
Command line for the data layer, so Step 2 can be checked without the web app.

    python -m src.cli load INFY
    python -m src.cli load INFY --offline     (use cached prices, no download)
    python -m src.cli load INFY --no-prices   (financials only)
    python -m src.cli load-all                (every company in companies.yaml)
    python -m src.cli validate INFY           (re-run the checks, no network)
    python -m src.cli show INFY               (print the cleaned table)
    python -m src.cli metrics INFY            (Step 3 ratios, from the cache)
    python -m src.cli metrics-all
    python -m src.cli sotp LT                 (sum of the parts, from the cache)
    python -m src.cli sotp LT --live-prices --show-unreconciled
    python -m src.cli score INFY              (Step 5 flags, scorecard, verdict)
    python -m src.cli score-all [--details]   (the verdict table for all ten)
    python -m src.cli facts INFY              (Step 6 facts file, facts.json)

Add --data-dir to any of them to read from a folder other than ./data

Exit code is 1 if a fatal validation check failed, so this can be used in a
script.
"""

import argparse
import json
import pathlib
import sys

from src import config, fetch, metrics, valuation
from src.clean import validate_financials
from src.schema import DataFileError, DataValidationError


# Prints the cleaned table as a small text table: one line per financial year.
def print_table(table):
    print(f"\n{table.company_name} ({table.ticker})  -  all figures Rs crore")
    print(f"source: {table.source_file} (downloaded {table.downloaded_on})")
    header = (f"{'Year':<6}{'Revenue':>12}{'EBITDA':>12}{'Net profit':>12}"
              f"{'Equity':>12}{'Debt':>10}{'Cash':>10}{'OCF':>12}{'Capex':>10}"
              f"{'Shares(cr)':>12}")
    print(header)
    print("-" * len(header))
    for row in table.years:
        capex = "n/a" if row.capex is None else f"{row.capex:,.0f}"
        print(f"{row.label:<6}{row.revenue:>12,.0f}{row.ebitda:>12,.0f}"
              f"{row.net_profit:>12,.0f}{row.total_equity:>12,.0f}"
              f"{row.total_debt:>10,.0f}{row.cash:>10,.0f}"
              f"{row.operating_cash_flow:>12,.0f}{capex:>10}"
              f"{row.shares_outstanding:>12,.2f}")
    for note in table.notes:
        print(f"note: {note}")


# Prints the price snapshot that goes into the memo header, and says so if the
# newest price we have is older than the limit in assumptions.yaml.
def print_price(snapshot, assumptions):
    if snapshot is None:
        return
    line = (f"\nprice {snapshot.close:,.2f} on {snapshot.as_of} "
            f"| market cap Rs {snapshot.market_cap_cr:,.0f} cr")
    if snapshot.week52_low is not None and snapshot.week52_high is not None:
        line += f" | 52w {snapshot.week52_low:,.0f}-{snapshot.week52_high:,.0f}"
    print(line)
    print(f"source: {snapshot.source}")
    if fetch.price_is_stale(snapshot, assumptions):
        print(f"warning: that price is more than "
              f"{assumptions['price']['max_staleness_days']} days old.")


# Runs the whole data layer for one ticker and prints the result.
# Returns True if the data passed every fatal check.
def do_load(ticker, offline=False, with_prices=True, data_dir=None):
    print(f"\n=== {ticker.upper()} ===")
    try:
        data = fetch.load_company(ticker, data_dir=data_dir, offline=offline,
                                  with_prices=with_prices, raise_on_fail=False)
    except DataFileError as error:
        print(f"CANNOT LOAD: {error}")
        if with_prices:
            print("tip: add --no-prices to check the financials on their own.")
        return False

    print_table(data.financials)
    print_price(data.price, config.load_assumptions())
    print("\nvalidation:")
    print(data.validation.summary())
    print(f"cached in: {data.cache_dir}")

    if not data.validation.ok:
        print("\nNO MEMO: fix the data above first.")
    return data.validation.ok


# Gathers what the beta regression needs: the company's own price history and
# the index's, both from the cache in offline mode. Returns None if either is
# unavailable, and the metrics engine then reports beta as not computed rather
# than guessing one.
def beta_inputs(ticker, assumptions, data_dir=None, offline=True):
    settings = assumptions["valuation"]["beta"]
    years = settings["window_years"]
    try:
        company, company_source = fetch.load_price_history(
            ticker, config.yahoo_symbol(ticker), years, data_dir, offline)
        index, index_source = fetch.load_index_history(
            settings["index_symbol"], years, data_dir, offline)
    except Exception as error:
        print(f"note: beta not computed ({error})")
        return None

    return {
        "company_prices": company,
        "index_prices": index,
        "settings": settings,
        "period": f"{years}y {settings['frequency']} returns",
        "source": (f"{settings['frequency']} returns over {years} years against "
                   f"{settings['index_name']} ({settings['index_symbol']}); "
                   f"company prices via {company_source}, index via {index_source}"),
    }


# The per-year ratios the metrics table shows, in order.
PER_YEAR_KEYS = ["ebitda_margin", "net_margin", "roe", "roce", "debt_to_equity",
                 "interest_coverage", "net_debt", "cash_conversion",
                 "free_cash_flow", "debtor_days", "eps", "historical_pe"]


# Prints the metrics: growth first, then a year-by-year grid, then today's
# valuation. "n/m" means the ratio is not meaningful, and the reason is in
# metrics.csv.
def print_metrics(result):
    print(f"\n{result.company_name} ({result.ticker}) - metrics "
          f"computed {result.computed_on}")

    print("\ngrowth")
    for metric in result.metrics:
        if metric.key.endswith(("_cagr_3y", "_cagr_5y")) or metric.key == "revenue_growth_1y":
            print(f"  {metric.name:<26}{metric.period:<14}{metric.display:>10}")

    periods = [m.period for m in result.series("roe")]
    print("\nby year")
    print(f"  {'':<26}" + "".join(f"{p:>11}" for p in periods))
    for key in PER_YEAR_KEYS:
        series = result.series(key)
        if not series:
            continue
        by_period = {m.period: m.display for m in series}
        print(f"  {series[0].name:<26}"
              + "".join(f"{by_period.get(p, '-'):>11}" for p in periods))

    valuation = [result.get(k) for k in ("pe", "ev_ebitda", "pb", "dividend_yield")]
    valuation = [m for m in valuation if m is not None]
    if valuation:
        print(f"\nvaluation ({valuation[0].period})")
        for metric in valuation:
            print(f"  {metric.name:<26}{metric.display:>10}")

    for note in result.notes:
        print(f"note: {note}")


# Computes and caches the metrics for one company, then prints them.
def do_metrics(ticker, data_dir=None, offline=True):
    print(f"\n=== {ticker.upper()} ===")
    assumptions = config.load_assumptions()
    try:
        data = fetch.load_company(ticker, data_dir=data_dir, offline=offline,
                                  raise_on_fail=True)
    except DataFileError as error:
        print(f"CANNOT LOAD: {error}")
        return False
    except DataValidationError as error:
        print(f"NO METRICS: {error}")
        return False

    result = metrics.compute_all(
        data.financials, price=data.price,
        window=assumptions["data"]["window_years"],
        minority_threshold_share=assumptions["validation"]
        ["minority_interest_check"]["min_share_of_net_profit"],
        beta_inputs=beta_inputs(ticker, assumptions, data_dir, offline))
    print_metrics(result)

    folder = fetch.save_metrics(ticker, result, data_dir)
    print(f"\ncached in: {folder}")
    return True


# Prints the DCF, the peer comparison and the sensitivity grid.
def print_valuation(result):
    base = result.base()
    low, mid, high = result.fair_value_range()
    print(f"\n{result.company_name} ({result.ticker}) - valuation "
          f"{result.computed_on}")
    if result.current_price:
        print(f"price {result.current_price:,.2f}")
    print(f"fair value   bear {low:,.0f}   base {mid:,.0f}   bull {high:,.0f}")
    upside = result.upside_to_base()
    if upside is not None:
        print(f"upside to base case: {upside:+.1%}")
    print("\nwhat the price implies, against what the company has done")
    if result.implied_discount_rate:
        print(f"  cost of equity   market {result.implied_discount_rate:>7.1%}"
              f"   ours {result.base().discount_rate:>7.1%}"
              f"   (implied beta {result.implied_beta:.2f} vs {base.beta:.2f})")
    elif result.implied_rate_note:
        print(f"  cost of equity   {result.implied_rate_note}")
    if result.implied_average_growth is not None:
        print(f"  growth           market {result.implied_average_growth:>7.1%}"
              f" a year over 10 years, starting at "
              f"{result.implied_start_growth:.1%}")
        print(f"                   actual {result.historical_growth:>7.1%}"
              f" over {result.historical_growth_period}")
    elif result.implied_growth_note:
        print(f"  growth           {result.implied_growth_note}")
    for runway in result.runways:
        if runway.years is not None:
            detail = f"{runway.years:.1f} years needed at {runway.growth:.1%}"
            if runway.note:
                detail += f" - {runway.note}"
        else:
            detail = runway.note or "no answer"
        print(f"  runway           {runway.label}: {detail}")

    print(f"\nbase case DCF  ({base.beta_source})")
    if result.riskless_rate is not None:
        print(f"  riskless rate {result.riskless_rate:.2%} = bond yield less "
              "India's default spread; see rate_sources in valuation.json")
    print(f"  discount rate {base.discount_rate:.2%}   terminal growth "
          f"{base.terminal_growth:.2%}   RONIC {base.ronic:.1%}"
          f"   reinvestment {base.terminal_reinvestment_rate:.0%}")
    print(f"  FCF margin {base.fcf_margin:.1%}   EBIT margin "
          f"{base.ebit_margin:.1%}   tax {base.tax_rate:.1%}")
    header = (f"  {'yr':>3}{'stage':>10}{'growth':>8}{'revenue':>11}"
              f"{'NOPAT':>10}{'ROIC':>7}{'reinv':>7}{'FCF':>10}{'PV':>10}")
    print(header)
    for p in base.projections:
        revenue = "-" if p.revenue is None else f"{p.revenue:,.0f}"
        nopat = "-" if p.nopat is None else f"{p.nopat:,.0f}"
        roic = "-" if p.roic is None else f"{p.roic:.1%}"
        reinvest = "-" if p.reinvestment_rate is None else f"{p.reinvestment_rate:.0%}"
        print(f"  {p.year:>3}{p.stage:>10}{p.growth:>8.1%}{revenue:>11}"
              f"{nopat:>10}{roic:>7}{reinvest:>7}"
              f"{p.free_cash_flow:>10,.0f}{p.present_value:>10,.0f}")
    print(f"  PV explicit   {base.present_value_of_projections:>12,.0f}")
    print(f"  PV fade       {base.present_value_of_fade:>12,.0f}")
    print(f"  PV of terminal{base.present_value_of_terminal:>12,.0f}"
          f"   ({base.terminal_share:.0%} of value)")
    print(f"  enterprise    {base.enterprise_value:>12,.0f}")
    print(f"  less net debt {base.net_debt:>12,.0f}")
    print(f"  less minority {base.minority_interest:>12,.0f}")
    print(f"  equity value  {base.equity_value:>12,.0f}"
          f"  / {base.shares_outstanding:,.2f} cr shares"
          f"  = {base.fair_value_per_share:,.2f} a share")

    if result.peers:
        peers = result.peers
        print("\npeers")
        for peer in peers.peers:
            pe = "n/a" if peer.pe is None else f"{peer.pe:.1f}x"
            ev = "n/a" if peer.ev_ebitda is None else f"{peer.ev_ebitda:.1f}x"
            print(f"  {peer.ticker:<12}{peer.period:<7}P/E {pe:>8}"
                  f"   EV/EBITDA {ev:>8}")
        own_pe = "n/a" if peers.own_pe is None else f"{peers.own_pe:.1f}x"
        median = "n/a" if peers.median_pe is None else f"{peers.median_pe:.1f}x"
        own_avg = ("n/a" if peers.own_average_pe is None
                   else f"{peers.own_average_pe:.1f}x")
        print(f"  {'this company':<12}{'':<7}P/E {own_pe:>8}"
              f"   peer median {median}   own 5y average {own_avg}")
        if peers.implied_value_from_pe:
            print(f"  implied by peer P/E:       "
                  f"{peers.implied_value_from_pe:,.0f} a share")
        if peers.implied_value_from_ev_ebitda:
            print(f"  implied by peer EV/EBITDA: "
                  f"{peers.implied_value_from_ev_ebitda:,.0f} a share")
        for note in peers.notes:
            print(f"  note: {note}")

    if result.sensitivity:
        grid = result.sensitivity
        print("\nfair value per share by discount rate and terminal growth")
        print("  " + " " * 8 + "".join(f"{g:>9.1%}" for g in grid.terminal_growths))
        for rate, row in zip(grid.discount_rates, grid.values):
            cells = "".join("        -" if v is None else f"{v:>9,.0f}"
                            for v in row)
            print(f"  {rate:>7.1%}{cells}")

    for note in result.notes + base.notes:
        print(f"note: {note}")


# Values one company and caches the result.
def do_valuation(ticker, data_dir=None, offline=True, with_peers=True):
    print(f"\n=== {ticker.upper()} ===")
    assumptions = config.load_assumptions()
    try:
        data = fetch.load_company(ticker, data_dir=data_dir, offline=offline,
                                  raise_on_fail=True)
        result = metrics.compute_all(
            data.financials, price=data.price,
            window=assumptions["data"]["window_years"],
            minority_threshold_share=assumptions["validation"]
            ["minority_interest_check"]["min_share_of_net_profit"],
            beta_inputs=beta_inputs(ticker, assumptions, data_dir, offline))
        valued = valuation.value_company(
            data.financials, result, assumptions, price=data.price,
            data_dir=data_dir, offline=offline, with_peers=with_peers)
    except DataFileError as error:
        print(f"CANNOT VALUE: {error}")
        return False
    except DataValidationError as error:
        print(f"NO VALUATION: {error}")
        return False

    print_valuation(valued)
    # Save the metrics this valuation was built from as well, so metrics.json
    # and valuation.json can never be out of step with each other.
    fetch.save_metrics(ticker, result, data_dir)
    folder = fetch.save_valuation(ticker, valued, data_dir)
    print(f"\ncached in: {folder}")
    return True


# Prints a sum of the parts: the core DCF, each part, the reconciliation, and
# the combined value per share - or why it was withheld.
def print_sotp(result):
    base = result.core.get("base")
    print(f"\n{result.company_name} ({result.ticker}) - sum of the parts "
          f"{result.computed_on}")
    if result.current_price:
        print(f"price {result.current_price:,.2f}   shares "
              f"{result.shares_outstanding:,.2f} cr")

    if base is not None:
        print(f"\ncore business (standalone export, from EBIT; "
              f"{base.beta_source})")
        print(f"  discount rate {base.discount_rate:.2%}   terminal growth "
              f"{base.terminal_growth:.2%}   RONIC {base.ronic:.1%}")
        print(f"  EBIT margin {base.ebit_margin:.1%}   tax {base.tax_rate:.1%}"
              f"   current core ROIC {base.current_roic:.1%}")
        print(f"  {'yr':>3}{'stage':>10}{'growth':>8}{'revenue':>11}"
              f"{'NOPAT':>10}{'ROIC':>7}{'reinv':>7}{'FCF':>10}{'PV':>10}")
        for p in base.projections:
            revenue = "-" if p.revenue is None else f"{p.revenue:,.0f}"
            nopat = "-" if p.nopat is None else f"{p.nopat:,.0f}"
            roic = "-" if p.roic is None else f"{p.roic:.1%}"
            reinvest = ("-" if p.reinvestment_rate is None
                        else f"{p.reinvestment_rate:.0%}")
            print(f"  {p.year:>3}{p.stage:>10}{p.growth:>8.1%}{revenue:>11}"
                  f"{nopat:>10}{roic:>7}{reinvest:>7}"
                  f"{p.free_cash_flow:>10,.0f}{p.present_value:>10,.0f}")
        print(f"  PV explicit   {base.present_value_of_projections:>12,.0f}")
        print(f"  PV fade       {base.present_value_of_fade:>12,.0f}")
        print(f"  PV of terminal{base.present_value_of_terminal:>12,.0f}"
              f"   ({base.terminal_share:.0%} of value)")
        print(f"  enterprise    {base.enterprise_value:>12,.0f}")
        print(f"  less net debt {base.net_debt:>12,.0f}   (standalone debt - "
              "cash - treasury - assets held for sale; negative is net cash)")
        print(f"  core equity   {base.equity_value:>12,.0f}")
        for name, scenario in result.core.items():
            print(f"    {name:<5} core equity {scenario.equity_value:>10,.0f}"
                  f"  ({scenario.fair_value_per_share:,.0f} a share)")
        for note in result.core_notes + base.notes:
            print(f"  note: {note}")

    print("\nlisted stakes, at market")
    for part in result.listed_stakes:
        stake = "" if part.get("stake") is None else f" ({part['stake']:.2%})"
        print(f"  {part['name']:<26}{part['basis']:<38}"
              f"= {part['stake_value_cr']:>10,.0f}{stake}")
        print(f"  {'':<26}[{part['source']}]")
    print(f"  {'total, before discount':<64}{result.listed_stakes_gross_cr:>11,.0f}")

    split = result.investments
    print(f"\nstandalone investments {split.period}: Rs {split.total_cr:,.2f} cr")
    for key, label, value in (
            ("listed_subsidiaries_at_cost",
             "listed subsidiaries at cost (excluded)", split.listed_at_cost_cr),
            ("unlisted_subsidiaries_and_jvs",
             "unlisted subsidiaries and JVs (at book)", split.unlisted_at_book_cr),
            ("treasury", "treasury (as cash)", split.treasury_cr)):
        shown = "not yet split" if value is None else f"{value:,.2f}"
        print(f"  {label:<44}{shown:>14}")
        for item in split.components.get(key, []):
            print(f"      {item['name']:<40}{item['value']:>14,.2f}")
        if key in split.sources:
            print(f"      [{split.sources[key]}]")
    print(f"  {'unclassified, valued at zero':<44}{split.unclassified_cr:>14,.2f}")
    if result.held_for_sale_cr is not None:
        print(f"\n  {result.held_for_sale_label} (cash-like): "
              f"{result.held_for_sale_cr:,.2f}   [{result.held_for_sale_source}]")

    if result.excluded_from_core:
        print("\nkept out of the core")
        for line in result.excluded_from_core:
            print(f"  {line}")

    check = result.reconciliation
    mark = ("PASS" if check.passed
            else ("FAIL" if check.severity == "fatal" else "WARN"))
    print(f"\nrevenue reconciliation [{mark}]")
    print(f"  {check.message}")

    print("\nfair value per share")
    if result.per_share is None:
        print(f"  WITHHELD: {result.per_share_withheld_reason}")
        print("  (run with --show-unreconciled to see the figures anyway)")
    else:
        discounts = list(next(iter(result.per_share.values())).keys())
        print(f"  {'holding discount':<18}" + "".join(f"{d:>10}" for d in discounts)
              + "   (ASSUMPTION)")
        for name, row in result.per_share.items():
            print(f"  {name:<18}" + "".join(f"{v:>10,.0f}" for v in row.values()))
        headline = f"{result.holding_company_discount:.0%}"
        base_value = result.per_share.get("base", {}).get(headline)
        if base_value and result.current_price:
            print(f"  base case at the {headline} discount: {base_value:,.0f} "
                  f"against a price of {result.current_price:,.0f} "
                  f"({base_value / result.current_price - 1:+.1%})")
        cash = result.cash_basis_sensitivity
        if cash:
            print(f"  sensitivity: on OCF - capex ({cash['fcf_margin']:.1%} "
                  f"margin over {cash['clean_years']} years, against "
                  f"{cash['ebit_basis_year1_margin']:.1%} on EBIT) the base "
                  f"case would be {cash['per_share']:,.0f} a share")

    if result.known_gaps:
        print("\nknown gaps (printed in the memo)")
        for gap in result.known_gaps:
            print(f"  - {gap}")
    for note in result.notes:
        print(f"note: {note}")


# Values a parent with listed subsidiaries as the sum of its parts. Needs the
# consolidated export (for the price, beta and the reconciliation) and the
# standalone export in data/<TICKER>/standalone/. Returns False if either fails
# validation or the parts do not reconcile.
def do_sotp(ticker, data_dir=None, offline=True, include_unreconciled=False):
    from src import sotp

    print(f"\n=== {ticker.upper()} sum of the parts ===")
    assumptions = config.load_assumptions()
    try:
        data = fetch.load_company(ticker, data_dir=data_dir, offline=offline,
                                  raise_on_fail=True)
        metric_set = metrics.compute_all(
            data.financials, price=data.price,
            window=assumptions["data"]["window_years"],
            minority_threshold_share=assumptions["validation"]
            ["minority_interest_check"]["min_share_of_net_profit"],
            beta_inputs=beta_inputs(ticker, assumptions, data_dir, offline))
        standalone = fetch.load_financials(ticker, data_dir,
                                           subfolder="standalone")
    except (DataFileError, DataValidationError) as error:
        print(f"CANNOT VALUE: {error}")
        return False

    report = validate_financials(standalone, assumptions)
    print("\nstandalone validation:")
    print(report.summary())
    if not report.ok:
        print("\nNO SUM OF THE PARTS: the standalone export failed validation.")
        return False

    beta = metric_set.get("beta_adjusted")
    try:
        result = sotp.value_sum_of_the_parts(
            standalone, data.financials, assumptions, price=data.price,
            beta=beta.value if beta else None,
            beta_source=(f"beta of {beta.value:.2f} from {beta.period}, "
                         f"{beta.formula}" if beta and beta.value is not None
                         else None),
            data_dir=data_dir, offline=offline,
            include_unreconciled=include_unreconciled)
    except DataFileError as error:
        print(f"CANNOT VALUE: {error}")
        return False

    print_sotp(result)
    folder = fetch.save_sotp(ticker, result, data_dir)
    print(f"\ncached in: {folder}")
    return result.per_share is not None and result.per_share_withheld_reason is None


# For a company valued as a sum of the parts (L&T): the headline fair value -
# the SOTP base case at the headline holding discount, as upside to the price -
# and the core (standalone, ex-investments) metric set the quality, balance
# sheet and red-flag pillars are scored on.
# Returns (upside, source, core metric set, SumOfTheParts); upside is None with
# the reason in `source` when there is no usable SOTP, and all four are None
# for a company with no sum of the parts.
def sotp_upside(ticker, data, metric_set, assumptions, data_dir=None,
                offline=True):
    from src import sotp

    manual = config.manual_figures_for(ticker) or {}
    if "sum_of_the_parts" not in manual:
        return None, None, None, None
    try:
        standalone = fetch.load_financials(ticker, data_dir,
                                           subfolder="standalone")
        beta = metric_set.get("beta_adjusted")
        result = sotp.value_sum_of_the_parts(
            standalone, data.financials, assumptions, price=data.price,
            beta=beta.value if beta else None,
            beta_source=(f"beta of {beta.value:.2f} from {beta.period}"
                         if beta and beta.value is not None else None),
            data_dir=data_dir, offline=offline)
    except DataFileError as error:
        return None, f"sum of the parts unavailable: {error}", None, None
    core = sotp.core_metric_set(standalone, result, assumptions)
    if result.per_share is None or not data.price:
        return None, (f"sum of the parts withheld: "
                      f"{result.per_share_withheld_reason}"), core, result
    key = f"{result.holding_company_discount:.0%}"
    value = result.per_share["base"][key]
    return (value / data.price.close - 1.0,
            f"sum of the parts, base case at the {key} holding discount "
            f"(ASSUMPTION): {value:,.0f} a share", core, result)


# Step 7.1: renders results/<T>/memo.md into memo.html (with charts) and
# memo.pdf. A missing PDF engine is reported, not fatal: the HTML is kept.
def do_render(ticker, pdf=True):
    from src import render

    if not (config.PROJECT_ROOT / "results" / ticker / "memo.md").exists():
        print(f"{ticker}: no results/{ticker}/memo.md - run narrate and "
              f"python -m src.summary first")
        return False
    html_path, pdf_path, engine = render.render_company(ticker, pdf=pdf)
    shown = (f"{pdf_path.name} via {engine}" if pdf_path
             else f"no PDF ({engine})")
    print(f"{ticker:<12}{html_path.name}, {shown}")
    return True


# Prints one scorecard: flags, then each pillar with every item's band, then
# the verdict and the rule that produced it.
def print_scorecard(card):
    print(f"\n{card.company_name} ({card.ticker}) - scorecard {card.computed_on}")
    print("\nred flags")
    for flag in card.flags:
        mark = {"triggered": "TRIGGERED", "clear": "clear",
                "not_evaluated": "not evaluated"}[flag.status]
        print(f"  {flag.name:<24}{mark:<15}{flag.severity:<8}{flag.reason}")

    for pillar in card.pillars:
        score = "-" if pillar.score is None else f"{pillar.score:.1f}"
        weight = card.weights_used.get(pillar.key, 0.0)
        print(f"\n{pillar.name}: {score} / 10   (weight {weight:.0%})")
        for item in pillar.items:
            if item.score is None:
                item_score = "dropped"
            elif pillar.key == "red_flags":
                item_score = f"{item.score:+g}"      # a penalty, not a score
            else:
                item_score = f"{item.score:.1f}"
            print(f"  {item.name:<42}{item.display:>16}  {item_score:>8}  "
                  f"{item.basis}")
            for sub in item.sub_items:
                sub_score = "dropped" if sub.score is None else f"{sub.score:.1f}"
                print(f"    - {sub.name:<38}{sub.display:>16}  {sub_score:>8}  "
                      f"{sub.basis}")
        for note in pillar.notes:
            print(f"  note: {note}")

    overall = "-" if card.overall is None else f"{card.overall:.2f}"
    print(f"\noverall {overall} / 10   upside {card.upside:+.0%} "
          f"({card.upside_source})" if card.upside is not None
          else f"\noverall {overall} / 10")
    if card.pe_clean is not None:
        reported = ("n/m" if card.pe_reported is None
                    else f"{card.pe_reported:.1f}x")
        print(f"P/E excluding exceptional items {card.pe_clean:.1f}x "
              f"(reported {reported}); every P/E signal uses the first")
    if card.implied_growth is not None:
        print(f"growth implied by the P/E (value driver): "
              f"{card.implied_growth:.1%} a year")
    print(f"VERDICT: {card.verdict}   [{card.verdict_rule}]")
    print(f"  {card.verdict_reason}")
    for note in card.notes:
        print(f"note: {note}")


# A copy of the assumptions with the slider values in place; None leaves a
# value as configured.
def apply_overrides(assumptions, ticker, overrides=None):
    import copy

    result = copy.deepcopy(assumptions)
    settings = result["valuation"]
    for key, value in (overrides or {}).items():
        if value is None:
            continue
        if key == "discount_rate":
            settings.setdefault("discount_rate_overrides", {})[ticker.upper()] = value
        elif key in ("terminal_growth", "growth_cap"):
            settings[key] = value
        else:
            raise ValueError(f"unknown override: {key}")
    return result


# Runs Steps 2 to 5 for one company from the cache and returns everything
# they produce, as a dict: data, metrics, valuation, scorecard, sotp (or None),
# core (the core metric set, or None), assumptions. Raises DataFileError or
# DataValidationError when the company cannot be analysed.
# `overrides` (the app's sliders) replaces three valuation assumptions for this
# run only: discount_rate (this company), terminal_growth and growth_cap.
def analyse(ticker, data_dir=None, offline=True, overrides=None):
    from src import scorecard

    assumptions = apply_overrides(config.load_assumptions(), ticker, overrides)
    data = fetch.load_company(ticker, data_dir=data_dir, offline=offline,
                              raise_on_fail=True)
    metric_set = metrics.compute_all(
        data.financials, price=data.price,
        window=assumptions["data"]["window_years"],
        minority_threshold_share=assumptions["validation"]
        ["minority_interest_check"]["min_share_of_net_profit"],
        beta_inputs=beta_inputs(ticker, assumptions, data_dir, offline))
    valued = valuation.value_company(
        data.financials, metric_set, assumptions, price=data.price,
        data_dir=data_dir, offline=offline)

    abnormal = any(c.name == "growth_base_year_is_normal" and not c.passed
                   for c in data.validation.checks)
    upside, source, core, sotp_result = sotp_upside(
        ticker, data, metric_set, assumptions, data_dir, offline)
    if upside is None and source:
        print(f"note: {source}; the consolidated DCF is used instead")
    card = scorecard.build_scorecard(
        metric_set, valued, assumptions, abnormal_base=abnormal, upside=upside,
        upside_source=source, fundamentals=core,
        fundamentals_label=("the core (standalone, ex-investments) figures, not "
                            "consolidated" if core is not None else None))
    return {"data": data, "metrics": metric_set, "valuation": valued,
            "scorecard": card, "sotp": sotp_result, "core": core,
            "assumptions": assumptions}


# Scores one company (Step 5) from the cache and saves scorecard.json.
# Returns the scorecard, or None if the company could not be valued.
def do_score(ticker, data_dir=None, offline=True, quiet=False):
    if not quiet:
        print(f"\n=== {ticker.upper()} ===")
    try:
        card = analyse(ticker, data_dir, offline)["scorecard"]
    except (DataFileError, DataValidationError) as error:
        print(f"CANNOT SCORE {ticker}: {error}")
        return None
    if not quiet:
        print_scorecard(card)
    fetch.save_scorecard(ticker, card, data_dir)
    return card


# Builds and saves the Step 6 facts file for one company, and prints how many
# facts it holds and where it went. Returns the path, or None.
def do_facts(ticker, data_dir=None, offline=True):
    from src import facts

    print(f"\n=== {ticker.upper()} facts ===")
    try:
        bundle = analyse(ticker, data_dir, offline)
    except (DataFileError, DataValidationError) as error:
        print(f"CANNOT BUILD FACTS: {error}")
        return None
    sheet = facts.build_facts(bundle)
    path = fetch.save_facts(ticker, sheet, data_dir)
    locked = sheet["locked"]
    print(f"{len(sheet['numbers'])} numeric facts, {len(sheet['text'])} text "
          f"facts, {len(sheet['must_mention'])} high-severity flags to mention")
    print(f"locked: {locked['verdict']}, fair value {locked['fair_value_base']:,.0f}"
          f" against {locked['price']:,.2f}")
    print(f"saved: {path}")
    return path


# Loads ANTHROPIC_API_KEY from the project's .env file into the environment
# (python-dotenv; .env is git-ignored). A variable already set in the
# environment wins. Returns True when the key is present. The key itself is
# never read or printed here.
def load_api_key():
    import os
    from dotenv import load_dotenv
    load_dotenv(config.PROJECT_ROOT / ".env", override=False)
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


# Step 6: builds the facts file, writes each memo section with the AI, checks
# it, and saves memo.md, checks.json and log.jsonl in data/<TICKER>/narrative/.
#   answers_dir  read answers from files instead of the API (FileWriter)
#   dry_run      call no model: every section falls back to its template, and
#                the prompts are still logged
def do_narrate(ticker, data_dir=None, offline=True, answers_dir=None,
               dry_run=False):
    from src import narrative

    settings = config.load_narrative()
    if dry_run:
        writer = narrative.ScriptedWriter([])
        writer.name = "dry run (no model called)"
    elif answers_dir:
        writer = narrative.FileWriter(answers_dir)
    else:
        if settings["model"]["provider"] == "anthropic" and not load_api_key():
            print("CANNOT WRITE THE NARRATIVE: ANTHROPIC_API_KEY not found. "
                  "Put it in the project's .env file (ANTHROPIC_API_KEY=...), "
                  "which git ignores; never in code or config. Or use "
                  "--answers DIR to supply answers from files, or --dry-run.")
            return False
        writer = narrative.make_writer(settings)
    path = do_facts(ticker, data_dir, offline)
    if path is None:
        return False
    facts_doc = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    out = fetch.company_dir(ticker, data_dir) / "narrative"
    try:
        sections, summary = narrative.run(facts_doc, writer, out, settings)
    except narrative.FatalWriterError as error:
        print(f"\nSTOPPED: the model provider refused the request and a retry "
              f"would not help.\n  {error}\n"
              f"Nothing was overwritten: {out / 'memo.md'} is unchanged. The "
              f"failed call is in log.jsonl. Fix the key, billing or "
              f"permissions and run again, or use --answers DIR.")
        return False
    print(f"\nwriter: {writer.name}")
    print(f"{'section':<15}{'source':<10}{'attempts':>9}{'numbers':>9}"
          f"{'unverified':>12}")
    for row in summary:
        print(f"{row['section']:<15}{row['source']:<10}{row['attempts']:>9}"
              f"{row['numbers_checked']:>9}{row['unverified_numbers']:>12}")
        for n, problems in enumerate(row["problems_by_attempt"], start=1):
            for problem in problems:
                print(f"    attempt {n}: {problem}")
    print(f"saved: {out / 'memo.md'}")
    return all(r["unverified_numbers"] == 0 for r in summary)


# One line per company: each pillar's score, the overall, the verdict and why.
def print_score_summary(cards):
    keys = ["growth", "quality", "balance_sheet", "valuation", "red_flags"]
    heads = ["Growth", "Quality", "BalSh", "Value", "Flags"]
    print("\n=== verdicts ===")
    print(f"{'':<12}" + "".join(f"{h:>8}" for h in heads)
          + f"{'Overall':>9}{'Upside':>8}{'g impl':>8}  Verdict")
    for ticker, card in cards.items():
        if card is None:
            print(f"{ticker:<12}could not be scored")
            continue
        cells = "".join(
            f"{'-' if card.pillar(k).score is None else f'{card.pillar(k).score:.1f}':>8}"
            for k in keys)
        upside = "-" if card.upside is None else f"{card.upside:+.0%}"
        implied = ("-" if card.implied_growth is None
                   else f"{card.implied_growth:.1%}")
        print(f"{ticker:<12}{cells}{card.overall:>9.2f}{upside:>8}{implied:>8}  "
              f"{card.verdict}")
    print()
    for ticker, card in cards.items():
        if card is not None:
            print(f"{ticker}: {card.verdict} - {card.verdict_reason}")


# Re-runs the checks on the downloaded file, without touching the network.
def do_validate(ticker, data_dir=None):
    print(f"\n=== {ticker.upper()} ===")
    try:
        table = fetch.load_financials(ticker, data_dir=data_dir)
    except DataFileError as error:
        print(f"CANNOT LOAD: {error}")
        return False
    report = validate_financials(table, config.load_assumptions())
    print(report.summary())
    return report.ok


# Prints the cleaned table for a ticker, with no validation or prices.
def do_show(ticker, data_dir=None):
    try:
        print_table(fetch.load_financials(ticker, data_dir=data_dir))
        return True
    except DataFileError as error:
        print(f"CANNOT LOAD: {error}")
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(description="Investment memo data layer")
    sub = parser.add_subparsers(dest="command", required=True)

    # Every command can point at a different data folder; the default is the
    # project's own data/ directory.
    def add_data_dir(sub_parser):
        sub_parser.add_argument("--data-dir", default=None,
                                help="use this folder instead of ./data")

    load = sub.add_parser("load", help="parse, validate, price and cache one company")
    load.add_argument("ticker")
    load.add_argument("--offline", action="store_true",
                      help="use cached prices instead of downloading")
    load.add_argument("--no-prices", action="store_true",
                      help="skip prices altogether")
    add_data_dir(load)

    load_all = sub.add_parser("load-all", help="do the same for every company in config")
    load_all.add_argument("--offline", action="store_true")
    load_all.add_argument("--no-prices", action="store_true")
    add_data_dir(load_all)

    check = sub.add_parser("validate", help="re-run the checks on the download")
    check.add_argument("ticker")
    add_data_dir(check)

    show = sub.add_parser("show", help="print the cleaned table")
    show.add_argument("ticker")
    add_data_dir(show)

    metric_cmd = sub.add_parser("metrics", help="compute and cache the ratios")
    metric_cmd.add_argument("ticker")
    metric_cmd.add_argument("--live-prices", action="store_true",
                            help="download prices instead of using the cache")
    add_data_dir(metric_cmd)

    metrics_all = sub.add_parser("metrics-all",
                                 help="ratios for every company in config")
    metrics_all.add_argument("--live-prices", action="store_true")
    add_data_dir(metrics_all)

    value_cmd = sub.add_parser("value", help="DCF, peers and sensitivity")
    value_cmd.add_argument("ticker")
    value_cmd.add_argument("--live-prices", action="store_true")
    value_cmd.add_argument("--no-peers", action="store_true",
                           help="skip the peer comparison")
    add_data_dir(value_cmd)

    value_all = sub.add_parser("value-all",
                               help="value every company in config")
    value_all.add_argument("--live-prices", action="store_true")
    value_all.add_argument("--no-peers", action="store_true")
    add_data_dir(value_all)

    sotp_cmd = sub.add_parser(
        "sotp", help="sum of the parts: core DCF on the standalone export plus "
                     "the listed stakes")
    sotp_cmd.add_argument("ticker")
    sotp_cmd.add_argument("--live-prices", action="store_true",
                          help="download prices and subsidiary market caps")
    sotp_cmd.add_argument("--show-unreconciled", action="store_true",
                          help="print the combined value even when the parts "
                               "do not reconcile (labelled UNRECONCILED)")
    add_data_dir(sotp_cmd)

    score_cmd = sub.add_parser("score", help="red flags, scorecard and verdict")
    score_cmd.add_argument("ticker")
    score_cmd.add_argument("--live-prices", action="store_true")
    add_data_dir(score_cmd)

    score_all = sub.add_parser("score-all",
                               help="score every company and list the verdicts")
    score_all.add_argument("--live-prices", action="store_true")
    score_all.add_argument("--details", action="store_true",
                           help="print every scorecard in full, not just the table")
    add_data_dir(score_all)

    facts_cmd = sub.add_parser("facts", help="build the Step 6 facts file")
    facts_cmd.add_argument("ticker")
    facts_cmd.add_argument("--live-prices", action="store_true")
    add_data_dir(facts_cmd)

    narrate_cmd = sub.add_parser("narrate", help="Step 6: AI narrative with "
                                 "number, citation and verdict checks")
    narrate_cmd.add_argument("ticker")
    narrate_cmd.add_argument("--answers", default=None,
                             help="read answers from <dir>/<section>.<n>.txt "
                                  "instead of calling the API")
    narrate_cmd.add_argument("--dry-run", action="store_true",
                             help="call no model; log prompts, use templates")
    narrate_cmd.add_argument("--live-prices", action="store_true")
    add_data_dir(narrate_cmd)

    render_cmd = sub.add_parser("render", help="Step 7.1: results/<T>/memo.md "
                                "to memo.html with charts, and memo.pdf")
    render_cmd.add_argument("ticker")
    render_cmd.add_argument("--no-pdf", action="store_true")
    render_all = sub.add_parser("render-all", help="render every company in results/")
    render_all.add_argument("--no-pdf", action="store_true")

    args = parser.parse_args(argv)

    if args.command == "load":
        ok = do_load(args.ticker, args.offline, not args.no_prices, args.data_dir)
    elif args.command == "load-all":
        tickers = list(config.load_companies().keys())
        if not tickers:
            print("No companies in config/companies.yaml yet.")
            return 1
        results = {t: do_load(t, args.offline, not args.no_prices, args.data_dir)
                   for t in tickers}
        print("\n=== summary ===")
        for ticker, passed in results.items():
            print(f"{ticker:<12}{'OK' if passed else 'FAILED'}")
        ok = all(results.values())
    elif args.command == "validate":
        ok = do_validate(args.ticker, args.data_dir)
    elif args.command == "metrics":
        ok = do_metrics(args.ticker, args.data_dir, not args.live_prices)
    elif args.command == "metrics-all":
        tickers = list(config.load_companies().keys())
        results = {t: do_metrics(t, args.data_dir, not args.live_prices)
                   for t in tickers}
        print("\n=== summary ===")
        for ticker, passed in results.items():
            print(f"{ticker:<12}{'OK' if passed else 'FAILED'}")
        ok = all(results.values())
    elif args.command == "value":
        ok = do_valuation(args.ticker, args.data_dir, not args.live_prices,
                          not args.no_peers)
    elif args.command == "value-all":
        tickers = list(config.load_companies().keys())
        results = {t: do_valuation(t, args.data_dir, not args.live_prices,
                                   not args.no_peers)
                   for t in tickers}
        print("\n=== summary ===")
        for ticker, passed in results.items():
            print(f"{ticker:<12}{'OK' if passed else 'FAILED'}")
        ok = all(results.values())
    elif args.command == "sotp":
        ok = do_sotp(args.ticker, args.data_dir, not args.live_prices,
                     args.show_unreconciled)
    elif args.command == "facts":
        ok = do_facts(args.ticker, args.data_dir, not args.live_prices) is not None
    elif args.command == "narrate":
        ok = do_narrate(args.ticker, args.data_dir, not args.live_prices,
                        args.answers, args.dry_run)
    elif args.command in ("render", "render-all"):
        tickers = ([args.ticker] if args.command == "render" else
                   [t for t in config.load_companies()
                    if (config.PROJECT_ROOT / "results" / t / "memo.md").exists()])
        ok = all([do_render(t, not args.no_pdf) for t in tickers]) and bool(tickers)
    elif args.command == "score":
        ok = do_score(args.ticker, args.data_dir, not args.live_prices) is not None
    elif args.command == "score-all":
        tickers = list(config.load_companies().keys())
        cards = {t: do_score(t, args.data_dir, not args.live_prices,
                             quiet=not args.details)
                 for t in tickers}
        print_score_summary(cards)
        ok = all(card is not None for card in cards.values())
    else:
        ok = do_show(args.ticker, args.data_dir)

    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except DataValidationError as error:
        print(error)
        sys.exit(1)
