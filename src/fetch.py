"""
The data layer: parse and validate the Screener export, fetch prices, and cache
everything under data/<TICKER>/ with its download date.

Folder layout per company:
    data/<TICKER>/raw/<whatever you downloaded>.xlsx
    data/<TICKER>/clean/financials.csv
    data/<TICKER>/clean/financials.json
    data/<TICKER>/clean/prices.csv
    data/<TICKER>/clean/price_snapshot.json
    data/<TICKER>/clean/validation.json
    data/<TICKER>/clean/manifest.json
"""

import datetime as dt
import hashlib
import json
from pathlib import Path

import pandas as pd

from src import config
from src.clean import build_financials, read_revenue, validate_financials
from src.schema import (
    CompanyData,
    DataFileError,
    DataValidationError,
    PriceSnapshot,
)

# ---------------------------------------------------------------------------
# Where things live
# ---------------------------------------------------------------------------


def company_dir(ticker, data_dir=None):
    base = Path(data_dir) if data_dir else config.DATA_DIR
    return base / ticker.upper()


def raw_dir(ticker, data_dir=None):
    return company_dir(ticker, data_dir) / "raw"


def clean_dir(ticker, data_dir=None):
    return company_dir(ticker, data_dir) / "clean"


# The newest .xlsx in data/<TICKER>/raw/ (ignoring Excel's "~$" temp files);
# raises with instructions if there is none.
def find_raw_export(ticker, data_dir=None, subfolder="raw"):
    folder = company_dir(ticker, data_dir) / subfolder
    if not folder.exists():
        raise DataFileError(
            f"No folder {folder}. Create it and put the Screener.in "
            f"'Export to Excel' file for {ticker.upper()} inside."
        )
    files = [p for p in folder.iterdir()
             if p.suffix.lower() in (".xlsx", ".xls") and not p.name.startswith("~$")]
    if not files:
        raise DataFileError(
            f"No .xlsx file in {folder}. Download the Screener.in "
            f"'Export to Excel' file for {ticker.upper()} into that folder."
        )
    files.sort(key=lambda p: p.stat().st_mtime)
    return files[-1]


# The date a file was last saved - used as the download date in the cache.
def file_download_date(path):
    return dt.date.fromtimestamp(Path(path).stat().st_mtime)


# SHA-256 of a file, so the cache records exactly which download produced it.
def file_checksum(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Financials
# ---------------------------------------------------------------------------


# Parses one ticker's Screener export into the standard table. `subfolder`
# "raw" = consolidated; "standalone" = parent-only, for the sum of the parts.
def load_financials(ticker, data_dir=None, config_dir=None, fetched_on=None,
                    subfolder="raw"):
    path = find_raw_export(ticker, data_dir, subfolder)
    screener_map = config.load_screener_map(config_dir)
    assumptions = config.load_assumptions(config_dir)
    info = config.company_info(ticker, config_dir)

    # Top-level manual figures are consolidated; a standalone export reads only
    # the `standalone:` block (no minority interest, different exceptionals).
    manual = config.manual_figures_for(ticker, config_dir)
    if subfolder == "standalone":
        manual = manual.get("standalone") or {}

    return build_financials(
        path=path,
        ticker=ticker,
        screener_map=screener_map,
        assumptions=assumptions,
        company_name=info.get("name"),
        downloaded_on=file_download_date(path),
        fetched_on=fetched_on,
        manual=manual,
    )


# Revenue by year from a ticker's cached Screener export, and the file it came
# from, without the full schema - see clean.read_revenue for why.
def load_revenue(ticker, data_dir=None, config_dir=None, subfolder="raw"):
    path = find_raw_export(ticker, data_dir, subfolder)
    return read_revenue(path, config.load_screener_map(config_dir)), path


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------


# Daily closes from Yahoo Finance as a DataFrame (date, close). yfinance is
# imported here so the rest works offline.
def download_price_history(symbol, years):
    try:
        import yfinance
    except ImportError as error:
        raise DataFileError(
            "yfinance is not installed; run: pip install -r requirements.txt"
        ) from error

    history = yfinance.Ticker(symbol).history(period=f"{years}y", auto_adjust=False)
    if history is None or history.empty:
        raise DataFileError(
            f"Yahoo Finance returned no price history for '{symbol}'. "
            "Check the symbol in config/companies.yaml (NSE symbols end in .NS)."
        )
    prices = history.reset_index()[["Date", "Close"]]
    prices.columns = ["date", "close"]
    # yfinance attaches a timezone; the cache holds plain dates.
    dates = pd.to_datetime(prices["date"])
    if dates.dt.tz is not None:
        dates = dates.dt.tz_localize(None)
    prices["date"] = dates.dt.date
    return prices.dropna().reset_index(drop=True)


# Reads the cached prices.csv for a ticker, or returns None if there is none.
def read_cached_prices(ticker, data_dir=None):
    path = clean_dir(ticker, data_dir) / "prices.csv"
    if not path.exists():
        return None
    prices = pd.read_csv(path)
    prices["date"] = pd.to_datetime(prices["date"]).dt.date
    return prices


# Price history from Yahoo, or from the cache when offline or the download
# fails; raises if there is neither.
def load_price_history(ticker, symbol, years, data_dir=None, offline=False):
    if offline:
        cached = read_cached_prices(ticker, data_dir)
        if cached is None or cached.empty:
            raise DataFileError(
                f"Offline mode but no cached prices at "
                f"{clean_dir(ticker, data_dir) / 'prices.csv'}."
            )
        return cached, "cache"

    try:
        return download_price_history(symbol, years), "yfinance"
    except Exception as error:
        cached = read_cached_prices(ticker, data_dir)
        if cached is not None and not cached.empty:
            return cached, f"cache (download failed: {error})"
        raise


# The index history cache, shared by every company, beside the company folders.
def index_cache_path(symbol, data_dir=None):
    base = Path(data_dir) if data_dir else config.DATA_DIR
    safe = symbol.replace("^", "").replace("/", "_")
    return base / "_index" / f"{safe}.csv"


# Index closes for the beta regression, cached like company prices.
def load_index_history(symbol, years, data_dir=None, offline=False):
    path = index_cache_path(symbol, data_dir)

    def read_cache():
        if not path.exists():
            return None
        prices = pd.read_csv(path)
        prices["date"] = pd.to_datetime(prices["date"]).dt.date
        return prices

    if offline:
        cached = read_cache()
        if cached is None or cached.empty:
            raise DataFileError(
                f"Offline mode but no cached index prices at {path}. Run once "
                "with --live-prices to fetch them.")
        return cached, "cache"

    try:
        prices = download_price_history(symbol, years)
        path.parent.mkdir(parents=True, exist_ok=True)
        prices.to_csv(path, index=False)
        return prices, "yfinance"
    except Exception as error:
        cached = read_cache()
        if cached is not None and not cached.empty:
            return cached, f"cache (download failed: {error})"
        raise


# Market cap in Rs crore from Yahoo, used only to value listed stakes (the
# market price is the right answer there); the source is recorded with it.
def download_market_cap(symbol):
    try:
        import yfinance
    except ImportError as error:
        raise DataFileError(
            "yfinance is not installed; run: pip install -r requirements.txt"
        ) from error

    ticker = yfinance.Ticker(symbol)
    info = {}
    try:
        info = ticker.info or {}
    except Exception:
        info = {}

    market_cap = info.get("marketCap")
    if not market_cap:
        raise DataFileError(
            f"Yahoo Finance gave no market cap for '{symbol}'. Check the "
            "symbol, or supply the figure by hand.")

    return {
        "symbol": symbol,
        "name": info.get("longName") or info.get("shortName") or symbol,
        # Yahoo reports market cap in rupees; 1 crore = 10 million.
        "market_cap_cr": float(market_cap) / 1e7,
        "price": info.get("currentPrice") or info.get("previousClose"),
        "currency": info.get("currency", "INR"),
        "fetched_on": dt.date.today().isoformat(),
        "source": f"Yahoo Finance price and marketCap for {symbol}",
    }


# Market caps for a list of symbols, cached so a re-run needs no network.
# Returns {symbol: record} and the list of symbols that could not be fetched.
def load_market_caps(symbols, ticker, data_dir=None, offline=False):
    path = clean_dir(ticker, data_dir) / "subsidiary_market_caps.json"
    cached = {}
    if path.exists():
        cached = json.loads(path.read_text(encoding="utf-8"))

    found, missing = {}, {}
    for symbol in symbols:
        if offline:
            if symbol in cached:
                found[symbol] = cached[symbol]
            else:
                missing[symbol] = "offline and not in the cache"
            continue
        try:
            found[symbol] = download_market_cap(symbol)
        except Exception as error:
            if symbol in cached:
                found[symbol] = cached[symbol]
                found[symbol]["source"] += f" (cached; live fetch failed: {error})"
            else:
                missing[symbol] = str(error)

    if found and not offline:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({**cached, **found}, indent=2),
                        encoding="utf-8")
    return found, missing


# The price snapshot for the memo header.
#   market cap (Rs cr) = close (Rs/share) x shares outstanding (cr shares)
# The 52-week range comes from the downloaded history, so it can be checked.
def build_price_snapshot(ticker, symbol, prices, table, source, fetched_on=None):
    fetched_on = fetched_on or dt.date.today()
    prices = prices.sort_values("date")
    last = prices.iloc[-1]
    as_of = last["date"]
    close = float(last["close"])

    one_year_ago = as_of - dt.timedelta(days=365)
    last_year = prices[prices["date"] >= one_year_ago]
    high = float(last_year["close"].max()) if not last_year.empty else None
    low = float(last_year["close"].min()) if not last_year.empty else None

    shares = table.latest().shares_outstanding
    return PriceSnapshot(
        ticker=ticker.upper(),
        yahoo_symbol=symbol,
        as_of=as_of,
        close=close,
        week52_high=high,
        week52_low=low,
        shares_outstanding_cr=shares,
        market_cap_cr=close * shares,
        source=f"Yahoo Finance via {source}, symbol {symbol}",
        fetched_on=fetched_on,
    )


# True if the newest price we have is older than the staleness limit in config.
def price_is_stale(snapshot, assumptions, today=None):
    today = today or dt.date.today()
    limit = assumptions["price"]["max_staleness_days"]
    return (today - snapshot.as_of).days > limit


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


def write_json(path, model):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(model.model_dump_json(indent=2))


# The table as a flat DataFrame, one row per year (readable in Excel).
def financials_to_frame(table):
    rows = []
    for year in table.years:
        row = year.model_dump()
        row["derived"] = "; ".join(f"{k}={v}" for k, v in year.derived.items())
        rows.append(row)
    return pd.DataFrame(rows)


# Saves one company under data/<TICKER>/clean/ and returns the folder; the
# manifest (source file, checksum, dates) traces it to one exact download.
def save_company(ticker, table, report, snapshot=None, prices=None, data_dir=None):
    folder = clean_dir(ticker, data_dir)
    folder.mkdir(parents=True, exist_ok=True)

    financials_to_frame(table).to_csv(folder / "financials.csv", index=False)
    write_json(folder / "financials.json", table)
    write_json(folder / "validation.json", report)

    if prices is not None:
        prices.to_csv(folder / "prices.csv", index=False)
    if snapshot is not None:
        write_json(folder / "price_snapshot.json", snapshot)

    source = Path(table.source_file)
    manifest = {
        "ticker": table.ticker,
        "company_name": table.company_name,
        "source_file": source.name,
        "source_sha256": file_checksum(source) if source.exists() else None,
        "downloaded_on": str(table.downloaded_on),
        "parsed_on": str(table.fetched_on),
        "unit": table.unit,
        "years": table.labels(),
        "validation_ok": report.ok,
        "validation_failures": [c.name for c in report.failures()],
        "validation_warnings": [c.name for c in report.warnings()],
        "parser_notes": table.notes,
        "price_as_of": str(snapshot.as_of) if snapshot else None,
    }
    with open(folder / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    return folder


# Saves the metrics as JSON, plus a CSV to check against a spreadsheet.
def save_metrics(ticker, metric_set, data_dir=None):
    folder = clean_dir(ticker, data_dir)
    folder.mkdir(parents=True, exist_ok=True)

    write_json(folder / "metrics.json", metric_set)

    rows = []
    for m in metric_set.metrics:
        rows.append({"fact_id": m.fact_id, "name": m.name, "period": m.period,
                     "value": m.value, "unit": m.unit, "display": m.display,
                     "formula": m.formula,
                     "inputs": "; ".join(f"{k}={v}" for k, v in m.inputs.items()),
                     "note": m.note, "source": m.source})
    pd.DataFrame(rows).to_csv(folder / "metrics.csv", index=False)
    return folder


# Saves the valuation as JSON, plus the base-case projection as a CSV.
def save_valuation(ticker, result, data_dir=None):
    folder = clean_dir(ticker, data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / "valuation.json", result)

    base = result.base()
    if base is not None:
        pd.DataFrame([p.model_dump() for p in base.projections]).to_csv(
            folder / "dcf_base_case.csv", index=False)
    return folder


# Saves the sum of the parts as sotp.json, plus the core's base-case CSV.
def save_sotp(ticker, result, data_dir=None):
    folder = clean_dir(ticker, data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / "sotp.json", result)
    base = result.core.get("base")
    if base is not None:
        pd.DataFrame([p.model_dump() for p in base.projections]).to_csv(
            folder / "sotp_core_base_case.csv", index=False)
    return folder


# Saves the scorecard as JSON, plus one CSV row per scored item.
def save_scorecard(ticker, card, data_dir=None):
    folder = clean_dir(ticker, data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / "scorecard.json", card)
    rows = []
    for pillar in card.pillars:
        for item in pillar.items:
            for part in [item] + item.sub_items:
                rows.append({"pillar": pillar.key, "item": part.key,
                             "name": part.name, "value": part.value,
                             "score": part.score, "basis": part.basis})
    pd.DataFrame(rows).to_csv(folder / "scorecard.csv", index=False)
    return folder


# Saves the facts file (a plain dict) as facts.json.
def save_facts(ticker, facts, data_dir=None):
    folder = clean_dir(ticker, data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "facts.json"
    path.write_text(json.dumps(facts, indent=2, ensure_ascii=False),
                    encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# One call that does the whole data layer for one company
# ---------------------------------------------------------------------------


# Parses, validates, prices and caches one company. The validation report is
# always saved; a fatal check then raises DataValidationError.
def load_company(ticker, data_dir=None, config_dir=None, offline=False,
                 with_prices=True, raise_on_fail=True):
    assumptions = config.load_assumptions(config_dir)
    table = load_financials(ticker, data_dir, config_dir)
    report = validate_financials(table, assumptions)

    # Saved before the price download, so a network failure keeps the report.
    folder = save_company(ticker, table, report, data_dir=data_dir)

    if raise_on_fail and not report.ok:
        raise DataValidationError(report)

    snapshot = None
    prices = None
    if with_prices and report.ok:
        symbol = config.yahoo_symbol(ticker, config_dir)
        years = assumptions["price"]["history_years"]
        prices, source = load_price_history(ticker, symbol, years, data_dir, offline)
        snapshot = build_price_snapshot(ticker, symbol, prices, table, source)
        folder = save_company(ticker, table, report, snapshot, prices, data_dir)

    return CompanyData(
        ticker=table.ticker,
        company_name=table.company_name,
        financials=table,
        validation=report,
        price=snapshot,
        cache_dir=str(folder),
    )
