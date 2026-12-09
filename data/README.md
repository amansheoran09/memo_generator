# data/

One folder per company, named after the ticker. The company folders are not
committed to git (see `.gitignore`) - the memo generator rebuilds `clean/` from
`raw/` whenever it runs.

Put the Screener.in **Export to Excel** file here, unedited:

```
data/INFY/raw/Infosys.xlsx
```

Then run:

```bash
python -m src.cli load INFY
```

which writes:

```
data/INFY/clean/financials.csv        cleaned table, one row per financial year
data/INFY/clean/financials.json       what the later steps read
data/INFY/clean/prices.csv            daily closes from yfinance
data/INFY/clean/price_snapshot.json   price, market cap, 52-week range
data/INFY/clean/validation.json       every check, with its numbers
data/INFY/clean/manifest.json         source file, SHA-256, download date
```

If `raw/` holds more than one spreadsheet the most recently saved one is used,
so re-downloading a company just works.
