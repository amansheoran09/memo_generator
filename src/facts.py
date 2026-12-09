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
from decimal import ROUND_HALF_UP, Decimal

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


# Rounds half away from zero, as people do (9.25 -> 9.3), not to the nearest
# even digit as Python's round() does. The number checker uses the same
# function, so a display string always matches its own fact.
def round_half_up(value, decimals):
    step = Decimal(1).scaleb(-decimals)
    return Decimal(str(value)).quantize(step, rounding=ROUND_HALF_UP)


# Indian digit grouping: the last three digits, then pairs.
# 495554 -> "4,95,554"; 1221.9 with 2 decimals -> "1,221.90".
def indian_grouping(digits):
    whole, _, fraction = digits.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        pairs = []
        while len(head) > 2:
            pairs.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join([head] + pairs + [tail])
    return whole + ("." + fraction if fraction else "")


# The string the memo prints for one fact, by unit (config/narrative.yaml,
# `display`): "₹4,95,554 cr", "₹1,221.90", "14%", "16.8x", "0.10x", "72 days".
# value = the fact rounded half-up to the unit's decimals.
def display(value, unit, fact=None, settings=None):
    settings = settings or DISPLAY
    key = unit
    if unit == "x" and abs(value) < settings.get("small_x_below", 0):
        key = "x_small"
    if unit == "%" and fact in settings.get("whole_percent", []):
        spec = [0, "", "%", False, False]
    else:
        spec = settings.get(key)
    if spec is None:                       # a unit with no format: plain
        spec = [2, "", f" {unit}", False, True]
    decimals, prefix, suffix, grouped, strip = spec
    number = round_half_up(abs(value), decimals)
    text = f"{number:f}"
    if strip and "." in text:
        text = text.rstrip("0").rstrip(".")
    if grouped:
        text = indian_grouping(text)
    sign = "-" if value < 0 and number != 0 else ""
    return f"{sign}{prefix}{text}{suffix}"


DISPLAY = config.load_narrative().get("display", {})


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


# Other names the red-flag rules use for numbers that are already facts.
FLAG_ALIASES = {("expensive_vs_peers", "own_pe"): "pe_excl_exceptionals",
                ("expensive_vs_peers", "median_peer_pe"): "peer_median_pe",
                ("expensive_vs_peers", "premium"): "premium_to_peer_pe"}


# The decimals a number was rounded to (0.095 -> 3, 72.0 -> 0).
def decimals_of(value):
    text = repr(round(float(value), 6))
    whole, _, fraction = text.partition(".")
    return len(fraction.rstrip("0"))


# The existing fact a red-flag number is a rounded copy of, if there is one,
# so the flag refers to the canonical fact instead of keeping its own copy
# (two copies rounded differently printed 0.09x and 0.10x for the same
# number). Candidates, in order: an alias above; the key itself ("discount_rate",
# "revenue_cagr_5y"); "<metric>_FYnn" -> "<metric>_fynn"; a year of the
# cash-conversion rule -> "cash_conversion_fynn". The candidate is used only
# when it is in the same unit and equals the flag's number to the decimals
# the rule kept: for L&T the rules read core figures, which are not the
# consolidated facts, and keep their own copies.
def canonical_flag_fact(rule, key, value, unit, facts):
    lower = key.lower()
    candidates = [FLAG_ALIASES.get((rule, key)), lower]
    if rule == "profit_without_cash" and re.fullmatch(r"fy\d\d", lower):
        candidates.append(f"cash_conversion_{lower}")
    for id_ in candidates:
        fact = facts.get(id_) if id_ else None
        if fact is None or fact["unit"] != unit:
            continue
        tolerance = 0.5 * 10 ** -decimals_of(value) + 1e-9
        if abs(fact["value"] - value) <= tolerance:
            return id_
    return None


class FactSheet:
    """Collects facts and refuses a duplicate id, which would let one citation
    point at two different numbers."""

    def __init__(self):
        self.facts = {}
        self.text = {}
        self.flag_refs = {}        # {rule: {key: fact id}}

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
        value = round(float(value), 6)
        entry = {"value": value, "unit": unit, "label": label,
                 "display": display(value, unit, id_)}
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
            ("cash_conversion_average", "x", "Cash conversion, 5-year average"),
            ("debt_to_equity", "x", "Debt / equity, as scored"),
            ("interest_coverage", "x", "Interest coverage, as scored")):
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
        refs = sheet.flag_refs.setdefault(flag.rule, {})
        for key, value in flag.numbers.items():
            if isinstance(value, (int, float)):
                value, unit, words = flag_number(flag.rule, key, value)
                canonical = canonical_flag_fact(flag.rule, key, value, unit,
                                                sheet.facts)
                if canonical:
                    refs[key] = canonical
                    continue
                id_ = fact_id("flag", flag.rule, key)
                sheet.add(id_, value, unit, f"{flag.name}: {words}")
                refs[key] = id_


# ---------------------------------------------------------------------------
# The verdict reason (6.5): written by code from the facts, never by the AI
# ---------------------------------------------------------------------------


# What each scored signal is called in a verdict reason, and the facts that
# show it: (short name, template). {id} becomes that fact's display string;
# a template whose facts are missing is dropped and only the name is used.
SIGNAL_WORDS = {
    "dcf_gap": ("DCF upside", "{dcf_gap_value} to the base-case value"),
    "implied_growth": ("implied growth vs achieved",
                       "the P/E implies {g_implied} growth against "
                       "{revenue_cagr_full} achieved"),
    "pe_vs_own_history": ("P/E vs own history",
                          "{pe_excl_exceptionals} against its 5-year average "
                          "of {own_average_pe}"),
    "pe_vs_peers": ("P/E vs peers", "{pe_excl_exceptionals} against a peer "
                                    "median of {peer_median_pe}"),
    "roe_average": ("ROE", "{roe_average_value} 5-year average"),
    "roce_average": ("ROCE", "{roce_average_value} 5-year average"),
    "margin_stability": ("margin stability",
                         "EBITDA margin std dev {margin_stability_value}"),
    "cash_conversion_average": ("cash conversion",
                                "{cash_conversion_average_value} 5-year average"),
    "debt_to_equity": ("debt / equity", "{debt_to_equity_value} latest year"),
    "interest_coverage": ("interest cover",
                          "{interest_coverage_value} latest year"),
    "revenue_cagr_5y": ("revenue growth", "{revenue_cagr_5y} 5-year CAGR"),
    "profit_cagr_5y": ("profit growth", "{profit_cagr_5y} 5-year CAGR"),
    "revenue_cagr_full": ("revenue growth", "{revenue_cagr_full} full-file CAGR"),
    "profit_cagr_full": ("profit growth", "{profit_cagr_full} full-file CAGR"),
}

PILLARS = ["growth", "quality", "balance_sheet", "valuation", "red_flags"]


# Fills {id} placeholders with display strings; None if any fact is missing.
def fill(template, facts):
    missing = [m for m in re.findall(r"\{(\w+)\}", template) if m not in facts]
    if missing:
        return None
    return re.sub(r"\{(\w+)\}", lambda m: facts[m.group(1)]["display"], template)


# One signal in words: "P/E vs own history (16.8x against its 5-year average
# of 25.2x; 10/10)".
def describe_signal(key, facts, upside_source=None):
    name, template = SIGNAL_WORDS.get(key, (key.replace("_", " "), None))
    if key == "dcf_gap" and "DCF" not in (upside_source or "DCF"):
        name = "sum-of-the-parts upside"
    score = facts[f"score_item_{key}"]["display"]
    shown = fill(template, facts) if template else None
    return f"{name} ({shown}; {score})" if shown else f"{name} ({score})"


# The scored signals of one pillar, as (key, score), from the facts file.
def pillar_signals(pillar, facts):
    keys = {"growth": ["revenue_cagr_5y", "profit_cagr_5y", "revenue_cagr_full",
                       "profit_cagr_full"],
            "quality": ["roe_average", "roce_average", "margin_stability"],
            "balance_sheet": ["debt_to_equity", "interest_coverage",
                              "cash_conversion_average"],
            "valuation": ["dcf_gap", "implied_growth", "pe_vs_own_history",
                          "pe_vs_peers"]}[pillar]
    return [(k, facts[f"score_item_{k}"]["value"]) for k in keys
            if f"score_item_{k}" in facts]


def pillar_words(pillar, facts):
    fact = facts.get(f"score_{pillar}")
    name = pillar.replace("_", " ")
    return f"{name} pillar {fact['display']}" if fact else f"{name} pillar n/m"


# The verdict reason, naming the signals that drove it (the user's decision,
# Step 6). Built only from the facts file and the verdict thresholds in
# assumptions.yaml, so it can be re-derived from facts.json by hand:
#   Buy    the two tests it passed, then the valuation signals scoring at
#          least `driver_at_least` (they made it a Buy) and any scoring at
#          most `drag_at_most` (what held it back).
#   Hold   each Buy test it missed, with the signals that pulled that pillar
#          down; plus the valuation signals in its favour.
#   Avoid  each Avoid test it met, with the signals or flags behind it.
def verdict_reason(verdict, facts, verdict_settings, high_flags,
                   driver_at_least=8, drag_at_most=4, upside_source=None):
    overall = facts.get("score_overall")
    valuation = facts.get("score_valuation")
    quality = facts.get("score_quality")
    v = verdict_settings
    signals = pillar_signals("valuation", facts)
    drivers = [describe_signal(k, facts, upside_source) for k, s in
               sorted(signals, key=lambda p: -p[1]) if s >= driver_at_least]
    drags = [describe_signal(k, facts, upside_source) for k, s in
             sorted(signals, key=lambda p: p[1]) if s <= drag_at_most]

    def weak_items(pillar):
        return [describe_signal(k, facts, upside_source) for k, s in
                sorted(pillar_signals(pillar, facts), key=lambda p: p[1])
                if s <= drag_at_most]

    if overall is None:
        return "No pillar could be scored; Hold by default until the data is fixed."

    if verdict.startswith("Avoid"):
        parts = []
        if overall["value"] < v["avoid_below"]:
            weakest = sorted((p for p in PILLARS[:4] if f"score_{p}" in facts),
                             key=lambda p: facts[f"score_{p}"]["value"])[:2]
            parts.append(f"overall {overall['display']} is below "
                         f"{v['avoid_below']:g}; weakest: "
                         + ", ".join(pillar_words(p, facts) for p in weakest))
        if high_flags:
            parts.append("high-severity red flag: " + "; ".join(high_flags))
        if (valuation and quality
                and valuation["value"] <= v["avoid_valuation_at_most"]
                and quality["value"] <= v["avoid_quality_at_most"]):
            parts.append(f"{pillar_words('valuation', facts)} with "
                         f"{pillar_words('quality', facts)}: expensive without "
                         "the quality to justify it"
                         + (f" (valuation held back by {', '.join(drags)})"
                            if drags else ""))
        return "Avoid because " + "; and ".join(parts) + "."

    if verdict == "Buy":
        text = (f"Buy because the overall score is {overall['display']} "
                f"(at least {v['buy_overall_at_least']:g}) and the "
                f"{pillar_words('valuation', facts)} (at least "
                f"{v['buy_valuation_at_least']:g}).")
        if drivers:
            text += " Driven by " + ", ".join(drivers) + "."
        if drags:
            text += " Held back by " + ", ".join(drags) + "."
        return text

    missed = []
    if overall["value"] < v["buy_overall_at_least"]:
        # the valuation pillar is explained under its own test when that is
        # missed too, so it is not named twice
        valuation_missed = (valuation is not None and valuation["value"]
                            < v["buy_valuation_at_least"])
        low = sorted((p for p in PILLARS if f"score_{p}" in facts
                      and facts[f"score_{p}"]["value"] < v["buy_overall_at_least"]
                      and not (p == "valuation" and valuation_missed)),
                     key=lambda p: facts[f"score_{p}"]["value"])[:2]
        words = []
        for p in low:
            items = weak_items(p) if p != "red_flags" else []
            words.append(pillar_words(p, facts)
                         + (f" ({', '.join(items)})" if items else ""))
        missed.append(f"the overall score {overall['display']} is below "
                      f"{v['buy_overall_at_least']:g}"
                      + (", pulled down by " + "; ".join(words) if words else ""))
    if valuation is None:
        missed.append("the valuation pillar could not be scored")
    elif valuation["value"] < v["buy_valuation_at_least"]:
        missed.append(f"the {pillar_words('valuation', facts)} is below "
                      f"{v['buy_valuation_at_least']:g}"
                      + (", held back by " + ", ".join(drags) if drags else ""))
    text = "Hold: no Avoid test is met; not a Buy because " + "; and ".join(missed) + "."
    if drivers:
        text += " In its favour: " + ", ".join(drivers) + "."
    return text


# The upside line of the locked header (the user's wording, Step 6).
def upside_label(upside_display, upside_source):
    basis = ("our conservative DCF" if "DCF" in (upside_source or "")
             else "our sum-of-the-parts value")
    return f"{upside_display} on {basis} (one of four valuation signals)"


# ---------------------------------------------------------------------------
# The whole file
# ---------------------------------------------------------------------------


# When the locked upside comes from the sum of the parts (LT), the prose needs
# that value as facts, not only the DCF's:
#   sotp_value_base = the SOTP per-share value, base case, at the configured
#                     holding-company discount
#   sotp_upside     = sotp_value_base / price - 1 (the locked upside)
# and dcf_gap_value, which then holds the same SOTP upside, is relabelled.
def is_sotp_source(upside_source):
    return bool(upside_source) and "sum of the parts" in upside_source


def add_sotp(sheet, card, sotp_result):
    if not is_sotp_source(card.upside_source) or card.upside is None:
        return
    if sotp_result is not None and sotp_result.per_share:
        key = f"{sotp_result.holding_company_discount:.0%}"
        sheet.add("sotp_value_base", sotp_result.per_share["base"][key], "Rs",
                  f"Sum-of-the-parts value per share, base case ({key} "
                  f"holding-company discount)")
    sheet.add("sotp_upside", pct(card.upside), "%",
              "Upside to the sum-of-the-parts value, base case",
              formula="sotp_value_base / price - 1")
    if "dcf_gap_value" in sheet.facts:
        sheet.facts["dcf_gap_value"]["label"] = (
            "Sum-of-the-parts upside used in the valuation pillar")


# The data caveats as memo lines. memo_caveats() gives {ticker: [notes]} for
# the company and each peer it is valued against: the company's own notes are
# printed as they are, a peer's are prefixed "Peer NESTLEIND: ".
def caveat_lines(ticker, caveats):
    lines = []
    for name, notes in (caveats or {}).items():
        prefix = "" if name.upper() == ticker.upper() else f"Peer {name.upper()}: "
        lines += [prefix + " ".join(str(note).split()) for note in notes]
    return lines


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
    add_sotp(sheet, card, bundle.get("sotp"))

    # Text: what the narrative may say in words, each with an id too.
    sheet.add_text("company_name", table.company_name)
    sheet.add_text("sector", info.get("sector", "unknown"))
    sheet.add_text("peer_group_configured",
                   ", ".join(config.peers_for(ticker)) or "none")
    sheet.add_text("data_source", f"{pathlib.Path(table.source_file).name} "
                                  f"(Screener.in export, downloaded "
                                  f"{table.downloaded_on})")
    sheet.add_text("upside_source", card.upside_source)
    for i, caveat in enumerate(caveat_lines(ticker, config.memo_caveats(ticker)),
                               start=1):
        sheet.add_text(fact_id("caveat", i), caveat)
    for i, note in enumerate(valued.notes, start=1):
        sheet.add_text(fact_id("valuation_note", i), note)
    for check in data.validation.warnings():
        sheet.add_text(fact_id("data_warning", check.name),
                       without_paths(check.message))
    notes = config.company_notes(ticker)
    if notes["business_snapshot"]:
        sheet.add_text("business_snapshot", notes["business_snapshot"])
    for i, risk in enumerate(notes["business_risks"], start=1):
        sheet.add_text(fact_id("business_risk", i), risk)

    def r2(value):
        return None if value is None else round(value, 2)

    def shown(value, unit, id_=None):
        return None if value is None else display(value, unit, id_)

    high_flags = [f"{f.name}: {f.reason}" for f in card.flags
                  if f.triggered and f.severity == "high"]
    reason = verdict_reason(card.verdict, sheet.facts,
                            assumptions["scorecard"]["verdict"],
                            [f.name for f in card.flags
                             if f.triggered and f.severity == "high"],
                            upside_source=card.upside_source,
                            **config.load_narrative().get("verdict_reason", {}))
    sheet.add_text("verdict_reason", reason)

    base_fv = valued.base().fair_value_per_share if valued.base() else None
    low, _, high = valued.fair_value_range()
    upside_shown = shown(pct(card.upside), "%", "upside_base")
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
        "upside_label": (upside_label(upside_shown, card.upside_source)
                         if upside_shown else "n/m"),
        "overall_score": r2(card.overall),
        "verdict": card.verdict,
        "verdict_rule": card.verdict_rule,
        "verdict_reason": reason,
        "display": {
            "price": shown(data.price.close if data.price else None, "Rs"),
            "fair_value_bear": shown(low, "Rs"),
            "fair_value_base": shown(base_fv, "Rs"),
            "fair_value_bull": shown(high, "Rs"),
            "overall_score": shown(card.overall, "score /10"),
        },
    }

    return {
        "ticker": ticker,
        "company_name": table.company_name,
        "generated_on": str(generated_on or dt.date.today()),
        "units_note": ("Values are in the unit given with each fact. Ratios "
                       "held as fractions elsewhere are stored here as "
                       "percentages (unit '%'), as the memo prints them."),
        "locked": locked,
        "must_mention": high_flags,
        "flags": [{"rule": f.rule, "name": f.name, "status": f.status,
                   "severity": f.severity, "reason": without_paths(f.reason),
                   "facts": sheet.flag_refs.get(f.rule, {})}
                  for f in card.flags],
        "facts": sheet.facts,
        "numbers": {k: v["value"] for k, v in sheet.facts.items()},
        "text": sheet.text,
    }
