"""
Loads the YAML files in config/.

Every threshold, weight, rate and label lives in those files, so this module is
the only place that knows where they are. Tests pass their own config_dir.
"""

from pathlib import Path

import yaml


class DuplicateKeyError(Exception):
    """The same mapping key appears twice in one YAML block.

    Plain YAML treats this as a silent overwrite: the second entry wins and the
    first disappears with no error. That nearly cost L&T its minority interest
    and exceptional items when a second `LT:` block was added to
    manual_figures.yaml, so it is an error here.
    """


class StrictLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate mapping keys."""


# Builds a mapping the normal way, but raises if a key repeats.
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


# Tells the parser which row labels in the Screener export map to our fields.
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


# Peer groups, keyed by company ticker (used from Step 4).
def load_peers(config_dir=None):
    return load_yaml("peers.yaml", config_dir).get("peers", {}) or {}


# The peer tickers for one company. Returns an empty list if none are listed,
# so a company with no peer group still gets a DCF-only valuation instead of
# crashing.
def peers_for(ticker, config_dir=None):
    return load_peers(config_dir).get(ticker.upper(), []) or []


# Figures typed in by hand from annual reports because the Screener export does
# not have them (minority interest, exceptional items). Keyed by ticker, then
# field, then FY label; every entry carries its own source.
def load_manual_figures(config_dir=None):
    return load_yaml("manual_figures.yaml", config_dir).get("manual", {}) or {}


# The manual figures for one company, or an empty dict if none were supplied.
def manual_figures_for(ticker, config_dir=None):
    return load_manual_figures(config_dir).get(ticker.upper(), {}) or {}


# Known data problems per ticker, written by hand (demergers, short listing
# history, odd peer groups) - things the validation checks cannot catch because
# the numbers are right and only their comparability is broken.
def load_caveats(config_dir=None):
    return load_yaml("data_caveats.yaml", config_dir).get("caveats", {}) or {}


# The caveats for one ticker, or an empty list if it has none.
def caveats_for(ticker, config_dir=None):
    return load_caveats(config_dir).get(ticker.upper(), []) or []


# Every caveat that belongs in one company's memo: its own, plus those of the
# peers used in its valuation. Returns {ticker: [caveats]}, skipping tickers
# with nothing to say.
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


# Looks up one company's entry. Returns an empty dict if it is not listed yet,
# because a Screener file can be parsed before the company is added to config.
def company_info(ticker, config_dir=None):
    companies = load_companies(config_dir)
    return companies.get(ticker.upper(), {}) or {}


# Yahoo Finance symbol for a ticker: the test company's own entry in
# companies.yaml, else an override in peers.yaml's `yahoo_symbols` (for peers
# and subsidiaries whose symbol differs, like LTIM -> LTM.NS), else
# <TICKER> + the suffix from assumptions.yaml (".NS" for NSE).
def yahoo_symbol(ticker, config_dir=None):
    info = company_info(ticker, config_dir)
    if info.get("yahoo_symbol"):
        return info["yahoo_symbol"]
    overrides = load_yaml("peers.yaml", config_dir).get("yahoo_symbols") or {}
    if overrides.get(ticker.upper()):
        return overrides[ticker.upper()]
    suffix = load_assumptions(config_dir)["price"]["yahoo_suffix"]
    return f"{ticker.upper()}{suffix}"
