# Investment Memo Generator

Type an Indian listed company's ticker, get a 2–3 page investment memo in under
a minute. Every number in the memo is computed in Python and traceable to its
source; the AI model only writes the prose around those numbers.

See `PLAN.md` for the full build plan and `NOTES.md` for the design decisions.

**Status: Steps 2, 3 and 4 built** — all 10 test companies load, pass
validation, compute every ratio, and produce a DCF fair value range with a
sensitivity grid. Steps 5–9 to come. See the limitations below: the valuation
assumptions still need setting.

---

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows;  source .venv/bin/activate on Mac/Linux
pip install -r requirements.txt
```

## Adding a company

1. On [screener.in](https://www.screener.in), open the company and click
   **Export to Excel**.
2. Save the file into `data/<TICKER>/raw/`, e.g. `data/INFY/raw/Infosys.xlsx`.
   Create the folder if it is not there. Do not edit the file.
3. Add the company to `config/companies.yaml`.

## Running the data layer

```bash
python -m src.cli load INFY          # parse, validate, price and cache
python -m src.cli load INFY --no-prices
python -m src.cli load INFY --offline     # use cached prices, no download
python -m src.cli load-all                # every company in companies.yaml
python -m src.cli validate INFY           # re-run the checks only
python -m src.cli show INFY               # print the cleaned table
```

## Running the metrics engine

```bash
python -m src.cli metrics INFY            # ratios, from the cached data
python -m src.cli metrics-all
```

Growth, profitability, balance sheet, cash quality and valuation ratios for
each of the last 5 years, cached as `metrics.json` and `metrics.csv`. Every
metric carries its formula, the inputs that produced it and its source, so any
figure can be checked by hand:

```
roe_fy26  ROE  31.2%  "Net Profit / Average Equity x 100 (average of FY25 and FY26 equity)"
          inputs: net_profit=29440.0; average_equity=94335.0
```

A ratio that is not meaningful shows `n/m` with the reason, never a misleading
number — a CAGR out of a loss-making year, interest coverage with no interest
cost, ROE on negative equity.

Some figures are not in the Screener export at all (minority interest,
exceptional items). Those live in
[config/manual_figures.yaml](config/manual_figures.yaml), typed in from annual
reports with a source for each, and the validation report says which ones are
missing and what that weakens.

`load` prints the 5-year table, the price snapshot and the result of every
validation check, then caches everything under `data/<TICKER>/clean/`. The exit
code is 1 if a fatal check failed.

## Running the tests

```bash
python -m pytest -q
```

The tests build their own fake Screener file, so they need no company data and
no network connection.

## What the data layer produces

```
data/<TICKER>/raw/<your download>.xlsx    what you downloaded
data/<TICKER>/clean/financials.csv        the cleaned 10-year table
data/<TICKER>/clean/financials.json       what the later steps read
data/<TICKER>/clean/prices.csv            daily closes from yfinance
data/<TICKER>/clean/price_snapshot.json   price, market cap, 52-week range
data/<TICKER>/clean/validation.json       every check, with its numbers
data/<TICKER>/clean/manifest.json         source file, SHA-256, dates
```

One row per financial year, all figures in ₹ crore, with the source and the
date attached to every row. Anything computed rather than read off the sheet
(EBITDA, total equity, capex) carries the formula used.

## Validation

No memo is generated unless all four checks pass:

| Check | What it catches |
| --- | --- |
| PBT − Tax = Net Profit | Rows read off the wrong line, or an edited file. A steady residual is accepted as minority interest in partly-owned subsidiaries (L&T runs at 15–17% every year) and recorded; a one-off or erratic gap still fails |
| No missing years | A gap in, or fewer than, the 5 years the memo needs |
| Units are ₹ crore | Figures in rupees or millions; a share count in the wrong unit |
| No sudden 10× jumps | Units mistakes dressed up as growth |

Two further checks are warnings — reported, but they do not block the memo,
because in each case the data may be right and only unusual:

| Warning | What it means |
| --- | --- |
| EBITDA + Other Income − Depreciation − Interest ≈ PBT | A gap usually means exceptional items are sitting in the P&L |
| Derived capex positive and ≤ 3× depreciation | Capex is derived from the change in fixed assets, so anything that moves the asset base without cash being spent looks like capex — leases arriving under Ind AS 116 in FY20, an acquisition (HUL FY21, 43.9×), or a disposal showing up as negative capex (L&T FY26, −₹8,102 cr). Those years' free cash flow is unreliable |

If a check fails, the CLI prints which one, the numbers behind it, and why it
matters — and refuses to go further. `NOTES.md` explains the tolerances.

## Running the valuation engine

```bash
python -m src.cli value INFY              # DCF, peers and sensitivity
python -m src.cli value INFY --no-peers
python -m src.cli value-all
```

Three DCF scenarios (bear / base / bull), a peer multiple comparison, and a
sensitivity grid of fair value across discount rate and terminal growth. Every
projected year is printed with its growth, revenue, free cash flow, discount
factor and present value, so the whole DCF can be checked line by line against
a spreadsheet — and is cached as `dcf_base_case.csv`.

It also runs the DCF backwards: **the discount rate at which the model would
agree with today's price**, and the beta that implies.

```
price 2,667.10
fair value   bear 1,206   base 1,727   bull 2,472
upside to base case: -35.2%
the price implies a cost of equity of 10.7% (beta 0.56) against our 13.8%
```

That line matters more than the fair value, because it turns a conclusion you
cannot argue with into an assumption you can.

### The valuation assumptions are yours to set

`config/assumptions.yaml` ships with a risk-free rate of 6.8%, an equity risk
premium of 7.0%, terminal growth of 5% and **no company betas**, so every
company is discounted at 13.8%. On those settings all ten test companies come
out overvalued, which says more about the assumptions than the market — see
`NOTES.md` for the diagnosis. Set the betas and check the two rates before
treating any fair value as an answer.

## Known data limitations

Some data is right but not comparable — a demerger, a recent listing, a peer
group of mismatched sizes — and no automated check can catch that. Those are
recorded per company in [config/data_caveats.yaml](config/data_caveats.yaml)
and printed in the memo's sources section, for the company **and** for every
peer it is valued against.

## Project layout

```
config/     all assumptions: thresholds, rates, row labels, peers, companies,
            caveats, and hand-entered figures from annual reports
src/        fetch (data layer), clean (parse + validate), schema (pydantic),
            metrics (ratios), valuation (DCF + peers), cli
tests/      pytest, using a fake Screener file - 186 tests, no network
data/       cached raw and cleaned data, one folder per company (not in git)
```

`PROBLEMS.md` records the bugs found while building this and what each one
taught — most of them cases where the code ran fine and the numbers were wrong.

## Disclaimer

Educational project. Not investment advice. The author is not a SEBI-registered
research analyst.
