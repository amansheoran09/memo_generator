"""
Loads the YAML files in config/.

Every threshold, weight, rate and label lives in those files, so this module is
the only place that knows where they are. Tests pass their own config_dir.
"""

from pathlib import Path

import yaml


class DuplicateKeyError(Exception):
    """A mapping key repeats in one YAML block (plain YAML would silently keep
    only the last one)."""


class StrictLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate mapping keys."""


def _no_duplicate_keys(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise DuplicateKeyError(
                f"duplicate key {key!r} at line {key_node.start_mark.line + 1}. "
                "YAML would silently drop the first one, so fix the file: merge "
                "the two blocks under a single key."
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


StrictLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicate_keys)

# config/ and data/ sit next to src/, one level up from this file.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"


# Reads one YAML file out of the config folder and returns it as a dict.
def load_yaml(filename, config_dir=None):
    folder = Path(config_dir) if config_dir else CONFIG_DIR
    path = folder / filename
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    with open(path, "r", encoding="utf-8") as f:
        try:
            return yaml.load(f, Loader=StrictLoader) or {}
        except DuplicateKeyError as error:
            raise DuplicateKeyError(f"{path}: {error}") from error


# Discount rate, growth caps, thresholds, validation tolerances.
def load_assumptions(config_dir=None):
    return load_yaml("assumptions.yaml", config_dir)


# Narrative settings: model, checker rules, sections and display formats.
def load_narrative(config_dir=None):
    return load_yaml("narrative.yaml", config_dir)


# Hand-written business notes for one company: {business_snapshot: str,
# business_risks: [str]}, with blanks removed.
def company_notes(ticker, config_dir=None):
    notes = (load_yaml("company_notes.yaml", config_dir).get("notes") or {})
    entry = notes.get(ticker.upper()) or {}
    return {"business_snapshot": " ".join((entry.get("business_snapshot")
                                           or "").split()),
            "business_risks": [r.strip() for r in entry.get("business_risks") or []
                               if r and r.strip()]}


def load_screener_map(config_dir=None):
    return load_yaml("screener_map.yaml", config_dir)


# Peer groups, keyed by company ticker.
def load_peers(config_dir=None):
    return load_yaml("peers.yaml", config_dir).get("peers", {}) or {}


# The peer tickers for one company; [] if none, so it still gets a DCF-only
# valuation.
def peers_for(ticker, config_dir=None):
    return load_peers(config_dir).get(ticker.upper(), []) or []


# Hand-entered annual-report figures the Screener export lacks (minority
# interest, exceptional items): ticker -> field -> FY label, each with a source.
def load_manual_figures(config_dir=None):
    return load_yaml("manual_figures.yaml", config_dir).get("manual", {}) or {}


def manual_figures_for(ticker, config_dir=None):
    return load_manual_figures(config_dir).get(ticker.upper(), {}) or {}


# Hand-written data caveats per ticker: numbers that are right but not
# comparable (demergers, short histories, odd peer groups).
def load_caveats(config_dir=None):
    return load_yaml("data_caveats.yaml", config_dir).get("caveats", {}) or {}


def caveats_for(ticker, config_dir=None):
    return load_caveats(config_dir).get(ticker.upper(), []) or []


# The caveats for one company's memo, its own and its peers':
# {ticker: [caveats]}, skipping tickers with none.
def memo_caveats(ticker, config_dir=None):
    out = {}
    for name in [ticker.upper()] + list(peers_for(ticker, config_dir)):
        notes = caveats_for(name, config_dir)
        if notes:
            out[name.upper()] = notes
    return out


# The test companies: name, sector and Yahoo symbol per ticker.
def load_companies(config_dir=None):
    return load_yaml("companies.yaml", config_dir).get("companies", {}) or {}


# One company's entry, or {} if it is not listed yet (a file can be parsed
# before the company is added to config).
def company_info(ticker, config_dir=None):
    companies = load_companies(config_dir)
    return companies.get(ticker.upper(), {}) or {}


# Yahoo symbol: companies.yaml entry, else a peers.yaml `yahoo_symbols`
# override (LTIM -> LTM.NS), else <TICKER> + the configured suffix (".NS").
def yahoo_symbol(ticker, config_dir=None):
    info = company_info(ticker, config_dir)
    if info.get("yahoo_symbol"):
        return info["yahoo_symbol"]
    overrides = load_yaml("peers.yaml", config_dir).get("yahoo_symbols") or {}
    if overrides.get(ticker.upper()):
        return overrides[ticker.upper()]
    suffix = load_assumptions(config_dir)["price"]["yahoo_suffix"]
    return f"{ticker.upper()}{suffix}"
