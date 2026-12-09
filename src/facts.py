"""
The facts file (Step 6.1): everything Steps 2 to 5 produced for one company,
merged into one JSON document in which every number has an id.

Step 6 hands this file, and nothing else, to the AI. Every number the narrative
may use must be a fact here, cited by its id in square brackets ([roe_fy26]);
the number checker compares the text against `numbers`, and the citation
checker against the ids.

Layout:
  locked      the header, verdict and fair value. Filled into the memo by code
              and never by the AI (the verdict lock, Step 6.5); they are also
              ordinary facts, so the narrative may cite them.
  facts       {id: {value, unit, label, period, source, formula, note}}
  numbers     {id: value} - the flat map the number checker reads
  text        facts that are words, not numbers: flag reasons, caveats,
              sources, the verdict reason
  must_mention  high-severity red flags, which every memo has to name

Units are what the memo prints. A ratio the engine holds as a fraction (an
upside of 0.14, a discount rate of 0.111) is stored here as a percentage
(14.0, 11.1), because the narrative will write "14%" and the number checker
compares the 14 it sees with the stored value. Every fact keeps the unit it is
in, so nothing is ambiguous.
"""

import datetime as dt
import pathlib
import re

from src import config


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# A fact id: lower case, letters, digits and underscores only.
def fact_id(*parts):
    raw = "_".join(str(p) for p in parts if p not in (None, ""))
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", raw.lower())).strip("_")


# A fraction as the percentage the memo prints: 0.1415 -> 14.15.
def pct(value):
    return None if value is None else value * 100.0


# Strips local file paths out of text before it goes in the facts file, which
# is sent to an outside AI service: the folder layout of this machine is
# neither a fact about the company nor anyone else's business. A path to a
# file keeps its file name ("TCS.xlsx"); a path to a folder becomes
# "<data folder>". Folder names can contain spaces, so the project and home
# folders are replaced first as whole strings; any other drive path left is
# cut at the first space.
def without_paths(message):
    if message is None:
        return None
    text = str(message)
    for root in sorted({str(PROJECT_ROOT), str(pathlib.Path.home())},
                       key=len, reverse=True):
        for spelling in (root, root.replace("\\", "/")):
            text = text.replace(spelling, "<root>")

    def short(match):
        path = match.group(0)
        tail = "." if path.endswith(".") else ""
        path = path.rstrip(".")
        name = re.split(r"[\\/]", path)[-1]
        if re.search(r"\.[A-Za-z0-9]{2,5}$", name):
            return name + tail
        return "<data folder>" + tail

    text = re.sub(r"<root>[^\s'\";]*", short, text)
    return re.sub(r"[A-Za-z]:[\\/][^\s'\";]*", short, text)


PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]


# Unit and label for one number a red-flag rule recorded. The rules keep their
# numbers in the metric's own unit, except the two that are fractions (a P/E
# premium, a rise in debt), which become percentages as everywhere else here.
# Returns (value, unit, label).
def flag_number(rule, key, value):
    words = key.replace("_", " ")
    if key in ("premium", "rise"):
        return value * 100.0, "%", words
    if rule == "profit_without_cash" and re.fullmatch(r"fy\d\d", key.lower()):
        return value, "x", f"cash conversion {key}"
    if key.endswith(("_sum",)):
        return value, "Rs cr", words
    if "debtor_days" in key or key == "rise_days":
        return value, "days", words
    if (key.startswith(("debt_to_equity", "interest_coverage", "own_pe",
                        "median_peer_pe")) or key == "pooled_conversion"):
        return value, "x", words
    # margins, ROE, ROCE, growth rates, thresholds and the discount rate are
    # already percentages in the rules' numbers
    return value, "%" if key != "decline_points" else "pts", words


class FactSheet:
    """Collects facts and refuses a duplicate id, which would let one citation
    point at two different numbers."""

    def __init__(self):
        self.facts = {}
        self.text = {}

    # Adds one numeric fact. A None value is skipped: a number the engine
    # could not compute is not a fact (its reason goes in as text instead).
    def add(self, id_, value, unit, label, period=None, source=None,
            formula=None, note=None):
        if id_ in self.facts or id_ in self.text:
            raise ValueError(f"duplicate fact id: {id_}")
        if value is None:
            if note:
                self.add_text(f"{id_}_nm", f"{label}: n/m - {note}")
            return
        entry = {"value": round(float(value), 6), "unit": unit, "label": label}
        for key, item in (("period", period), ("source", source),
                          ("formula", formula), ("note", note)):
            if item:
                entry[key] = without_paths(item)
        self.facts[id_] = entry

    # Adds one fact that is words.
    def add_text(self, id_, value):
        if id_ in self.facts or id_ in self.text:
            raise ValueError(f"duplicate fact id: {id_}")
        self.text[id_] = without_paths(value)


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


# The raw financials for each year of the window, Rs crore.
FINANCIAL_FIELDS = [
    ("revenue", "Revenue"), ("ebitda", "EBITDA"), ("net_profit", "Net profit"),
    ("operating_cash_flow", "Operating cash flow"), ("capex", "Capex"),
    ("total_equity", "Shareholders' equity"), ("total_debt", "Total debt"),
    ("cash", "Cash and bank"), ("investments", "Investments"),
    ("treasury_investments", "Treasury investments"),
    ("minority_interest", "Minority interest"),
    ("exceptional_items", "Exceptional items"),
]


def add_financials(sheet, table, window):
    for row in table.last_n(window):
        for field, label in FINANCIAL_FIELDS:
            value = getattr(row, field)
            if value is None:
                continue
            source = row.field_sources.get(field) or row.source
            sheet.add(fact_id(field, row.label), value, "Rs cr", label,
                      period=row.label, source=source)
        sheet.add(fact_id("shares_outstanding", row.label),
                  row.shares_outstanding, "cr shares", "Shares outstanding",
                  period=row.label, source=row.source)


# Every Step 3 metric. Per-year ones are <key>_<fy>; growth and today's
# multiples are <key> alone, with the period in the entry.
def add_metrics(sheet, metric_set):
    for m in metric_set.metrics:
        per_year = re.fullmatch(r"FY\d\d", m.period) is not None
        id_ = fact_id(m.key, m.period) if per_year else fact_id(m.key)
        sheet.add(id_, m.value, m.unit, m.name, period=m.period,
                  source=m.source, formula=m.formula, note=m.note)


def add_price(sheet, price):
    if price is None:
        return
    sheet.add("price", price.close, "Rs", "Share price", period=str(price.as_of),
              source=price.source)
    sheet.add("market_cap", price.market_cap_cr, "Rs cr", "Market cap",
              period=str(price.as_of), source=price.source)
    if price.week52_high is not None:
        sheet.add("week52_high", price.week52_high, "Rs", "52-week high",
                  source=price.source)
    if price.week52_low is not None:
        sheet.add("week52_low", price.week52_low, "Rs", "52-week low",
                  source=price.source)


# The DCF, its inputs, the reverse DCF and the peers.
def add_valuation(sheet, valued, settings):
    base = valued.base()
    source = "Step 4 DCF (valuation.json)"
    for name, result in valued.scenarios.items():
        sheet.add(fact_id("fair_value", name), result.fair_value_per_share, "Rs",
                  f"Fair value per share, {name} case", source=source)
    sheet.add("upside_base", pct(valued.upside_to_base()), "%",
              "Upside to base-case fair value", source=source,
              formula="Base fair value / price - 1")

    sheet.add("discount_rate", pct(base.discount_rate), "%",
              "Cost of equity (base case)", source=base.beta_source,
              formula="(bond yield - default spread) + beta x ERP")
    sheet.add("riskless_rate", pct(valued.riskless_rate), "%",
              "Riskless rupee rate", formula="bond yield - default spread")
    for key, label in (("government_bond_yield", "10-year G-sec yield"),
                       ("country_default_spread", "India default spread"),
                       ("equity_risk_premium", "Equity risk premium")):
        sheet.add(key, pct(settings[key]), "%", label,
                  period=settings.get(f"{key}_as_of"),
                  source=settings.get(f"{key}_source"),
                  note=settings.get(f"{key}_note"))
    sheet.add("terminal_growth", pct(base.terminal_growth), "%",
              "Terminal growth")
    sheet.add("dcf_start_growth", pct(base.start_growth), "%",
              "Revenue growth, first projected year")
    sheet.add("dcf_fade_to_growth", pct(base.fade_to_growth), "%",
              "Industry growth the projection fades to")
    sheet.add("fcf_margin", pct(base.fcf_margin), "%", "FCF margin (base)")
    sheet.add("ebit_margin", pct(base.ebit_margin), "%", "EBIT margin (base)")
    sheet.add("tax_rate", pct(base.tax_rate), "%", "Tax rate (base)")
    sheet.add("ronic", pct(base.ronic), "%", "Return on new invested capital",
              source=base.ronic_source)
    sheet.add("terminal_value_share", pct(base.terminal_share), "%",
              "Share of value in the terminal value")
    sheet.add("enterprise_value", base.enterprise_value, "Rs cr",
              "Enterprise value (base)")
    sheet.add("dcf_net_debt", base.net_debt, "Rs cr",
              "Net debt used in the DCF (negative = net cash)")
    sheet.add("equity_value", base.equity_value, "Rs cr", "Equity value (base)")

    # The reverse DCF
    sheet.add("implied_discount_rate", pct(valued.implied_discount_rate), "%",
              "Cost of equity implied by the price", note=valued.implied_rate_note)
    sheet.add("implied_beta", valued.implied_beta, "x",
              "Beta implied by the price")
    sheet.add("implied_growth_start", pct(valued.implied_start_growth), "%",
              "Starting growth implied by the price (DCF)",
              note=valued.implied_growth_note)
    sheet.add("implied_growth_average", pct(valued.implied_average_growth), "%",
              "10-year average growth implied by the price (DCF)")
    for runway in valued.runways:
        which = "recent" if runway.label.startswith("recent") else "long_run"
        sheet.add(fact_id("runway", which, "growth"), pct(runway.growth), "%",
                  f"Growth pace, {runway.label}")
        sheet.add(fact_id("runway", which, "years"), runway.years, "years",
                  f"Years of growth the price needs, {runway.label}",
                  note=runway.note)

    peers = valued.peers
    if peers is None:
        return
    for peer in peers.peers:
        sheet.add(fact_id("peer_pe", peer.ticker), peer.pe, "x",
                  f"{peer.company_name} P/E", period=peer.period,
                  source=peer.source, note=peer.note)
        sheet.add(fact_id("peer_ev_ebitda", peer.ticker), peer.ev_ebitda, "x",
                  f"{peer.company_name} EV/EBITDA", period=peer.period,
                  source=peer.source)
        sheet.add(fact_id("peer_roe", peer.ticker), peer.roe, "%",
                  f"{peer.company_name} ROE", period=peer.period)
        sheet.add(fact_id("peer_revenue_cagr_3y", peer.ticker),
                  peer.revenue_cagr_3y, "%",
                  f"{peer.company_name} revenue CAGR 3y", period=peer.period)
    sheet.add("peer_median_pe", peers.median_pe, "x", "Peer median P/E")
    sheet.add("peer_median_ev_ebitda", peers.median_ev_ebitda, "x",
              "Peer median EV/EBITDA")
    sheet.add("own_average_pe", peers.own_average_pe, "x",
              "Own 5-year average P/E, excluding exceptional items")
    sheet.add("premium_to_peer_pe", pct(peers.premium_to_peer_pe), "%",
              "P/E premium to the peer median (excl. exceptionals)")
    sheet.add("implied_value_peer_pe", peers.implied_value_from_pe, "Rs",
              "Value per share at the peer median P/E")
    sheet.add("implied_value_peer_ev_ebitda", peers.implied_value_from_ev_ebitda,
              "Rs", "Value per share at the peer median EV/EBITDA")
    sheet.add_text("peers_used", ", ".join(
        p.ticker for p in peers.peers if p.pe is not None) or "none")
    if peers.unavailable:
        sheet.add_text("peers_unavailable", "; ".join(
            f"{t}: {without_paths(why)}" for t, why in peers.unavailable.items()))


# Step 5: the pillars, every scored item, the flags and the verdict.
def add_scorecard(sheet, card):
    sheet.add("score_overall", card.overall, "score /10", "Overall score")
    for pillar in card.pillars:
        sheet.add(fact_id("score", pillar.key), pillar.score, "score /10",
                  f"{pillar.name} pillar score",
                  note="; ".join(pillar.notes) or None)
        sheet.add(fact_id("weight", pillar.key),
                  pct(card.weights_used.get(pillar.key)), "%",
                  f"{pillar.name} pillar weight")
        for item in pillar.items:
            if pillar.key == "red_flags":
                sheet.add(fact_id("penalty", item.key), item.score, "points",
                          f"Red-flag penalty: {item.name}", note=item.basis)
                continue
            sheet.add(fact_id("score_item", item.key), item.score, "score /10",
                      f"Score: {item.name}", note=item.basis)
    # The scored values that are not already Step 3 metrics.
    scored = {i.key: i for p in card.pillars for i in p.items}
    for key, unit, label in (
            ("roe_average", "%", "ROE, 5-year average"),
            ("roce_average", "%", "ROCE, 5-year average"),
            ("margin_stability", "pts", "EBITDA margin std dev, 5 years"),
            ("cash_conversion_average", "x", "Cash conversion, 5-year average")):
        if key in scored:
            sheet.add(fact_id(key, "value"), scored[key].value, unit, label)
    for key, label in (("pe_vs_own_history", "P/E premium to own 5-year average"),
                       ("dcf_gap", "DCF gap used in the valuation pillar")):
        if key in scored:
            sheet.add(fact_id(key, "value"), pct(scored[key].value), "%", label,
                      note=scored[key].basis)
    implied = scored.get("implied_growth")
    if implied is not None and implied.extra:
        sheet.add("g_implied", pct(implied.extra["g_implied"]), "%",
                  "Growth implied by the P/E (value driver)",
                  formula="(P/E x r - 1) / (P/E - 1/ROE)", note=implied.basis)
        sheet.add("g_implied_gap", implied.value, "pts",
                  "g_implied minus achieved long-run revenue CAGR")
        sheet.add("g_implied_roe_used", pct(implied.extra["roe_used"]), "%",
                  "ROE used for g_implied (5-year average, capped)")
    elif implied is not None:
        sheet.add_text("g_implied_nm", implied.basis)
    sheet.add("pe_reported", card.pe_reported, "x", "P/E as reported")
    sheet.add("pe_excl_exceptionals", card.pe_clean, "x",
              "P/E excluding exceptional items")

    for flag in card.flags:
        sheet.add_text(fact_id("flag", flag.rule),
                       f"{flag.name} [{flag.status}, {flag.severity}]: "
                       f"{flag.reason}")
        for key, value in flag.numbers.items():
            if isinstance(value, (int, float)):
                value, unit, words = flag_number(flag.rule, key, value)
                sheet.add(fact_id("flag", flag.rule, key), value, unit,
                          f"{flag.name}: {words}")


# ---------------------------------------------------------------------------
# The whole file
# ---------------------------------------------------------------------------


# Builds the facts file for one company from the output of cli.analyse().
# `bundle` is {data, metrics, valuation, scorecard, sotp, core, assumptions}.
def build_facts(bundle, generated_on=None):
    data, metric_set = bundle["data"], bundle["metrics"]
    valued, card = bundle["valuation"], bundle["scorecard"]
    assumptions = bundle["assumptions"]
    table = data.financials
    window = assumptions["data"]["window_years"]
    ticker = table.ticker
    info = config.company_info(ticker)

    sheet = FactSheet()
    add_price(sheet, data.price)
    add_financials(sheet, table, window)
    add_metrics(sheet, metric_set)
    add_valuation(sheet, valued, assumptions["valuation"])
    add_scorecard(sheet, card)

    # Text: what the narrative may say in words, each with an id too.
    sheet.add_text("company_name", table.company_name)
    sheet.add_text("sector", info.get("sector", "unknown"))
    sheet.add_text("peer_group_configured",
                   ", ".join(config.peers_for(ticker)) or "none")
    sheet.add_text("data_source", f"{pathlib.Path(table.source_file).name} "
                                  f"(Screener.in export, downloaded "
                                  f"{table.downloaded_on})")
    sheet.add_text("verdict_reason", card.verdict_reason)
    sheet.add_text("upside_source", card.upside_source)
    for i, caveat in enumerate(config.memo_caveats(ticker) or [], start=1):
        sheet.add_text(fact_id("caveat", i), caveat)
    for i, note in enumerate(valued.notes, start=1):
        sheet.add_text(fact_id("valuation_note", i), note)
    for check in data.validation.warnings():
        sheet.add_text(fact_id("data_warning", check.name),
                       without_paths(check.message))

    def r2(value):
        return None if value is None else round(value, 2)

    base_fv = valued.base().fair_value_per_share if valued.base() else None
    low, _, high = valued.fair_value_range()
    locked = {
        "company_name": table.company_name,
        "ticker": ticker,
        "price": r2(data.price.close) if data.price else None,
        "price_as_of": str(data.price.as_of) if data.price else None,
        "fair_value_bear": r2(low),
        "fair_value_base": r2(base_fv),
        "fair_value_bull": r2(high),
        "upside": r2(pct(card.upside)),
        "upside_source": card.upside_source,
        "overall_score": r2(card.overall),
        "verdict": card.verdict,
        "verdict_rule": card.verdict_rule,
        "verdict_reason": card.verdict_reason,
    }

    high_flags = [f"{f.name}: {f.reason}" for f in card.flags
                  if f.triggered and f.severity == "high"]

    return {
        "ticker": ticker,
        "company_name": table.company_name,
        "generated_on": str(generated_on or dt.date.today()),
        "units_note": ("Values are in the unit given with each fact. Ratios "
                       "held as fractions elsewhere are stored here as "
                       "percentages (unit '%'), as the memo prints them."),
        "locked": locked,
        "must_mention": high_flags,
        "facts": sheet.facts,
        "numbers": {k: v["value"] for k, v in sheet.facts.items()},
        "text": sheet.text,
    }
