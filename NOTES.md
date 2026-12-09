# Design notes

A running log of decisions and the reason for each one.

---

## Current status (9 December 2026)

### Built and working

**Step 2, data layer** — all 10 companies parse from their Screener exports,
pass validation and cache to `data/<TICKER>/clean/`. Nine validation checks:
four fatal (PBT−Tax identity, no missing years, ₹crore units, no 10× jumps) and
five warnings (P&L bridge, derived capex, exceptional items, minority interest
supplied, reporting periods, abnormal CAGR base year).

**Step 3, metrics engine** — every ratio for each of the last 5 years, each
carrying its formula, inputs and source. Independently verified by the user:
180 values recomputed from the raw files, all within 0.1%.

**Step 4, valuation engine** — two-stage DCF (5 explicit years, 5 fade years)
with a value-driver terminal value, three scenarios, a sensitivity grid, peer
multiples, and three reverse-DCF outputs (implied cost of equity, implied
growth, implied runway at two paces). Beta computed from 3 years of weekly
returns against the Nifty 50 with the Blume adjustment. INFY's DCF reproduced
exactly by the user (TV ₹768,489 cr, FV ₹1,146 — note that was before the
country-risk fix). All ten re-valued 9 Dec on cached prices; the current
results are in "Where the ten companies stand" below. (An earlier "current FV
₹1,374" for INFY written here was stale: re-running the pre-session code on
the same data gives ₹1,394, the figure the current code gives.)

**L&T sum-of-the-parts** — complete, on confirmed annual report figures. Run
with `python -m src.cli sotp LT --live-prices`. Base case, 20% holding
discount: **₹2,106 a share against ₹4,155 (−49.3%)**, or ₹2,248 on the
OCF − capex sensitivity. Revenue reconciliation WARNs (parts 21.3% short of
the group, as expected). Details in "L&T core DCF" below.

**Step 5, red flags and scorecard**: eight rules, five pillars, a verdict for
all ten. Run with `python -m src.cli score-all` (add `--details` for every
band). See "Step 5" at the end of this file. The verdict rule was **revised
after the first run** (ten Holds), and five changes were decided before the
single re-run: INFY and TCS Buy, the other eight Hold.

350 tests pass (9 Dec 2026).

### Where the ten companies stand (9 Dec 2026, cached prices)

| | price | base FV | gap | our r | implied r | peers loaded |
| --- | --- | --- | --- | --- | --- | --- |
| INFY | 1,222 | 1,394 | +14% | 11.1% | 11.9% | TCS, LTIM (median P/E 23.2x) |
| TCS | 2,667 | 2,440 | −9% | 11.4% | 10.9% | INFY, LTIM (median P/E 21.8x) |
| HUL | 2,253 | 816 | −64% | 10.9% | none | NESTLEIND only |
| Nestlé | 1,306 | 322 | −75% | 11.7% | none | HINDUNILVR only |
| Maruti | 13,625 | 5,809 | −57% | 13.1% | 8.2% | none |
| Eicher | 8,246 | 2,162 | −74% | 13.1% | 7.5% | none |
| Sun Pharma | 1,920 | 908 | −53% | 10.4% | 7.7% | CIPLA only |
| Cipla | 1,499 | 775 | −48% | 10.7% | 8.2% | SUNPHARMA only |
| L&T (consolidated DCF) | 4,155 | 1,194 | −71% | 13.2% | 8.7% | none |
| L&T (sum of the parts) | 4,155 | 2,106 | −49% | 13.2% | — | — |
| BEL | 409 | 96 | −77% | 13.6% | none | none |

All ten pass every fatal Step 2 check. INFY and TCS are the only companies
with a peer median (two names each, the minimum).

### Provisional, waiting on confirmation

Marked `provisional: true` in `manual_figures.yaml`, which prefixes their source
with PROVISIONAL everywhere it prints:

| | figure | needs |
| --- | --- | --- |
| Maruti treasury investments | ₹59,001 cr of ₹76,838 cr total | FY26 annual report investment note |

**Assumptions, not pending facts** (no document will confirm them, so they are
labelled ASSUMPTION rather than PROVISIONAL): L&T's 20% holding company
discount, always shown beside 0% and 30%.

Confirmed from the L&T FY26 annual report, and no longer provisional (each
cited to its page in `manual_figures.yaml`):
* exceptional items −₹7,121.73 cr, a separate line below EBITDA (p.498);
* the investments split (pp.496, 525–527, 530);
* listed holdings as exact share counts (Note 5, p.525);
* the 25.17% tax rate (Note 44, p.555);
* the impairment's nil tax effect (Note 44, p.555);
* Hyderabad Metro's ₹1,400.00 cr in assets held for sale, counted as cash-like
  (balance sheet p.496, Note 39 p.547);
* Nabha Power and Hyderabad Metro held for sale (consolidated Note 45,
  pp.678–679).

Also unverified but not provisional-flagged, because they are rates rather than
company figures: the ERP. The January 2026 figures (7.08% ERP, 1.87% default
spread) are kept. Damodaran's July 2026 update lowered the mature-market ERP to
about 4.20% and tightened default spreads, so India's ERP is probably slightly
lower, but the India figure is not confirmed. The config note now reads "July
2026 update not applied: likely small reduction in ERP; confirm from
Damodaran's July country-risk spreadsheet".

### Open decisions

1. ~~**Sun Pharma's minority interest.**~~ Entered 9 Dec from the Q4 FY26
   consolidated results: ₹309.65 cr (FY26) and ₹267.93 cr (FY25). That is
   **immaterial**: 0.4% of owners' equity of ₹83,570 cr, and FY26 profit to
   NCI of ₹29.2 cr is 0.25% of owners' ₹11,479 cr. FY22–FY24 are not in that
   filing and are left out, not guessed, so the check still warns for those
   three years. The effect on ROCE is a rounding error either way.
2. ~~**The tax effect of L&T's standalone exceptionals is undisclosed.**~~
   Resolved 9 Dec: the core starts from EBIT and is taxed at the statutory
   25.17%, confirmed in Note 44 (p.555). Neither the exceptionals nor their
   tax effect enter the core. The impairment's tax effect is in fact nil (no
   DTA recognised, ₹1,513.35 cr).
3. **Peer Screener exports are mostly not downloaded.** INFY and TCS now
   have a median (each other plus LTIM, added 9 Dec). The other eight have
   none: HUL, Nestlé, Sun Pharma and Cipla see only one loaded peer each,
   Maruti, Eicher, L&T and BEL none. Their fourth Step 5 valuation signal
   cannot score until the exports arrive.
4. **Eight of ten companies remain 48–77% below the market price.** Agreed not
   to tune this further; it is reported, not smoothed.

5. ~~**Labour Codes location**~~: resolved. The standalone P&L (p.498) shows
   both exceptional charges on a separate line below "Profit before
   exceptional items and tax", so FY26 EBITDA is clean.
6. ~~**Hyderabad Metro remainder.**~~ Resolved 9 Dec. Note 39 (p.547)
   confirms ₹1,400.00 cr in assets held for sale. The equity of ₹7,412.99 cr
   went to the ₹6,013.00 cr impairment plus this ₹1,400.00 cr. It is counted as
   cash-like under its own label (+₹10 a share). The rest of Note 39's
   ₹1,599.11 cr, the SuFin carve-out, moved to a wholly owned L&T subsidiary on
   1 April 2026, so it stays in the group and is not counted.
7. **InvITs as treasury.** The ₹6,577.43 cr of InvIT units are counted as cash
   on your instruction, but shown as their own line. They are market-priced
   and less liquid than the bonds and bills beside them, and worth ₹48 a share
   of the result.

### The exact next step

**Step 5 is revised and re-run, waiting for review** before Step 6.

---

## Step 2: Data layer

### Parsing the Screener.in export

**Row labels live in `config/screener_map.yaml`, not in Python.**
The parser scans the Data Sheet for section headings (`PROFIT & LOSS`,
`BALANCE SHEET`, `CASH FLOW:`, `DERIVED:`) and reads each section's own
`Report Date` row to learn which column is which year. So if Screener renames a
row or shifts a column, only the YAML changes. Each field lists several
spellings and the first one found wins.

**Each section keeps its own date row.**
The export also has a `Quarters` block whose `Report Date` row holds quarter
ends. Keeping dates per section stops a quarterly figure being read as an
annual one. There is a test for this.

**Only the first row with a given label in a section is kept.**
The real export repeats `Total` inside the balance sheet. First-one-wins is
enough because no field we need is a repeated label.

**Financial year naming.** A year ending 31-Mar-2026 is FY26. The rule is in
config (`fiscal_year_end_month: 3`): a period ending in or before March belongs
to that year's FY, anything later to the next one.

### Fields that have to be computed

Screener's Data Sheet does not contain all 14 columns of the Step 2.2 schema.
Anything computed is recorded in the row's `derived` dict with the formula used,
so the memo can show the working.

| Field | How it is obtained | Why |
| --- | --- | --- |
| `ebitda` | `Sales − (sum of the operating expense rows)` | The export has no EBITDA row. This is how Screener itself computes Operating Profit. Other Income is deliberately excluded, so EBITDA stays an operating number. `Change in Inventory` is summed with whatever sign the file gives it, which is the convention the file's own totals follow. |
| `total_equity` | `Equity Share Capital + Reserves` | The export has no net worth row. |
| `capex` | `(Net Block + CWIP) this year − (Net Block + CWIP) last year + Depreciation this year` | The export has no capex row. If a file does have one (`Fixed assets purchased`), that is used instead and nothing is derived. |
| `shares_outstanding` | `Adjusted Equity Shares in Cr` from the DERIVED section, else `No. of Equity Shares` | The DERIVED figure is adjusted for splits and bonuses, so a 10-year series stays comparable. Without that, a 1:10 split looks like a 90% collapse in EPS. |

**The oldest year's capex stays `None`.**
The derivation needs the previous year's fixed assets, and the year before the
file starts is not in the file. `None` is honest; a zero or a copy of the next
year's number would be invented data. `free_cash_flow` is `None` in that year
too. The metrics engine must handle this.

**Tax reported as a percentage is converted, and the conversion is logged.**
Most exports give Tax as an amount in ₹ crore, a few as a percentage of PBT.
The parser decides which it is by counting the years in which each reading
satisfies `PBT − Tax = Net Profit`, and converts with
`Tax = PBT × Tax% / 100` only if the percentage reading wins. The note appears
in `table.notes` and in the cache manifest, so the repair is never silent.

**A year with gaps is dropped, never filled.**
If a year is missing any field the memo needs, that year is left out and the
reason is recorded in `table.notes`. The missing-year check then decides
whether what is left is still usable. No gap is ever interpolated.

**A missing row stops everything.**
If a row listed in `required_fields` is absent, `build_financials` raises
`DataFileError` naming the field and the spellings it looked for. There is no
fallback path that guesses.

### Validation (2.3)

The four required checks are **fatal**: if one fails, `report.ok` is `False`
and no memo may be generated. Each check returns the triggering numbers in
`details` as well as a plain-English message, so the app can show both.

| Check | What it catches |
| --- | --- |
| `pbt_minus_tax_equals_net_profit` | Columns read off the wrong row, or an edited file. Tolerance is `max(2 ₹cr, 2% of net profit)`, because Screener rounds and small lines (share of profit from associates) can sit between PBT and net profit. |
| `no_missing_years` | Fewer than 5 usable years, or a gap in the 5-year window. |
| `units_are_rs_crore` | Figures not in ₹ crore. |
| `no_sudden_jumps` | A year-on-year change above 10× (or below 1/10×), which is nearly always a units mistake rather than real performance. |

**The units check has two parts.** A revenue band is a weak test on its own, so
it is paired with an identity that must hold exactly:
`Equity Share Capital (₹cr) / Shares (cr) = Face Value (₹/share)`.
That catches a share count given as an absolute number — the error that would
otherwise silently destroy every per-share figure in the memo, while leaving
every year-on-year ratio looking perfectly normal.

**The jump check ignores values below ₹25 crore.** A move from ₹0.5 cr to
₹8 cr is a 16× jump and perfectly ordinary. Without a floor the check would
cry wolf on small lines.

**The P&L bridge is a warning, not a blocker.**
`EBITDA + Other Income − Depreciation − Interest` should be close to reported
PBT. Exceptional items legitimately break it, and Screener does not always
break them out, so failing it would block real companies. It is reported
(`WARN`) and recorded in the manifest, because a large gap means EBITDA is
carrying something unusual and is worth a look before trusting the margin.
Warnings never set `report.ok` to `False`.

**Why checks are separate functions.** Each check is its own function taking
`(table, assumptions)` and returning a `CheckResult`, so a test can fire one
check at a broken table and assert on just that result. `validate_financials`
runs all of them — it does not stop at the first failure, so you see every
problem in one pass.

### Cache (2.4)

```
data/<TICKER>/raw/<whatever you downloaded>.xlsx     <- you put this here
data/<TICKER>/clean/financials.csv                   <- readable in Excel
data/<TICKER>/clean/financials.json                  <- what later steps read
data/<TICKER>/clean/prices.csv
data/<TICKER>/clean/price_snapshot.json
data/<TICKER>/clean/validation.json
data/<TICKER>/clean/manifest.json
```

**The newest `.xlsx` in `raw/` wins**, so re-downloading a company just works.
Excel's `~$` lock files are skipped.

**The manifest records a SHA-256 of the source file** plus the download date and
the parse date. A cached memo can therefore be traced to one exact download,
which matters when the memo is the thing being judged.

**`source` and `fetched_on` sit on every row, not just the table.** Step 6 cites
figures one at a time, so provenance has to travel with the figure.

**The validation report is written before the error is raised.** `load_company`
always saves `validation.json`, then raises `DataValidationError`. The app can
then show which check failed without re-running anything.

**Prices are not downloaded when the financials fail validation.** No memo is
coming, so there is no reason to hit the network.

### Prices

**yfinance for prices only.** Its Indian financial statements are patchy; its
price history is good. Financials come from the Screener export.

**52-week high and low are computed from the downloaded history**, not taken
from Yahoo's summary fields, so they can be recomputed and checked like every
other number.

**Market cap = close × shares outstanding.** Shares are in crore and the price
is in ₹, so the product is already in ₹ crore — the same unit as everything
else. Yahoo's own `marketCap` is not used: it would be a number in the memo
that our own data cannot reproduce.

**`--offline` and a cache fallback.** With `--offline` the cached `prices.csv`
is used. If a live download fails but a cache exists, the cache is used and the
snapshot's `source` says so. With neither, it raises — a memo with no price is
not a memo.

**`price_is_stale` is advisory.** Staleness is reported, not fatal; a weekend or
a holiday is not a data error.

### Testing

**The tests build their own fake Screener file; they never read real company
data.** `tests/conftest.py` writes a workbook shaped like the real export —
same section headings, the `Quarters` trap, the repeated `Total` labels — filled
with made-up numbers that are internally consistent (`PBT − Tax = Net Profit`,
`EBITDA = Sales − expenses`, `Equity Share Capital / Shares = Face Value`).
Tests then break one thing at a time and assert that exactly the right check
fires. This keeps the suite fast, offline, and independent of which companies
you have downloaded. The fake numbers are only ever used by tests, never by the
app.

**The tests load the real `config/` files**, so the thresholds that ship are the
thresholds under test.

### Environment

Running on Python 3.14 in `.venv`. The plan says 3.11+; everything installed
from wheels with no build step (pandas 3.1, pydantic 2.14, openpyxl 3.1,
yfinance 1.8).

### What the first real export changed (Infosys, 8 Dec 2026)

The labels in `screener_map.yaml` were right. The *shape* of the file was not,
and the first real run found four things no fake file would have shown.

**1. The DERIVED block has no `Report Date` row.** It borrows the year columns
from the grid above it. The parser required every section to carry its own
dates, so every row in DERIVED was unreadable — including
`Adjusted Equity Shares in Cr`, the one we most want. It silently fell back to
`No. of Equity Shares`, which Screener reports as an **absolute count**
(2,285,655,150), so the share count was out by 10⁷ and market cap would have
been nonsense. Fix: `fallback_date_section: profit_loss` in config; a section
with no dates of its own borrows them. The year columns are the same across
every section — verified on the real file (all sections use columns 2–11).

**2. The unit test that caught it was the right one.** The revenue band alone
would have passed — revenue was fine. It was
`Equity Share Capital / Shares = Face Value` that failed, which is why that
identity is in the check. Belt and braces: `fix_share_units_if_needed` now
derives the scale from that identity and converts, so even an export without the
DERIVED row produces a correct share count instead of a silent 10⁷ error.

**3. The face value identity only holds in the latest year.** Screener restates
the adjusted share count for later bonuses and splits, but leaves
Equity Share Capital as it was reported. Infosys' 1:1 bonus in FY19 breaks the
identity in FY17–FY18 (₹1,144 cr / 459.39 cr = ₹2.49, not ₹5). So the check
tests the latest year only, where there is nothing left to restate for. The
revenue band still runs on all five years.

**4. Blank is not missing.** `Interest` and `Borrowings` have values only from
FY20: Infosys had no borrowings until Ind AS 116 put leases on the balance
sheet. Treating those blanks as "data missing" dropped FY17–FY19 — three good
years thrown away. Fix: `blank_is_zero` in config lists the fields where an
empty cell means nil (interest, debt, inventory, CWIP, dividend), filled before
anything decides a year is unusable, and recorded in the notes. Crucially this
applies **only to rows that exist**: a row absent from the file still fails
loudly, because that means the export changed shape.

**5. `COMPANY NAME` is a label/value pair**, so the name was being read as the
literal string "COMPANY NAME". Invisible for the ten companies, because
`companies.yaml` supplies the name — but every peer would have been called
"COMPANY NAME" in its own memo.

Also picked up: Screener's `PRICE:` row (the share price at each year end) is
now parsed into `year_end_price`, which Step 4 needs for "P/E vs its own
history" and which cross-checks the yfinance series.

**Cross-check that the share fix is right:** the export's own
`Market Capitalization` cell says ₹499,330 cr. Price × our share count gives
₹498,393 cr — 0.19% apart, the difference being the FY26 year-end count against
today's. Two independent sources agreeing is worth more than either alone.

### What the other nine exports changed (8 Dec 2026)

Infosys passed everything, which turned out to be luck: it is a services
company with no inventory and no minority interest, so it could not show either
of the two biggest errors. Running all ten found three more things.

**1. `Change in Inventory` must be SUBTRACTED, not added.** The row holds the
*increase* in inventory over the year, and goods made but not sold are not a
cost of this year's sales, so it reduces operating expenses. Adding it
understated EBITDA by twice the figure.

This was measured, not guessed. For every company and year, EBITDA was compared
with the figure implied by the file's own PBT
(`PBT + Depreciation + Interest − Other Income`):

| | error adding | error subtracting |
| --- | --- | --- |
| 40 manufacturer-years | up to **31.8%** (Cipla FY22) | **0.0%**, every year |
| Infosys, TCS | 0.0% | 0.0% (no inventory row) |

Maruti FY26 was out by 21%, BEL by 15–23% in every year. The sign now lives in
config as `expense_fields.subtract_labels`, and EBITDA reconciles exactly to
reported PBT for all ten companies — so the P&L bridge check went from firing on
six of ten to firing on none. That is what it should have been all along: an
exact identity, where a warning now means a real exceptional item.

**2. A blank expense cell means nil, not "year unusable".** TCS reports
`Change in Inventory` in FY17 only, and `Power and Fuel` not at all. The old
all-or-nothing rule (total a year only if every expense row has it) dropped
nine of TCS's ten years. Now a blank cell counts as zero provided at least one
expense row has a value that year; a year with no expense rows at all still
gets no EBITDA rather than having it set equal to Sales. The P&L bridge is the
safety net: if a blank was really missing data, EBITDA would stop reconciling.

**3. `PBT − Tax = Net Profit` is false for consolidated groups.** Screener's
"Net profit" is after minority interest and after the share of profit of
associates; PBT and Tax are before. So the identity cannot hold for a group with
partly-owned subsidiaries:

| | residual as % of after-tax profit |
| --- | --- |
| L&T (LTIMindtree, LTTS, L&T Finance) | 15.0, 17.1, 16.1, 15.0, 16.1 — every year |
| Sun Pharma (Taro) | 3.9, 1.0, 0.8, 0.5, 0.7 |

Both were failing, and both are correct data. Loosening the tolerance to 20%
would have made the check useless, so instead the residual is now judged on
whether it **behaves like ownership or like a mistake**: same sign in at least
`min_consistent_years` of the window, and never more than
`max_minority_share` (30%) of after-tax profit. L&T's dead-steady 15–17% passes;
a one-off gap, a sign flip, or anything larger still fails. Tested both ways.

This is a deliberate departure from the plan's "PBT minus tax equals net profit
(within rounding)", which assumes no minority interest. The alternative was
rejecting L&T's perfectly good data forever.

The residual is also now **kept** rather than just tolerated, as
`minority_and_associates` (= `PBT − Tax − Net Profit`) on every row, because it
is needed later: L&T's ₹3,075 cr in FY26 is profit that does not belong to L&T
shareholders.

**Open question for Step 3:** ROE is `Net Profit / Average Equity`, but net
profit is attributable to the parent's shareholders while
`Equity Share Capital + Reserves` may or may not include the minority share,
depending on how Screener builds the row. For L&T that is a ~16% question. Worth
checking against L&T's annual report before trusting its ROE.

### Derived capex can be an accounting illusion

Infosys FY20 derived capex comes out at ₹10,538 cr against depreciation of
₹2,893 cr. It is not spending: Ind AS 116 moved leased offices onto the balance
sheet in FY20 and Net Block jumped. The derivation
(`ΔNet Block + ΔCWIP + Depreciation`) cannot tell that from a factory being
built, and free cash flow for that year is overstated by several thousand crore
— which would flow straight into a DCF.

So `check_derived_capex_is_plausible` flags any year where derived capex exceeds
`max_capex_to_depreciation` (3.0, in config) times depreciation. It is a
**warning**, not fatal, for two reasons: a genuine large build looks identical,
and the figure is still the best available. But the memo has to say the year's
FCF is unreliable rather than quietly average it into a projection. Only
*derived* capex is tested — a figure read from a real cash flow row is actual
spending, however large. Every year in the table is checked, not just the
5-year window, because Step 3 reads the longer history.

It also flags **negative** derived capex, which means the asset base shrank —
disposals or a demerger, not spending. L&T FY26 comes out at −₹8,102 cr, which
would otherwise inflate that year's free cash flow by the same amount.

Across the ten companies it fires on 9 of 10, and every hit is a real event
rather than noise:

| | flagged | what happened |
| --- | --- | --- |
| Infosys, TCS, L&T | FY20 | Ind AS 116 leases arriving on the balance sheet |
| Hindustan Unilever | FY21 (43.9x) | the GSK Consumer / Horlicks merger |
| L&T | FY26 (negative) | asset base shrank — disposal or demerger |
| Nestle, Maruti, Eicher, Cipla, Sun Pharma | one or two years each | acquisitions and large builds |

Only BEL is clean in every year. A check that fires on 9 of 10 companies would
normally be too noisy to be useful, but here each hit marks a year whose free
cash flow genuinely should not be averaged into a DCF — which is exactly what
Step 4 would otherwise do.

## Step 2.5: figures the export does not contain

`config/manual_figures.yaml` holds numbers typed in from annual reports, keyed
by ticker and FY, **each with its own source**, which is printed in the memo
beside any ratio computed from it (`FinancialYear.field_sources`). Two fields so
far, both needed before Step 3 could be right:

**`minority_interest`** — non-controlling interests on the balance sheet.
Confirmed against L&T FY24–FY26: Screener's `Equity Share Capital + Reserves`
equals net worth attributable to owners exactly (86,359 / 97,656 / 109,290 cr)
and minority interest (16,190 / 17,748 / 19,241 cr) is **not** in it, so

* **ROE needs no fix.** Net profit is attributable to owners and so is equity;
  the two match.
* **ROCE does.** EBIT includes all of a partly-owned subsidiary's operating
  profit while equity includes none of the minority's net worth, so capital
  employed must be `Equity + Debt + Minority Interest`. For L&T FY26 that moves
  ROCE from 13.6% to **12.6%**.
* **EV does too**: `Market Cap + Debt − Cash + Minority Interest`.

**`exceptional_items`** — the amount inside reported net profit, signed as it
hits profit. Reported profit stays the basis for ROE and EPS, matching the
company's own return-on-net-worth definition; the entry exists so the memo can
say the year was distorted. L&T FY26 is −1,154 cr, 7.2% of net profit.

**Nothing here can be discovered from the file.** With the expense signs fixed,
Screener's PBT reconciles *exactly* from the Data Sheet rows, so there is no
residual from which an exceptional item could be inferred — it is genuinely not
in the export. Hand entry with a citation is the only honest route, and a
missing entry is reported rather than assumed to be zero.

### Deciding when a company has minorities

`check_minority_interest_supplied` has to know whether a company's minority
interest matters before asking for it. The signal is the Step 2 residual
(`PBT − Tax − Net Profit`) as a share of net profit, measured across the ten:

| | residual, share of net profit |
| --- | --- |
| L&T | 17.6–20.6% every year |
| Sun Pharma (Taro) | 4.1% at its largest |
| Cipla | 1.7% at its largest |
| Infosys, TCS, HUL, Nestlé, Maruti, Eicher | 0.00–0.50% |
| BEL | −0.6 to −1.9% (**negative**) |

The threshold is set at 1% of net profit, which separates the three groups
cleanly. The first version reused the ₹2 cr rounding tolerance and flagged all
ten companies — useless. **Only positive residuals count**: BEL's is negative,
which is the share of profit of associates being *added* below the tax line
(its JVs), and that needs nothing added to capital employed. ROCE and the check
share one helper, `minority_share_of_profit`, so they can never disagree.

Once a company is known to have minorities, the check asks for **every** year in
the window, not just the years whose share happened to be large: minority
interest sits on the balance sheet in all of them.

## Step 3: Metrics engine

**Every metric is a `Metric` carrying value, unit, formula in words, the inputs
that produced it, and its source.** The memo can therefore print any figure as a
sum the reader can redo by hand, which is the whole claim of the project. A
`fact_id` (`roe_fy26`) is derived from key plus period, ready for Step 6 to cite.

**"Not meaningful" is a first-class answer.** `value=None` plus a `note` saying
why, displayed as `n/m`. The plan asks for this on CAGR from a loss; it applies
more widely, and each case is a real situation rather than a bug:

| Ratio | n/m when | Why a number would be worse |
| --- | --- | --- |
| Any CAGR | either end ≤ 0 | A root of a negative number is not a growth rate, and growth "from" a loss means nothing |
| Interest coverage | interest = 0 | Coverage is unbounded. Infosys FY17–FY19 had no interest cost at all; a huge number here would be averaged into a Step 5 pillar score |
| ROE, D/E, P/B | equity ≤ 0 | A return on negative net worth has no meaning |
| Cash conversion | net profit ≤ 0 | The sign of cash over a loss says nothing about cash quality |
| P/E | loss | There are no earnings to price |
| Free cash flow | capex unknown | The oldest year has no previous fixed assets to difference |

`safe_divide` centralises the "would this division mean anything" question so
each ratio does not re-implement it.

**ROE uses average equity**, `(opening + closing) / 2`, because profit is earned
across the year. The oldest year has no opening balance, so it uses closing
equity **and says so in the note** rather than silently changing basis.

**ROCE uses closing capital employed**, matching the plan's formula so it ties
to a hand-built spreadsheet. When minority interest is missing for a company
that has minorities, the metric's note says *overstated* — the number is still
the best available, but it is labelled.

**P/E is computed as market cap / net profit**, not price / EPS. The two are
identical, but going through market cap avoids rounding the per-share figures
twice.

**`historical_pe` uses Screener's own `PRICE:` row** (year-end price × shares /
net profit), which is what Step 4 compares today's multiple against. "Expensive"
then means expensive against the company's own history rather than against a
feeling.

**The engine never touches the spreadsheet.** It takes the validated table and
the price snapshot only, so no figure can reach a ratio without having been
through the Step 2 checks. The parser's warnings are copied into
`MetricSet.notes`, so the memo's workings explain oddities in the inputs as well
as in the ratios.

## Step 3.5: periods that are not years

Nestlé India moved its year end from December to March, so the period ending
March 2024 is **15 months**. Revenue of ₹24,394 cr sits between ₹16,897 cr and
₹20,202 cr: 44% growth then a 17% fall, neither of which happened. ROE came out
at 135.6% against 108.5% the year before, because 15 months of profit was being
measured against a balance sheet position on one date.

Four changes, all of which were needed:

1. **`period_months` on every row**, measured from the previous period end
   (`31-Dec-2022 → 31-Mar-2024` = 15). `None` for the oldest row in the file,
   which has nothing to measure from.
2. **A warning check** (`reporting_periods_are_normal_years`) on any period that
   is not 12 months *and* on any year end outside the expected month. The second
   half catches Nestlé's seven December years and will catch Siemens'
   September year end when its file arrives — the caveat I had written by hand
   is now found automatically.
3. **CAGR uses the years that actually elapsed between the two period-end
   dates**, not the difference between FY labels. Nestlé's FY21→FY26 is 5.25
   years; using 5 overstated the growth rate.
4. **Flows are annualised (× 12/15) wherever a ratio compares a flow with a
   position or with another period**, with the adjustment stated in the metric's
   note.

The fourth needed care about *which* ratios:

| | annualised? | why |
| --- | --- | --- |
| ROE, ROCE | **yes** | a flow against a balance sheet position |
| Debtor days | **yes** | the 365 assumes revenue covers a year |
| P/E, EV/EBITDA, dividend yield | **yes** | today's price against a period's earnings |
| CAGR, 1-year growth | **yes**, both ends | otherwise the period change becomes growth |
| EBITDA margin, net margin, cash conversion, interest coverage | **no** | both halves come from the same period, so the factor cancels |
| Free cash flow, net debt, EPS | **no** | level figures: a statement of what the period actually produced. The note says how long the period was |

Results on the real file: FY24 ROE 135.6% → **108.5%**, exactly matching FY23;
FY24 ROCE 143.1% → 114.5%; and the FY24→FY25 revenue "fall" of −17% becomes
**+3.5% real growth**, with ₹19,515 cr of annualised FY24 revenue shown in the
working.

What cannot be fixed, only flagged: Nestlé's pre-change years end in December
but are labelled by the following March, so its "FY20" ended three months before
every other company's FY20. That is in `data_caveats.yaml` and prints in the memo.

**The lesson worth keeping:** a row labelled as a year is not necessarily a year.
Time has to be modelled explicitly, not inferred from a label.

## Step 4: Valuation engine

### What the DCF does

Revenue grows along a path that **fades in a straight line** from the company's
own 5-year CAGR to an industry figure from config by year 5, held inside a cap
and floor. Free cash flow is a margin on that revenue. Each year is discounted
at a CAPM rate, a terminal value is taken on the final year's cash flow, and:

```
fair value per share =
  (PV of 5 years + PV of terminal − net debt − minority interest) / shares
```

**Minority interest is deducted**, for the mirror of the reason it is added when
computing EV from a market price: the projected cash flows belong to the whole
business, and lenders and the minorities in partly-owned subsidiaries have a
claim on them ahead of shareholders.

**The FCF margin excludes years whose capex failed Step 2's plausibility check.**
This is the payoff from that warning: Infosys FY20, HUL FY21 and L&T FY26 all
have free cash flow distorted by something that was not cash being spent, and
projecting from them would carry the distortion into the fair value. The
excluded years are named in the output. If too few clean years remain, the
margin falls back to all of them and says the fair value is weak.

**The terminal growth guard matters more than it looks.** `FCF × (1+g) / (r−g)`
goes negative the moment g exceeds r, which would quietly produce a negative
fair value. g is capped at `r − min_spread` and the capping is reported.

### The result that mattered: every company came out overvalued

First run across all ten: fair value below price for every single one, by 19%
to 83%. The plan's own Step 8 sense check asks for verdicts to spread out, so a
model that calls the entire Nifty 100 expensive is describing itself.

The arithmetic was verified by hand (Infosys: 178,650 × 1.122 = 200,448 of
year-1 revenue; terminal 43,145 × 1.05 / 0.088 = 514,795, discounted by
1.138⁵ = 1.9089 to 269,728; net *cash* of 13,025 correctly added). So the
problem is in the assumptions, and a **reverse DCF** locates it precisely.

### The reverse DCF

`implied_discount_rate` bisects for the discount rate at which the base case
equals today's price, and reports the beta that implies:

| | implied cost of equity | implied beta |
| --- | --- | --- |
| Infosys | 12.1% | 0.76 |
| TCS | 10.7% | 0.56 |
| L&T | 9.4% | 0.37 |
| Sun Pharma, Cipla | 8.0–8.3% | 0.17–0.21 |
| HUL, Nestlé, Maruti, Eicher, BEL | no rate above 7.5% explains the price | — |

This is the most useful line in the valuation, because it converts "our model
says the share is 19% expensive" into "the market is pricing a 12.1% cost of
equity against our 13.8%" — and the reader can judge an assumption, which is
possible, instead of a conclusion, which is not.

Infosys at 0.76 and TCS at 0.56 are entirely believable betas. The others are
not, which says the fault is in the projection rather than the discount rate for
those companies. Three specific causes, all of them the analyst's to settle:

1. **Beta 1.0 for everyone.** No betas are in config, so every company is
   discounted at 13.8%. That over-discounts defensives hardest, which is exactly
   where the biggest gaps are (Nestlé, BEL, HUL).
2. **Terminal growth of 5% against a 13.8% rate** gives a terminal multiple of
   `1.05/0.088` = 11.9× final-year free cash flow. No set of five-year
   projections with that terminal multiple will ever justify a 60× earnings
   consumer staple — which may be a legitimate conclusion, but it is a property
   of the assumptions, not a finding about the company.
3. **Only `Cash & Bank` counts as cash.** Maruti's free cash flow margin comes
   out at 3.2% and its balance sheet holds a large `Investments` balance that is
   effectively treasury. Counting it would raise the fair value materially — but
   `Investments` also holds strategic stakes (L&T's finance arm, BEL's JVs), so
   it cannot be treated as cash across the board. It needs a per-company
   decision from the annual report, like minority interest.

## Step 4.5: fixing the model, not the answer

The uniform "overvalued" verdict was treated as a model fault. Four changes,
and then whatever gap remains is reported.

### Beta is computed, not assumed

Three years of weekly returns against the Nifty 50, cached like any other price
series in `data/_index/`:

```
raw beta = covariance(company returns, index returns) / variance(index returns)
adjusted = 0.67 x raw + 0.33          (Blume)
```

Weekly rather than daily (~156 observations, far less noise) and the Blume
adjustment because a raw regression beta is a noisy estimate that reverts
towards 1 over time. Both betas are kept as metrics with the covariance,
the index variance and the observation count, so the regression can be checked.

The computed betas are plausible and they discriminate, which is the point:
defensives at 0.66–0.81 raw (HUL, Sun Pharma, Cipla, Infosys) against cyclicals
and capital goods at 1.10–1.25 (Maruti, Eicher, L&T, BEL). Beta resolution order
is: a hand-set entry in config, then the computed figure, then 1.0 — so a view
beats the regression and the regression beats a blanket assumption.

### The terminal value now charges for growth

The old `FCF × (1+g) / (r−g)` rewarded growth regardless of the return earned on
it. The value driver formula does not:

```
TV = NOPAT(n+1) x (1 - g / RONIC) / (r - g)
```

`g / RONIC` is the reinvestment rate: a company growing at g while earning RONIC
on new capital must put that share of its profit back in. The consequence worth
stating is that **a company earning exactly its cost of capital on new
investment gains nothing from growing** — there is a test asserting its value is
identical whether it grows at 5% or stands still.

RONIC defaults to the company's own average ROCE **capped at 25%**, because
above that we would be assuming a competitive advantage that never erodes, which
is the easiest way to make a DCF say anything you like. Infosys' 34.8% average
is capped to 25% and the capping is reported.

A **5-year fade stage** now sits between the explicit forecast and the terminal
value, with growth fading to 5.5% and the return on capital fading from the
company's current ROCE to RONIC. Two guards, both reported when they bite:
g must stay below r − 2%, and g must stay below RONIC (or the reinvestment rate
exceeds 1 and the company would have to reinvest more than it earns).

This also split the terminal value's share of the answer down: Infosys went from
77% of value in the terminal to 53%, across explicit 126,190 / fade 86,078 /
terminal 239,571.

### Investments

Screener's export has **one undifferentiated `Investments` row** — treasury
holdings and strategic stakes together — so "current investments count as cash"
cannot be implemented from the file. Nothing is counted as cash automatically.
`treasury_investments` in `manual_figures.yaml` takes the liquid part per
company with its annual report note, and `net_debt` nets it off.

Any company whose unclassified investments exceed 10% of market cap is named in
the output. Across the ten, exactly two trip it: **Maruti ₹76,838 cr (18% of
market cap)** and **L&T ₹68,377 cr (12%)**. Everyone else is under 8%.

### The reverse DCF is now a permanent output

Two numbers, both printed beside what the company has actually done:

* the **cost of equity** that makes the base case equal today's price;
* the **starting revenue growth** that does the same at the CAPM rate, with the
  ten-year average of the resulting path, held against the company's own CAGR.

One limitation found while using it: the implied growth search is bounded by
`growth_cap`, so for a company whose gap is in the cash flow margin rather than
in growth, no starting figure explains the price. The message says so explicitly
rather than returning a vague failure — Maruti's reads "every projected year is
capped at 20% by growth_cap, so raising the starting figure past that changes
nothing: the gap is in the cash flow margin or the balance sheet, not in growth".

### What changed, and what did not

| | price | FV before | FV after | gap before | gap after | beta | our r | implied r |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Infosys | 1,222 | 997 | 1,146 | −18% | **−6%** | 0.81 | 12.4% | 11.9% |
| TCS | 2,667 | 1,727 | 2,011 | −35% | **−25%** | 0.86 | 12.7% | 10.9% |
| Cipla | 1,499 | 508 | 637 | −66% | −57% | 0.73 | 11.8% | 8.2% |
| Sun Pharma | 1,920 | 716 | 751 | −63% | −61% | 0.69 | 11.5% | 7.7% |
| HUL | 2,253 | 588 | 678 | −74% | −70% | 0.77 | 12.0% | none |
| Maruti | 13,625 | 3,399 | 3,408 | −75% | −75% | 1.07 | 14.2% | 7.8% |
| Eicher | 8,246 | 2,144 | 1,871 | −74% | −77% | 1.07 | 14.2% | 7.5% |
| Nestlé | 1,306 | 239 | 274 | −82% | −79% | 0.87 | 12.8% | none |
| BEL | 409 | 70 | 83 | −83% | −80% | 1.17 | 14.9% | none |
| L&T | 4,160 | 1,560 | 915 | −62% | **−78%** | 1.10 | 14.4% | 8.6% |

**L&T got worse, and that is the value driver formula working.** Its ROCE is
12.6% against a cost of equity of 14.4%, so it earns less on capital than the
capital costs: growth destroys value, and the terminal value now says so where
the old FCF perpetuity rewarded the growth anyway. Whether the right response is
to accept that or to question the inputs (its minority interest, its ₹68,377 cr
of investments, the fact that a third of its profit comes from a finance
business a FCF model fits badly) is an analyst's judgement, not the model's.

**Two companies are now interpretable** — Infosys and TCS sit within 1.5 points
of cost of equity of the market, and their implied growth (9.5% and 11.7%) can
be held against their own history (12.2% and 10.2%).

**Eight remain far apart**, and per the instruction nothing further was adjusted
to close the gap. What is left is reported, not smoothed: Maruti and L&T need
their investments split; HUL, Nestlé and BEL are priced above anything a
cash-flow model with a 5.5% terminal growth rate can produce, which is a real
statement about what the market is paying rather than an error to be tuned away.

## Step 4.6: the discount rate was double counting country risk

A G-sec yield is **not** a riskless rate: it contains India's own default risk.
Damodaran's India ERP **already includes** the country risk premium. Using the
raw bond yield together with that ERP charges India's country risk twice.

Fixed by following Damodaran's own method, with the three inputs stored
separately because they come from different places and go stale at different
speeds:

```
riskless INR rate = 7.30% bond yield - 1.87% India default spread = 5.43%
r                 = 5.43% + beta x 7.08%
```

The bond yield was also stale (6.50% against 7.289% on 27 Nov 2026, ~7.38%
after the 4 Dec RBI decision). The two corrections partly offset: +0.80 on the
yield, −1.87 on the spread, so the net effect is about **−1.1 points of
discount rate** for a beta-1 company. Infosys went 12.4% → 11.2%.

Every rate now carries `_source` and `_as_of` in config and is copied into
`valuation.json` as `rate_sources`, so the memo can print where each came from.
The ERP entry also carries a note that Damodaran published a 1 July 2026 country
risk premium update, to be confirmed.

### The third reverse-DCF question: how long, not how fast

`implied_years_of_growth` holds the company's own 5-year growth rate and current
return on capital flat for N years, then applies the usual fade and terminal
value, and finds the N at which fair value reaches the market price. "The price
needs 17 years of 20% growth; the company has managed five" is a sentence an
analyst can argue with.

**It is more robust than the implied growth rate but not always answerable**,
and the reason is worth knowing: a runway only reaches an arbitrary price when
the sustained growth rate is **above** the discount rate. Below it, each extra
year is discounted harder than it grows, the sum converges to roughly
`FCF₁ / (r − g)`, and no length of runway gets past that ceiling. Five of the
ten have an answer; for the other five the message now says exactly this and
names the ceiling, which locates the gap in the cash flow margin or the balance
sheet rather than in growth.

## Step 4.7: provisional figures, and the growth window

### Provisional entries announce themselves

`manual_figures.yaml` entries may carry `provisional: true`, and the source is
then prefixed **PROVISIONAL** everywhere it is printed - in the metric's source
line, in the DCF working, in the memo. An unconfirmed figure cannot pass quietly
into a finished memo. Three entries are provisional today: Maruti's treasury
split, L&T's three subsidiary stakes, and L&T's holding company discount.

While adding these I created a **duplicate `LT:` key** in that file, which in
YAML silently discards the first block - L&T's minority interest and exceptional
items would have vanished with no error. Worth remembering: a duplicate mapping
key is not a YAML error, it is a quiet overwrite.

### The runway question needed the right growth rate

Maruti's and Eicher's 5-year revenue CAGRs both start from FY21, a
COVID-depressed base, and come out at 21% against 12-16% over longer windows.
Asking "how long must it sustain 21%?" when it has never sustained 21% is the
wrong question, so the runway now uses the **lowest** of the 3-year, 5-year and
full-file CAGRs, and says which it used.

That needed a full-file CAGR metric (`revenue_cagr_full`). Note it is the
longest span the *file* allows - nine years for a ten-year export - not a
10-year CAGR, and it is labelled with its actual span.

**The two goals are in tension, and the data shows it.** Using a rate the
company has actually sustained makes the runway question *less* answerable: the
lowest CAGR is usually below the discount rate, and below that the value
converges to a ceiling no runway can pass. Answerable for 8 of 10 on the 5-year
rate; 2 of 10 on the lowest. The conservative choice is the right one, but where
it has no answer the useful output is the ceiling, which the message now names.

### The abnormal-base check: calibration data

The check tests the CAGR base year two ways - against the prior year and against
the highest earlier year, both at 15%. Measured across the ten:

| | vs prior year | vs earlier peak | flagged | 5y CAGR − full-file CAGR |
| --- | --- | --- | --- | --- |
| Maruti | −7% | **−18%** | yes | 9.5 pts |
| Eicher | −5% | −11% | no | 7.5 pts |
| L&T | −7% | −7% | no | 4.7 pts |
| HUL | +18% | +18% | no | −1.2 pts |
| the other six | +2% to +12% | same | no | 0.3 to 1.0 pts |

So the level test catches Maruti and **misses Eicher**, which has the same COVID
problem. The two-step peak test was needed even for Maruti, whose fall arrived
as −12% then −7%.

The last column suggests a cleaner discriminator: the **gap between the 5-year
and full-file CAGR** separates Maruti (9.5) and Eicher (7.5) from everything
else (≤4.7, and six companies ≤1.0). A threshold around 5 points would catch
both without touching the others. Left as a question for the analyst rather than
changed unilaterally - and in practice the runway's lowest-CAGR rule already
handles Eicher whether the check fires or not.

## Agreed design for Step 5: the valuation pillar takes four signals

Decided before building Step 5, because it changes what the scorecard needs.

**The valuation pillar must not be scored on the DCF gap alone.** On our own ten
companies the DCF gap ranges from +12% to −77%, and most of that spread comes
from assumptions (terminal growth, the FCF margin, an unsplit investments line)
rather than from how expensive the share is. A pillar built on it would mostly
score the model.

Four signals instead, each scored on bands from config and **each shown with its
own contribution in the memo**, so a reader can see which one drove the score:

| Signal | What it asks | Why it is not redundant |
| --- | --- | --- |
| DCF gap | upside to base fair value | the absolute anchor, assumption-heavy |
| Reverse-DCF realism | implied growth and implied runway against what the company has actually achieved | assumption-light: compares the price with the company's own record rather than with our model |
| P/E vs own 5-year average | is it dear against its own history | catches re-rating, needs no peer data |
| P/E vs peer median | is it dear against its industry | catches a whole sector re-rating, which the previous signal cannot |

The second is the one worth having: it is the only signal that does not depend
on our terminal-growth assumption, and it is the one that reads as a sentence -
"the price needs 17 years of 12% growth; the company has managed 12% for nine".

Both P/E signals degrade gracefully: the own-history one needs
`historical_pe`, which we have from Screener's PRICE row, and the peer one needs
a peer median, which we refuse below two usable peers. A missing signal must
drop out of the average rather than score zero.

## Sum-of-the-parts for L&T: the listed stakes

The half that needs no modelling is built: stake x the subsidiary's market cap,
at 0%, 20% and 30% holding company discounts. The market's own price is the
right input for a listed stake, and nothing in it is our estimate - though it is
also the one figure in this project that cannot be recomputed from our data, so
the source travels with it.

Run of 9 Dec 2026, live Yahoo market caps, provisional November 2026 stakes:

| | stake | market cap (₹cr) | L&T's share (₹cr) |
| --- | --- | --- | --- |
| L&T Technology Services | 73.51% | 48,690 | 35,792 |
| L&T Finance | 65.93% | 67,328 | 44,390 |
| LTIMindtree (`LTM.NS`) | 68.6% | 134,811 | 92,481 |
| **total, no discount** | | | **172,662** |
| at 20% discount | | | 138,130 |
| at 30% discount | | | 120,864 |

Against L&T's own market cap of ₹572,250 cr (₹4,160 × 137.56 cr shares, 8 Dec),
the listed stakes are 30% of it gross, 24% after the 20% discount, or ₹1,004
a share.

**LTIMindtree failed on the first run** because its NSE symbol changed to LTM.
Every `LTIM*` / `MINDTREE*` / `LTI*` variant returned nothing. The per-subsidiary
`yahoo_symbol: "LTM.NS"` override fixed it. Cross-check: ₹134,811 cr against
₹126,139 cr from Value Research on 13 Nov 2026, 6.9% apart, which a month
of price movement explains. The hand-entered figure stays commented out in
`manual_figures.yaml` as the fallback.

### The standalone export was picking up consolidated manual figures

`load_financials(subfolder="standalone")` passed the company's whole manual
block to the parser. So the standalone FY26 row carried the **consolidated**
minority interest (₹19,241 cr) and the consolidated −₹1,154 cr exceptional
item. The confirmed standalone −₹7,121.73 cr under `standalone:` was never
read. A parent-only statement has no minority interest at all, so a core DCF
built on that row would have deducted ₹19,241 cr that does not exist. Fixed:
a standalone load reads only the `standalone:` block, and a test pins it.

### Screener nets the standalone exceptional into Other Income

The standalone P&L bridge passes in FY26 even with a ₹7,122 cr charge, and
Other Income collapses: ₹237 cr in FY26 against ₹4,521 cr in FY25 and ₹5,778
cr in FY24. So at least the ₹6,013 cr impairment sits in Other Income. Two
consequences for the core DCF:

* **EBITDA (₹12,648 cr) is likely clean; confirm from the annual report
  P&L.** The bridge alone cannot prove it: it is an identity across
  Screener's own rows, so it holds wherever a charge sits. But L&T's filing
  reports both charges (impairment −₹6,013.00 cr, Labour Codes −₹1,108.73 cr)
  as exceptional items. The Other Income collapse, ₹4,521 cr to ₹237 cr, is
  consistent with both sitting there. If the Labour Codes charge were in
  employee cost instead, FY26 EBIT margin would be understated by 0.7 points
  and the 5-year average the core uses by about 0.14 points, roughly 2% of
  core value.
* **Other Income is not usable as a run-rate.** It mixes subsidiary dividends
  (already valued in the stakes, so they must not be counted again) with the
  exceptional. The core projection should build from EBIT, not PBT. In that
  case the ₹6,013 cr PBT add-back only matters for the reported-profit
  comparison, not for the cash flows.

### L&T core DCF (built 9 Dec 2026)

`src/sotp.py`, run by `python -m src.cli sotp LT`. Writes `sotp.json` and
`sotp_core_base_case.csv` to `data/LT/clean/`.

```
equity value = core DCF equity                    standalone export, from EBIT
             + Σ stake x market cap x (1 - discount)
             + unlisted subsidiaries and JVs at book
core net debt = standalone debt - cash - treasury (from the split)
```

**The core starts from EBIT, and the explicit stage is built on NOPAT, not on
the cash-flow margin.** Every other company projects
`revenue x (OCF − capex) / revenue`. For the core that was not safe. The
export has one "Cash from Operating Activity" row and cannot show whether
dividends and interest received from subsidiaries are in it. If they were, the
stakes would be counted twice. So `run_dcf` got an `explicit_basis: "nopat"`
option:

```
FCF_t = revenue_t x EBIT margin x (1 − t) x (1 − g_t / ROIC)
```

With EBIT = EBITDA − Depreciation, Other Income cannot enter. **Decision
(9 Dec): keep the EBIT basis, and print the OCF − capex version as a one-line
sensitivity** (`cash_basis_sensitivity`): the base case re-run with only the
explicit stage switched. The margins are **6.5% over 5 clean years against
3.6% in year 1 on EBIT**, giving ₹1,950 against ₹1,808 a share. That gap is
either dividends counted in OCF or customer advances (OCF was ₹21,928 cr in
FY26 on ₹10,663 cr of EBIT). The EBIT basis is the conservative one.

**Core return on capital excludes the Investments row from capital.**
`core ROCE = EBIT / (Equity + Debt − Investments)`. On plain standalone ROCE
(9–12%) the core looks as if it earns less than its 13.2% cost of equity, but
almost half that capital is the subsidiary stakes. They earn no EBIT, and they
are valued separately at market. Core ROCE is 18.9–34.9% over FY22–FY26,
averaging 25.0% (exactly at the RONIC cap). FY26's 34.9% partly reflects
debt paid down to ₹12,658 cr and an E&C business funded by customer advances.

**Core tax rate is the statutory 25.17%** (section 115BAA: 22% + 10%
surcharge + 4% cess). Decision, 9 Dec. The first version averaged FY22–FY25
effective rates (19.8%), leaving out FY26 as distorted. But the parent's
effective rate is depressed by tax relief on subsidiary dividends, which is
income the core excludes, so it understates the tax on core EBIT. The rate is
in config (`core_tax_rate`) with its source. Whether L&T has opted for
115BAA is to be confirmed from the annual report, and the output says so on
every run. It cost ₹60 a share (₹1,868 to ₹1,808). The consolidated DCF is
unchanged.

**The investments split.** Three lines, each with a source:
`listed_subsidiaries_at_cost` (excluded, because it is valued at market),
`unlisted_subsidiaries_and_jvs` (at book), `treasury` (as cash). All null
today, so the whole ₹56,606 cr is valued at zero. `known_gaps` carries the
memo line "Unlisted subsidiaries and treasury investments valued at zero
pending annual-report split", and Step 7 must print it beside the figure.
Rules, all tested:
* a figure without a source is refused;
* parts adding to more than the row are refused;
* three filled lines that do not tie to the row within 2% are refused;
* a partial split values the missing lines at zero and says which.

The core also **refuses** a standalone table carrying `treasury_investments`,
the trap noted when the export was first loaded.

**No minority interest is deducted anywhere.** The parent has none. Listed
subsidiaries enter as L&T's stake only, and unlisted ones as the book value of
L&T's own investment. That made `minority_interest_of_unlisted_subsidiaries`
unnecessary, so it was removed from config. The core table's minority
interest is set to 0.0 with that reason as its source.

**Held-for-sale businesses.** Nabha Power and Hyderabad Metro are separate
subsidiaries, so their results are not in the standalone P&L at all. They are
excluded by construction, and nothing has to be subtracted. Each entry in
`exclude_from_core` now needs a `basis` saying how it is kept out. One
without a basis is printed as unconfirmed and added to the known gaps.

**Revenue reconciliation, one-sided** (decision, 9 Dec; replaces a symmetric
15% limit).
`gap = (consolidated − (standalone + LTIM + LTTS + LTF)) / consolidated`
* Parts above the group by more than 5% (`max_parts_above_consolidated`):
  **FAIL**, because something is counted twice.
* Parts below the group: **WARN**, and `known_gaps` carries the shortfall as
  "revenue of unlisted subsidiaries and eliminations, not separately valued".
* In between: pass. Intercompany sales between parent and subsidiaries can
  push the parts slightly above the group.

A symmetric limit would have failed L&T for the wrong reason. Falling short
is expected, because the unlisted subsidiaries are real and simply not valued
separately. Exceeding the group is the actual error the check exists to
catch. No "other subsidiaries" line is invented to close the gap.

The check is also fatal if any subsidiary's revenue is missing, or if the two
exports end in different years. On a fatal result the combined per-share
figure is withheld (`per_share: null` with the reason) and the CLI exits 1;
`--show-unreconciled` prints it, labelled UNRECONCILED. The same applies when
a listed stake could not be valued.

**Subsidiary revenue is read without the full schema.** It comes from the
subsidiary's own Screener export through `clean.read_revenue` (the revenue
row and its dates only), else from a sourced `revenue` entry in
`manual_figures.yaml`. Reason: L&T Finance is an NBFC. Its export may lack
receivables or the operating expense rows, and `build_financials` would
rightly refuse it, though its revenue is all this check needs. Tested with a
fake lender file: "Revenue" label, no expense rows, receivables blank. The
full parse refuses it and the revenue reader reads it. **Unknown until the
real file arrives:** whether Screener's revenue row for an NBFC is the same
measure L&T consolidates.

**No holding discount on unlisted subsidiaries** (decision, 9 Dec). Book
value is already conservative, so the discount applies to the listed stakes
only.

**Run of 9 Dec (cached prices, statutory tax; reconciliation not runnable,
so shown on request):**

| | core equity (₹cr) | 0% | 20% | 30% |
| --- | --- | --- | --- | --- |
| bear | 60,974 | 1,698 | 1,447 | 1,322 |
| base | 110,516 | 2,059 | **1,808** | 1,682 |
| bull | 188,906 | 2,628 | 2,377 | 2,252 |

Per share, against ₹4,160. Sensitivity on OCF − capex: ₹1,950. Core base
case: EV ₹115,630 cr (54% terminal), less net debt ₹5,114 cr. The
consolidated DCF gave ₹915 (stale: that was before the country-risk fix; it
is ₹1,194 today). The SOTP roughly doubles that and is still 57%
below the price, with the whole Investments row at zero. That is a named gap,
not an error.

**Final run of 9 Dec**, after Hyderabad Metro's ₹1,400.00 cr held for sale
was added as cash-like (live prices, LT at ₹4,155):

| | core equity (₹cr) | 0% | 20% | 30% |
| --- | --- | --- | --- | --- |
| bear | 91,641 | 1,995 | 1,745 | 1,620 |
| base | 141,290 | 2,356 | **2,106** | 1,981 |
| bull | 219,887 | 2,927 | 2,677 | 2,552 |

Core net cash ₹25,455 cr = the ₹24,055 cr below plus ₹1,400.00 cr held for
sale. Sensitivity on OCF − capex: ₹2,248. The earlier run follows.

**Run of 9 Dec, on confirmed figures** (live prices, LT at ₹4,153; all
three subsidiary exports loaded):

| | core equity (₹cr) | 0% | 20% | 30% |
| --- | --- | --- | --- | --- |
| bear | 90,246 | 1,983 | 1,734 | 1,609 |
| base | 139,902 | 2,344 | **2,095** | 1,970 |
| bull | 218,511 | 2,916 | 2,666 | 2,541 |

Sensitivity on OCF − capex: ₹2,237. How the base case at 20% is built:

| part | ₹ cr | ₹ a share |
| --- | --- | --- |
| core EV (55% terminal) | 115,847 | 842 |
| + core net cash: treasury 29,169 + cash 7,544 − debt 12,658 | 24,055 | 175 |
| = core equity | 139,902 | 1,017 |
| + listed stakes 171,760 x 0.8 | 137,408 | 999 |
| + unlisted subsidiaries, associates, JVs at book | 10,810 | 79 |
| **total** | **288,120** | **2,095** |

What moved it from ₹1,808: the treasury line (+₹212 a share) and the
unlisted line at book (+₹79), against slightly lower subsidiary prices. Each
stake is now `shares x price`. The implied stakes (73.51%, 65.93%, 68.52%)
agree with the provisional percentages, which is a cross-check on both.

**Revenue reconciliation: WARN.** Standalone 153,680 + LTTS 10,996 + LTF
17,914 + LTIM 42,308 = ₹224,897 cr, against consolidated ₹285,874 cr. The
parts are short by ₹60,977 cr (21.3%): revenue of unlisted subsidiaries and
eliminations, not separately valued. No double count. L&T Finance's export
turned out to use Screener's standard template ("Sales" row) and passes the
full parse; the revenue-only reader stays as a guard.

**Still 50% below the price.** Every remaining choice was made
conservatively: the EBIT basis over the cash margin, unlisted holdings at
book, a 20% holding discount, and the 21.3% of group revenue not separately
valued. The reverse-DCF view of that gap is a Step 5 input, not a reason to
tune anything here.

### Adjustments recorded before the core was built

All PROVISIONAL at the time:

* **FY26 standalone exceptional items −₹7,121.73 cr** pre-tax, confirmed
  (₹6,013.00 cr Hyderabad Metro investment write-down plus a ₹1,108.73 cr
  Labour Codes provision; an earlier draft had −₹7,168 cr). Kept under a
  separate `standalone:` block, because these are different numbers from the
  consolidated −₹1,154 cr and must not overwrite it.
* **₹6,013 cr added back to the core base year.** A write-down of an investment
  is not a cost of running the engineering business and does not repeat, so the
  base year the projection starts from excludes it - while reported profit
  keeps it. *Superseded:* the core starts from EBIT, which the impairment never
  touched (it sits in Other Income), so the add-back has nothing to act on. It
  stays in config for the reported-profit comparison only.
* **Nabha Power and Hyderabad Metro excluded from core cash flows**, both being
  sold, so their cash flows do not belong in a going-concern projection.

## Planned: sum-of-the-parts for L&T

L&T is the company the straight DCF fits worst, because a third of its profit
sits in partly-owned listed subsidiaries - including a lender, which this
pipeline excludes by design.

**The shape:**

```
equity value = DCF(core engineering business)
             + Σ (L&T's stake x subsidiary market cap) x (1 - holding discount)
             - core net debt
             - minority interest of the UNLISTED subsidiaries only
```

**The hard part is the core financials, not the arithmetic.** Consolidated
revenue and cash flow already include LTIMindtree, LTTS and L&T Finance, so a
DCF on consolidated figures plus the market value of those stakes counts them
twice. Three ways to get core-only figures, in order of preference:

1. **L&T's standalone Screener export.** Screener has a standalone/consolidated
   toggle, so this needs no new code - the file goes in a `standalone/` folder
   beside `raw/` and the existing parser reads it. Nearest thing to the core
   business, though it carries dividend income from the subsidiaries.
2. **Subtract the subsidiaries' own consolidated figures** from L&T's
   consolidated. We will have their Screener files anyway as peers, so this
   works as a cross-check on (1).
3. Segment figures hand-entered from the annual report, if neither of the above
   reconciles.

**Three traps to get right:**

* **Do not deduct minority interest twice.** Taking only L&T's stake in a listed
  subsidiary already excludes the minorities in it. The minority interest
  deducted from the core must therefore be the *unlisted* subsidiaries' share
  only - not the ₹19,241 cr consolidated figure.
* **Reconcile the parts.** Core revenue plus the subsidiaries' revenue should
  come back to consolidated revenue. That is a validation check, and it is the
  one thing that catches a double count.
* **The holding company discount is an assumption**, not a fact. It goes in
  config with the stakes, is printed, and the sensitivity grid should show the
  answer with and without it.

L&T Finance needs no DCF at all: it is valued at L&T's share of its market
price, which is the honest treatment of a lender inside a non-lender pipeline.

### Peers

Peers load through the same parser as the company, from
`data/<PEER_TICKER>/raw/`, with a lighter check set (`PEER_CHECKS`): only the
latest year is used for a multiple, so requiring five consecutive years would
reject a peer for no reason.

A median of fewer than `min_peers_for_median` names is not produced at all —
two numbers have no middle worth the name. Peers with no data are **listed with
the reason**, never silently dropped: Infosys currently shows a peer section
with TCS only and four lines saying which files are missing.

A peer whose year end is more than about three months from the company's is
flagged, which is the Siemens problem made automatic.

### A pydantic trap worth remembering

`compare_with_peers` originally built the `PeerComparison` first and then
appended to `notes`. Pydantic **copies** the list it is given during validation,
so every one of those notes vanished and the tests caught it. Models are now
built last, after all their content exists.

### Peer groups

**`peers.yaml` is keyed by company, not by sector.** Peers are not the same for
every company in a sector: Maruti belongs with mass-market car makers, Eicher
with two-wheelers. A sector-wide group would compare them with each other and
make both look wrong. `config.peers_for(ticker)` returns `[]` for a company
with no group, so the memo falls back to a DCF-only valuation instead of
crashing.

**A peer is loaded by the same code as a company**, from
`data/<PEER_TICKER>/raw/`. There is no separate peer data path, so a peer's
multiple is computed from the same parsed, validated numbers as everything else
in the memo.

**Peers need only their latest financial year**, which has a consequence for
Step 4: the `no_missing_years` check requires five consecutive years and would
wrongly reject a peer. Step 4 needs a lighter peer validation — the PBT/tax and
units checks on the latest year, without the 5-year window.

**Peer multiples must be on the same FY basis.** If a peer's latest year is
FY25 while the company's is FY26, the comparison is stale by a year. Step 4
stores each peer's FY label so the memo can footnote any mismatch rather than
hiding it.

**`tests/test_config.py` tests the YAML itself** — every company has a name and
sector, every company has a peer group, no company is its own peer, no group is
smaller than two. A typo'd ticker is easier to find as a failing test than as a
missing-file error halfway through a memo.

### Known data problems (`config/data_caveats.yaml`)

Some data is correct but not *comparable*, and no validation check can see it:
a demerger, a company listed two years ago, a peer group of mismatched sizes.
The numbers tie, the units are right, nothing jumps 10×, and the conclusion is
still wrong.

So those go in `config/data_caveats.yaml`, by ticker, written by hand — the code
cannot work out from a spreadsheet that a division was spun off.
`config.memo_caveats(ticker)` returns the company's own caveats **plus those of
every peer it is valued against**, so Siemens' demerger warning reaches LT's
memo even though LT has nothing wrong with it. Step 7 prints them in "Sources
and assumptions"; Step 9 copies them into the README limitations. A caveat
nobody reads is worth nothing, so it travels with the memo rather than living
in a document.

Three are recorded so far:

- **BEL** — only HAL and BDL are comparably large. Data Patterns and Astra
  Microwave are the right industry but far smaller, and small fast-growing
  companies carry higher multiples, so they drag the peer median up and make
  BEL look cheaper than it is. The peer median is a weak signal here and the
  memo has to say so.
- **SIEMENS** — energy demerger in 2025 breaks the revenue history. Decision for
  Step 4: **keep it in the peer multiple median, exclude it from the growth leg**
  of the expensive-vs-peers rule. The latest-year multiple is computed from
  post-demerger numbers and is perfectly valid; only growth rates spanning the
  break are meaningless.
- **HYUNDAI** — listed late 2024, so there is no five-year average multiple of
  its own and the export's history needs checking before any growth figure is
  used. As a peer we only need the latest year, so it is still usable.

**Siemens' September year end makes the FY-label problem concrete.** If its
financial year ends in September, the parser labels the year ending Sep-2025 as
FY26 (anything after March belongs to the next FY), while LT's FY26 ends
Mar-2026 — six months apart under the same label. This is why Step 4 must
compare peers on `period_end`, which is stored on every row, and not on the
`label`.

### Still to confirm

- **The row labels in `screener_map.yaml` are from the standard Screener Data
  Sheet layout, but no real export has been parsed yet.** First real file may
  need label spellings added. Because they are config, that is a YAML edit, and
  a missing row fails loudly with the exact labels it tried.
- Whether `Tax` in your exports is an amount or a percentage — the parser
  handles both, and `table.notes` will say which it found.

## Step 5: red flags, scorecard and verdict

Code: `src/rules.py` (the eight rules), `src/scorecard.py` (bands, pillars,
overall score, verdict). Every threshold, band, weight and penalty is in
`assumptions.yaml` under `red_flags` and `scorecard`. Output is cached as
`scorecard.json`, plus `scorecard.csv` with one row per scored item.

### Decisions

**Three outcomes for a rule, not two.** Each rule is *triggered*, *clear* or
*not evaluated*, and a not-evaluated rule gives its reason. It costs nothing in
the red-flag pillar and earns nothing either. "We could not check" must never
read as "we checked and it is fine".

**Rule details beyond PLAN's table:**
* *Profit without cash* needs every one of the last 3 years below 0.70x.
  BEL's 1.17x / 0.11x / 0.25x stays clear on this definition (see open
  questions).
* *Rising debt* has two triggers. D/E above 1.5x is **high**. D/E up more than
  50% in 2 years is **medium**, and only counts once D/E is at least 0.25x.
  Without that floor, 0.05x → 0.10x on new leases would "double the debt".
* *Weak interest cover*: a company with no interest cost cannot trigger it.
* *Growth slowing* compares against the 3-year CAGR when the 5-year window
  starts in an abnormal year (the `growth_base_year_is_normal` warning). Same
  reason as before: Maruti and Eicher would otherwise always look like they
  are slowing after the COVID rebound. With no positive CAGR there is nothing
  to slow from, so the rule is not evaluated.
* *Expensive vs peers*: a P/E more than 30% above the peer median triggers
  only if the company beats the peer median on **neither** latest ROE nor
  3-year revenue CAGR. Each leg needs at least 2 peer figures. SIEMENS is
  left out of the growth leg only (its data caveat). `PeerMultiple` now
  carries `roe` and `revenue_cagr_3y`, computed exactly as the company's own.
* *Low return on capital*: latest ROCE against the base-case discount rate.
  This is lenient, because ROCE is pre-tax and the discount rate is a cost of
  equity.

**Scorecard inputs.**
* Growth: revenue and profit CAGR over 5 years, or 3 years after an abnormal
  base.
* Quality: ROE and ROCE averaged over the window, plus EBITDA margin
  stability, measured as the population standard deviation in points (at
  least 3 years needed).
* Balance sheet: latest D/E, latest interest cover (no interest cost scores
  10), and window-average cash conversion.

**The valuation pillar has four signals**, as agreed. Each counts for 1/n of
the pillar, where n is the number of signals that could be scored.
* *DCF gap*. For L&T this is the sum of the parts, base case at the 20%
  ASSUMPTION discount, recomputed offline on every run. The consolidated DCF
  is used only if the SOTP is withheld.
* *Reverse-DCF realism*: the average of two sub-scores.
  * Growth: implied 10-year average growth minus the full-file revenue CAGR.
  * Runway: years needed at the full-file pace divided by the years the file
    covers.
  * If no growth rate in range explains the price, the score is 1 when the
    price is out of reach above the range and 10 when even the bottom of the
    range overshoots it. `Valuation` now records which side
    (`implied_growth_outside`), so the scorecard never parses note text.
  * If no runway reaches the price, the score is 1.
* *P/E vs own window average* and *P/E vs peer median*, on the same bands.

**Missing data drops out, at every level.** A missing metric leaves its
pillar's average. A pillar with nothing left leaves the overall score, and the
remaining weights are rescaled to 100%. Nothing ever scores zero for being
missing.

**Verdict, PLAN 5.3 in order:**
1. Any high-severity flag, or an overall score below 5: Avoid / Sell.
2. An overall score of 7 or more and at least 15% upside: Buy.
3. Anything else: Hold.

PLAN leaves one gap: a score of 7 or more with less than 15% upside. That
falls to **Hold**, and the reason says so.

**Floating point at the boundaries.** Values are rounded to 9 decimals before
they are compared with a band or limit. A test caught 26/20 − 1 =
0.30000000000000004 tripping a "more than 30%" premium.

### Run of 9 Dec 2026 (cached prices)

| | Growth | Quality | Bal. sheet | Valuation | Flags | Overall | Upside | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| INFY | 5.5 | 10.0 | 10.0 | 9.2 | 10.0 | 8.91 | +14% | Hold |
| TCS | 5.5 | 10.0 | 10.0 | 8.5 | 8.0 | 8.53 | −9% | Hold |
| HUL | 5.5 | 10.0 | 10.0 | 4.0 | 10.0 | 7.60 | −64% | Hold |
| Nestlé | 7.0 | 10.0 | 10.0 | 3.0 | 10.0 | 7.65 | −75% | Hold |
| Maruti | 10.0 | 5.0 | 10.0 | 4.0 | 10.0 | 7.25 | −57% | Hold |
| Eicher | 10.0 | 8.0 | 9.0 | 2.0 | 10.0 | 7.30 | −74% | Hold |
| Sun Pharma | 8.5 | 7.0 | 10.0 | 3.0 | 10.0 | 7.20 | −53% | Hold |
| Cipla | 5.5 | 6.0 | 10.0 | 2.0 | 8.0 | 5.90 | −48% | Hold |
| L&T (SOTP) | 7.0 | 6.0 | 6.0 | 2.0 | 8.0 | 5.40 | −49% | Hold |
| BEL | 8.5 | 9.0 | 8.0 | 1.0 | 8.0 | 6.60 | −77% | Hold |

Flags triggered:
* TCS: growth slowing (4.6% vs 10.2%).
* Cipla: growth slowing (2.2% vs 8.0%).
* L&T: low return on capital (ROCE 12.6% vs 13.2%).
* BEL: receivables piling up (133 → 170 days).

No high-severity flag fired anywhere.

### Step 5: open questions for the analyst

1. **Reverse-DCF realism repeats the DCF gap for eight of ten companies.**
   The implied-growth search is capped at 20% a year, and its runway uses our
   margin. So wherever the DCF is far below the price, both sub-scores come
   out at 1, and the "assumption-light" signal turns out to depend on the
   same FCF margin as the DCF gap. Only INFY and TCS get an independent
   reading. Left as built, and reported rather than tuned.
2. **Hold for a score of 7+ with low upside.** HUL, Nestlé, Maruti, Eicher and
   Sun Pharma score 7.2–7.7 with 53–75% downside to our fair value, and come
   out Hold, the same verdict as INFY with +14%. PLAN's table allows this.
   An alternative is to treat upside below −15% as Avoid.
3. **BEL's cash conversion**: 0.11x and 0.25x in FY25–FY26, but 1.17x in
   FY24, so "below 0.70x for 3 years" stays clear. A "2 of the last 3 years"
   rule would catch it.

## Step 5 revised after the first run (9 Dec 2026)

**The verdict rule was revised AFTER the first run, and this is recorded so
it is not mistaken for a rule set in advance.** The first run gave all ten
companies Hold. The reviewer checked the arithmetic and found it correct, but
the result failed the PLAN's sense check. A rule that cannot tell INFY from
BEL is not doing its job.

Two problems drove the result:
* PLAN 5.3's 15% DCF-upside gate made the DCF gap, the most
  assumption-heavy signal, decisive on its own.
* L&T was scored on consolidated figures that include L&T Finance's lending
  book.

Five changes were decided before the re-run. The thresholds were fixed
first, and there was exactly one re-run, with nothing adjusted after its
results.

1. **L&T's quality, balance sheet and red flags are scored on the CORE
   figures** (standalone, ex-investments). Consolidated debt and ROCE include
   L&T Finance's lending book, which the sum of the parts already values at
   market. `sotp.core_metric_set` computes every Step 3 ratio on the
   standalone export and replaces three of them:
   * core ROCE = EBIT / (Equity + Debt − Investments): 34.9% in FY26;
   * core ROE = (EBIT − Interest) × (1 − 25.17%) / average (Equity −
     Investments). This one is my definition, chosen so the investments are
     out of both the numerator (EBIT excludes Other Income) and the
     denominator;
   * core D/E on **net** debt = (Debt − Cash − treasury − held for sale) /
     (Equity − Investments). FY26: −₹25,455 cr / ₹17,926 cr = −1.42x (net
     cash). It is net because the treasury investments leave core equity
     along with the rest of the Investments row, and keeping debt gross would
     count them against L&T twice. Earlier years net off cash only, because
     the split is known for FY26 alone.

   Growth and valuation stay consolidated, because the share price is a price
   for the whole group.
2. **Growth pillar after an abnormal base year** (Maruti, Eicher): scored on
   the full-file CAGRs instead of the 3-year ones. The growth-slowing rule
   keeps its 3-year yardstick; that change was not asked for.
3. **The reverse-DCF signal is replaced by a margin-free implied growth**,
   from the value driver formula P/E = (1 − g/ROE)/(r − g), solved for g:
   g_implied = (P/E × r − 1)/(P/E − 1/ROE).
   * Inputs: trailing P/E, the CAPM cost of equity and the window-average
     ROE, capped at `ronic_cap` (25%). The signal is dropped if P/E ≤ 1/ROE.
   * It is scored on g_implied minus the full-file revenue CAGR, in points:
     ≤ −3 → 10, ≤ 0 → 7, ≤ +3 → 4, else 1. These bands were set before the
     run.
   * g_implied is printed and stored as `Scorecard.implied_growth`.
   * The old signal reused our FCF margin and so repeated the DCF gap for
     eight of ten companies (first-run open question 1).
4. **The verdict rule replaces PLAN 5.3.** First match wins:
   * Avoid / Sell: overall < 5.5, OR any high-severity flag, OR (valuation
     pillar ≤ 2 AND quality pillar ≤ 6).
   * Buy: overall ≥ 7.5 AND valuation pillar ≥ 6.
   * Hold: everything else.

   There is no separate DCF-upside gate. The DCF gap is one of the four
   valuation signals and reaches the verdict only through that pillar. A Hold
   names the Buy test it missed.
5. **Profit without cash is pooled**: the 3-year sum of OCF / the 3-year sum
   of net profit < 0.70 triggers, at medium severity. Previously the rule was
   "every year below 0.70", at high severity. The per-year ratios stay in the
   output. This resolves first-run open question 3 (BEL).

### Re-run of 9 Dec 2026 (cached prices); the only run after the revision

| | Growth | Quality | Bal. sheet | Valuation | Flags | Overall | g_implied | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| INFY | 5.5 | 10.0 | 10.0 | 9.2 | 10.0 | 8.91 | 6.8% | **Buy** |
| TCS | 5.5 | 10.0 | 10.0 | 7.8 | 8.0 | 8.34 | 8.0% | **Buy** |
| HUL | 5.5 | 10.0 | 10.0 | 5.0 | 10.0 | 7.85 | 9.2% | Hold |
| Nestlé | 7.0 | 10.0 | 10.0 | 4.0 | 10.0 | 7.90 | 10.9% | Hold |
| Maruti | 5.5 | 5.0 | 10.0 | 5.0 | 10.0 | 6.60 | 13.0% | Hold |
| Eicher | 7.0 | 8.0 | 9.0 | 4.0 | 10.0 | 7.20 | 12.0% | Hold |
| Sun Pharma | 8.5 | 7.0 | 10.0 | 4.0 | 10.0 | 7.45 | 9.6% | Hold |
| Cipla | 5.5 | 6.0 | 10.0 | 3.0 | 8.0 | 6.15 | 9.6% | Hold |
| L&T | 7.0 | 10.0 (core) | 9.0 (core) | 3.0 | 10.0 (core) | 7.45 | 13.0% | Hold |
| BEL | 8.5 | 9.0 | 8.0 | 3.0 | 6.0 | 6.90 | 12.6% | Hold |

Two Buys, eight Holds, no Avoid. Observations, with no change made:
* **No Avoid / Sell.** The combined test needs quality ≤ 6. Only Maruti (5.0)
  and Cipla (6.0) are that low, and their valuation pillars are 5.0 and 3.0,
  above 2. Every company is profitable and lowly geared, and no
  high-severity flag fired.
* **Sun Pharma and L&T miss Buy on the overall score by 0.05** (7.45 against
  7.5), and their valuation pillars (4.0, 3.0) would have failed in any case.
* **L&T's "rising debt" line mixes two bases**: FY26 nets off treasury, FY24
  only cash. The rule is clear either way.
* **BEL now has two medium flags**: profit without cash, pooled 0.44x; and
  receivables piling up.

First-run open questions 1 and 3 are resolved by changes 3 and 5. Question 2
is superseded by change 4.

## Step 5 correctness fix: P/E on earnings excluding exceptional items (9 Dec)

A correctness fix, not a threshold change. Wherever exceptional items are
flagged in `manual_figures.yaml`, every P/E-based signal now uses
**clean earnings = net profit − exceptional items** (signed as they affect
profit, so a gain comes out and a charge goes back in). That covers:
* g_implied;
* P/E vs own history (`historical_pe_clean`, year by year);
* P/E vs peers (the company's own multiple, and each peer's when the peer
  has flagged items);
* the expensive-vs-peers rule;
* the peer-implied value.

Reported P/E is kept and printed beside the clean one (`pe` / `pe_clean`,
`Scorecard.pe_reported` / `pe_clean`).
* HUL FY26: reported 35.2x, **clean 48.1x**. Net profit ₹15,040 cr less the
  net exceptional +₹4,035 cr, which is the ₹4,611 cr demerger gain less the
  ₹576 cr Labour Codes loss. g_implied goes from 9.2% to 9.7%. (The
  reviewer's ~48 and ~9.6% match, on the net ₹4,035 cr figure in the file.)
* L&T FY26: reported 35.5x, **clean 33.2x** (owners' PAT ₹16,084 cr
  reported, against ₹17,238 cr excluding exceptional items).

**L&T's rising-debt trend is now measured on one basis.** FY26's core D/E
nets treasury and held for sale off debt, but FY24's could only net cash.
When the two years differ like that, both are recomputed net of cash only:
1.06x → 0.29x. The FY26 figure net of treasury (−1.42x) is quoted beside
them. If the bases cannot be matched, the trend is not evaluated.

Re-run once after the fix. **Verdicts unchanged**: INFY and TCS Buy, the rest
Hold.
* HUL: valuation 5.0 → 4.0, overall 7.85 → 7.60.
* L&T: valuation 3.0 → 4.0, overall 7.45 → 7.70. Still a Hold, because the
  valuation pillar is below 6.

## Version 2 list

Things deliberately left for a second version, each with the reason:
* **ROE is depressed for cash-rich companies (Maruti: ₹59,001 cr treasury);
  a v2 "ROE excluding surplus cash" would be consistent with the L&T core
  treatment.** Maruti's ROE stays on the standard method for comparability.
  The limitation is in `data_caveats.yaml`, so it prints in Maruti's memo.
* From PLAN: learned scorecard weights, banks and NBFCs, and quarterly PDFs.
* **Derived capex can overstate capital spending, so FCF can be understated.**
  * How capex is derived: from the balance sheet, as ΔNet Block + ΔCWIP +
    depreciation, not read from the cash flow statement. Screener's export
    has no capex row.
  * What that picks up: right-of-use assets from new leases (Ind AS 116) and
    assets that arrive with an acquisition, neither of which is cash capex.
  * INFY FY26 check:
    * Ours: capex ₹7,423 cr, 21.8% of operating cash flow (₹33,986 cr),
      giving FCF of ₹26,563 cr.
    * Infosys's FY26 20-F and results release (IFRS, USD): operating cash
      flow $4,039M, capex net of disposals $306M, FCF $3,733M. Capex is
      7.6% of operating cash flow and FCF 92.4% of it.
  * So our capex is too high, roughly three times the reported share of
    operating cash flow, and that explains most of the gap with the chatbot.
  * The chatbot's ₹33,097 cr is 97% of our operating cash flow, above the
    92% the company reports. It looks closer to operating cash flow than to
    the company's own FCF.
  * Leases and acquisitions are the likely cause of the excess, but this was
    not checked line by line.
  * v2: read reported capex (purchase of PP&E and intangibles) from the cash
    flow statement through `manual_figures.yaml` or a fuller data source.
    Until then, FCF-based figures are conservative.
* **Net cash leaves out current investments for companies under the 10%
  investments threshold.**
  * Screener gives one unsplit "Investments" row, so no investments count as
    cash unless `manual_figures.yaml` splits them.
  * A company is flagged only when its unclassified investments exceed 10%
    of market cap.
  * INFY's row is ₹21,880 cr at FY26, 4.4% of market cap, so it is neither
    flagged nor counted. Net cash is cash and bank (₹22,201 cr) less debt
    (₹9,176 cr), or ₹13,025 cr.
  * About ₹13,000 cr of current (treasury) investments is not counted. The
    chatbot's memo puts current investments at ₹13,761 cr on 30 Sep 2026.
  * This understates net cash and the DCF equity value for INFY and for
    other cash-rich companies under the threshold.
  * v2: split investments for every company, not only those above 10%.

## Step 6.1: the facts file

`src/facts.py`, run with `python -m src.cli facts INFY`. It writes
`data/<TICKER>/clean/facts.json`. The inputs come from `cli.analyse()`, which
runs Steps 2–5 in one call; `score` and `score-all` use the same function, and
their output was checked to be unchanged by the refactor.

**Layout.**
* `locked`: the header, verdict and fair value, which code fills into the
  memo and the AI never writes (6.5).
* `facts`: `{id: {value, unit, label, period, source, formula, note}}`.
* `numbers`: the flat `{id: value}` map the number checker reads.
* `text`: facts that are words, such as flag sentences, caveats, the verdict
  reason and data warnings.
* `must_mention`: the high-severity red flags (6.2).

**Ids.**
* Per-year facts are `<key>_<fy>`, e.g. `roe_fy26`, `revenue_fy26`.
* Growth rates, today's multiples and model outputs use a bare key, e.g.
  `revenue_cagr_5y`, `pe`, `pe_clean`, `fair_value_base`, `g_implied`,
  `score_valuation`, with the period kept inside the entry.
* A duplicate id raises, so one citation can never point at two numbers.

**Units are what the memo prints.** Fractions held elsewhere are stored here
as percentages: an upside of 0.1406 is stored as 14.06 with unit "%", and so
are the discount rate, the premium to peers and the flag rises. The narrative
will write "14%", and the number checker needs to find 14, not 0.14.

**A value that could not be computed is not a fact.** It goes in as text
(`<id>_nm`) with the reason, so the narrative can say "n/m" and why, but has
no number to cite.

**No local paths leave the machine.** The facts file goes to an outside AI
service, so every source, note and text string is passed through
`without_paths`. A file keeps its name ("TCS.xlsx"); a folder becomes
"<data folder>". The project and home folders are matched as whole strings,
because they contain spaces.

**Known issue for the number checker (6.3), not yet built.** PLAN's regex
will also pick up years and period labels ("FY26", "2026"), the "5" in
"5-year", and so on. These are not in `numbers`, so they would fail the
check. To be settled when the checker is built: either whitelist period
tokens, or add the periods to the allowed numbers.


## Step 6.2-6.6: the narrative, its checkers and the verdict lock

Decisions given by the user, built as stated:

* **Number checker (6.3).** Every number in AI text must carry a `[fact_id]`
  citation. The only exceptions are structural tokens (FY labels and ranges,
  4-digit years, dates, `N-year`, `N years`), listed as regexes in
  `config/narrative.yaml`. A structural token never starts inside a bigger
  number, so "1.4 years" is a fact that needs a citation, but "3 years" is not.
  A number is carried by the first citation after it in the same sentence. One
  bracket may hold several ids, and each number must match one of them.
* **Matching.** The cited fact is rounded half-up to the decimals written and
  compared by absolute value: "31%" matches 31.21 and "32%" fails. "Net cash of
  ₹13,025 cr [net_debt_fy26]" is fine. **Addition:** the written unit must fit
  the fact's unit (% to %, x to x, ₹..cr to Rs cr, /10 to a score), so "31.2x
  [roe_fy26]" fails. A bare number may cite any unit. The unit is part of the
  number token, so the "10" in "9.25/10" is the scale, not a number.
* **Display strings.** Every numeric fact has a `display`, in Indian format:
  ₹4,95,554 cr, ₹1,221.90, 31.2%, 16.8x, 0.10x (multiples below 5 get 2
  decimals), 72 days, 9.25/10. Relative differences (upside, premiums, pillar
  weights) print as whole percentages: 14%, -27%. Display and checker both use
  half-up rounding (`round_half_up`), so a display string always matches its
  own fact. Python's `round` rounds half to even (9.25 gives 9.2).
* **Locked header (6.5).** Code prints the price, verdict, overall score, the
  bear/base/bull fair values, the upside as "14% on our conservative DCF (one
  of four valuation signals)" ("sum-of-the-parts value" for L&T), and the
  verdict reason. The AI may not use any verdict word (buy, sell, hold, avoid,
  recommend, target price, and so on).
* **Verdict reason, by code** (`facts.verdict_reason`). It is built only from
  facts.json and the verdict thresholds:
  * Buy names the valuation signals scoring 8 or more ("Driven by ...") and
    those scoring 4 or less ("Held back by ...").
  * Hold names each Buy test it missed and the signals that pulled that pillar
    down. The valuation pillar is not repeated under the overall test when its
    own test is missed too.
  * Avoid names each Avoid test it met.

  The 8 and 4 cut-offs are in `narrative.yaml`. TCS reads: "Driven by P/E vs
  own history (...), P/E vs peers (...). Held back by DCF upside (-9% ...)."
* **Fact subsets.** Each of the five sections (growth, quality, balance sheet,
  valuation, risks) gets only the facts its regexes match: 24 to 43 of the 234
  for INFY. Citing an id not given to the section fails the citation check.

Built to PLAN:

* **Prompt (6.2).**
  * Use only table numbers, copied exactly.
  * Cite every number by id, and calculate no new numbers.
  * No verdict words and no hype words.
  * Prose only, under the section's word limit.
  * Name every MUST MENTION flag.
  * Text facts are background only.
* **Retries (6.3).** A failed draft is sent back with its problems and the
  previous draft, at most `max_retries` (2) times. After that, the section is
  replaced by template sentences from `narrative.yaml`, which pass the checks
  by construction (tested), and the memo marks it as template text.
* **Citations (6.4).** Every cited id must exist and must be in the section's
  subset. Citations become numbered footnotes, each giving the label, period,
  display string, formula and source.
* **Log (6.6).** `data/<T>/narrative/log.jsonl` records, for each attempt, the
  system prompt, prompt, raw answer and check result. `checks.json` holds the
  summary.

**Model.** `claude-opus-5-5`, effort medium, through the official `anthropic`
SDK. Server-side refusal fallback is on (`fallbacks: "default"`, beta), and can
be switched off in config. The key is never in code or config: the SDK reads
ANTHROPIC_API_KEY or an `ant auth login` profile.

**Other ways to run it.**
* `--answers DIR` (FileWriter) reads `<section>.<attempt>.txt` files instead
  of calling the API, for answers pasted from any chat model.
* `--dry-run` calls no model, logs the prompts and uses the templates.

**First INFY run: no API run yet.** No credentials were on this machine, so
the five INFY drafts were written by Claude in the coding session from the
logged prompts and fed in with `--answers`. All five passed on the first
attempt with 72 numbers verified and none unverified. This tests the checkers
on realistic prose. It is not yet the PLAN's "10 memos with zero unverified
numbers" from the API.

**Known nit.** Red-flag numbers are rounded to 3 decimals inside the rules.
So `flag_rising_debt_debt_to_equity_fy24` is 0.095 and displays as 0.10x,
while the metric `debt_to_equity_fy24` displays as 0.09x. Fix later by keeping
full precision in the flag numbers.

**Known gap.** For L&T the locked fair values are the consolidated DCF, while
the upside is from the sum of the parts. The header labels the upside
correctly, but should show the sum-of-the-parts value too. To fix with the
memo layout (Step 7).

## Step 6 revision: memo structure, prose rules, flag references, API key

The user's decisions after checking the first INFY memo independently (all
72 cited numbers matched). No new numbers were added, only prompt and
structure changes.

**Structure.** The memo now runs in this order. Code writes the header, the
tables and the appendix; the AI writes only the prose sections.
1. Locked header (code).
2. Thesis (AI).
3. Business (AI).
4. Growth, Quality and returns, Balance sheet and cash, Valuation (AI).
5. Risks (AI).
6. Scorecard table (code).
7. Red-flag checklist (code).
8. Methodology & Limitations appendix (code).
9. Sources.

**Thesis.** Three bullets, most important first. Code sets the order in
`thesis_priorities`:
* A high-severity flag always leads.
* For a Buy, the valuation signals that drove it come first, highest score
  first. For a Hold or Avoid, the signals that held it back come first,
  lowest score first.
* Ties follow `thesis.signal_order`: implied growth, then P/E vs own
  history, P/E vs peers, DCF.

The check requires the first bullet to cite one of the lead signal's ids. For
INFY that means bullet 1 must be implied growth vs achieved and cite
`g_implied`.

**Prose rules** (checked unless noted):
* At most 2 cited numbers per sentence. A line break also ends a sentence,
  so each bullet counts on its own.
* No scores in prose: any citation of `score_*`, `penalty_*` or `weight_*`
  fails, as does any "N/10". Scores were also removed from every section's
  fact subset.
* Word limits are about 120 per section (thesis 90, business 80).
* "Open every paragraph with its takeaway" is a prompt rule only; no code
  checks it.

**Scorecard and checklist, by code.**
* The scorecard table shows each pillar's weight and score, and each
  signal's measure and score.
* The checklist prints each flag's figures from the facts the flag refers
  to, so they match the rest of the memo, plus the limit clause from the
  rule's reason.
* Debt/equity and interest cover "as scored" are new facts
  (`debt_to_equity_value`, `interest_coverage_value`). They are taken from
  the scored items, so L&T shows its core figures.

**Risks prose.** Covers only the flags that fired, plus the business risks.
The section is sent the fired flags' facts and text, the business risks and
MUST MENTION.
* If no flag fired and no business risks are written yet, the AI is not
  called. The memo says so and points at the TODO.
* The same rule applies to Business when its snapshot is empty.

**Company notes.** `config/company_notes.yaml` has empty TODO stubs for all
10 companies, to be written by the user. Notes become text facts
(`business_snapshot`, `business_risk_N`). The AI may rephrase them, but any
number it writes needs a cited fact, and the business section has none, so
added numbers fail the check. The untracked `config/company_notes_draft.yaml`
is the user's own draft. The code does not read it and it was not committed.

**Valuation prose** uses only `g_implied`. The reverse-DCF starting and
average growth moved to the appendix, with one line on how they differ from
`g_implied`: the DCF path that fades over ten years, against the steady
growth the P/E implies on the value-driver formula.

**Methodology & Limitations appendix.**
* Fixed lines from `narrative.yaml`: reverse DCF, the DCF as one of four
  signals, P/E excluding exceptionals, the low-return test being lenient.
* Then the company's caveats, data warnings (e.g. INFY's FY20 capex) and
  DCF notes.

**Flag numbers point at canonical facts.**
* `canonical_flag_fact` maps each red-flag number to the fact it copies:
  an alias, the key itself, `<metric>_FYnn`, or a year of cash conversion.
* `flags[].facts` records the reference instead of a second, rounded copy.
  The pre-revision rounded copy displayed 0.10x for FY24 debt/equity, while
  `debt_to_equity_fy24` displays 0.09x; with the reference both print 0.09x.
* A reference is used only when the units are the same and the values agree
  to the decimals the rule kept.
* Only numbers the rules compute themselves keep their own fact: sums,
  thresholds, rises, pooled conversion.
* L&T's rules read core figures, which are not facts, so its flag numbers
  keep their own copies. They have nothing to diverge from.

**API key.** Loaded from `.env` (`ANTHROPIC_API_KEY=...`) with
python-dotenv. `.env` is git-ignored. A variable already set in the
environment wins. Without the key, `narrate` stops with instructions. The
`ant auth login` profile check was removed.

**INFY re-run with `--answers`** (drafts written in the coding session, not
from the API):
* Attempt 1: four of the five AI sections failed the 2-numbers-per-sentence
  rule (thesis, growth, balance sheet, valuation).
* Attempt 2: each draft fixed only the flagged sentences, answering the
  logged retry prompt, and all four passed.
* Quality passed on attempt 1.
* No fallbacks. 46 numbers checked, 0 unverified.
* Business and Risks were not called: their notes are still TODO, and no
  flag fired.

## Step 6 finish: all 10 memos through the answers interface

**Provenance.** Narrative drafted by Claude via the answers interface and
verified by the same checkers; the direct API path is implemented and tested,
and needs an API key with credit. The memo appendix carries the same line.

**Why the answers interface.** The one real API run failed every call with
400 "credit balance too low", and no credit can be added. That run exposed a
flaw: 15 retried calls, a template-only memo written over the good one, and
exit code 0. Billing, auth and permission errors (4xx other than 408, 409 and
429) now stop the run at the first failure. The existing memo is left
untouched, the log entry is kept, and the CLI exits 1 with a STOPPED message.

**How the drafts were made.**
* `narrate T --dry-run` logs every section's prompt without calling a model.
* Each draft was written from that logged prompt, under the rules the API
  model gets.
* `narrate T --answers answers/T` runs the drafts through the full checker
  pipeline. A failing draft gets a retry file (`<section>.2.txt`) answering
  the logged problem, exactly as an API retry would. The drafts are committed
  under `answers/`, so every memo can be rebuilt offline.
* `python -m src.summary` builds the company × section table from each
  `checks.json` and copies the memo, checks and facts into `results/`,
  which is committed (data/ is not).

**Result.** 70 sections, 482 numbers checked, 0 unverified, 0 fallbacks.
* 69 sections passed on the first draft. NESTLEIND balance sheet failed
  attempt 1 (three numbers in one sentence) and passed on attempt 2.
* The first-draft rate overstates what an API model would do: the writer
  knew the checker rules in detail. Two drafts were also corrected before
  they were submitted: a 3-number sentence in LT valuation, and a sentence
  in MARUTI quality reworded to avoid the forbidden word "hold".

**LT: the sum-of-the-parts facts.** L&T's locked upside (-49%) comes from
the sum of the parts. No fact in the thesis or valuation prompts carried that
number, so a writer could cite only the DCF's -71%, which contradicts the
header.
* `add_sotp` adds `sotp_value_base` (₹2,105.62 a share at the 20%
  holding-company discount) and `sotp_upside` (-49%).
* It relabels `dcf_gap_value`, which holds the same SOTP upside for LT.
* Both facts go into the thesis and valuation subsets. `sotp_upside` counts
  as a lead id for the DCF-gap priority.
* The valuation brief says to name the sum of the parts as the source of the
  headline upside, and to give the DCF as a separate signal.

## Step 7.1: HTML and PDF

`python -m src.cli render T` (or `render-all`) reads only `results/T/memo.md`
and `facts.json`. It writes `memo.html`, with its charts embedded as PNGs, and
`memo.pdf`. No data/ folder and no AI call are needed.

**Charts.** Four charts in a 2×2 grid, placed before the Scorecard:
* revenue and net profit by year;
* EBITDA and net margin;
* the DCF range against the price, with LT's sum-of-the-parts value;
* the pillar scores.

Every plotted value is a fact. Captions and legends print the facts' display
strings, so a chart can never show a number the text does not. Both
two-series charts share one axis, since the units match: no dual axes. Colours
are the dataviz reference palette's first two categorical slots, with its
text inks. In the valuation chart the bear and bull values sit in the legend,
not on the band, so they cannot collide when the range is narrow (BEL: ₹67.91
to ₹137.42 against a ₹409.25 price).

**PDF engine.** PLAN 7.1 names WeasyPrint. On this Windows machine it
installs, but importing it fails ("no library called cairo-2"), because it
needs the GTK/Pango libraries. `write_pdf` tries the engines in
`config/render.yaml` in order: WeasyPrint first, then headless Chrome or Edge
(`--print-to-pdf`). All 10 PDFs here were printed by the browser, at 6 A4
pages each. If neither engine works, the HTML is kept and the CLI says why
there is no PDF.

## Step 7.2: Streamlit app (cached results only)

`streamlit run app.py`. The app never calls an AI model. Everything it shows
comes from `results/`; `src/app_support.py` holds the logic, which is tested
without Streamlit.

**Sliders.** Three sliders re-run Steps 2-5 locally with
`analyse(..., overrides=...)` and show the verdict, score, fair values and
upside beside the memo's locked figures:
* discount rate, starting at the company's own base case;
* terminal growth;
* growth cap.

The memo text is not rewritten; the app says so.

**Discount-rate override.** The discount rate is a CAPM output, so there was
no way to set it directly. `capm_discount_rate` now accepts
`discount_rate_overrides[ticker]` and reports the beta that rate implies. The
alternative, back-solving a fake beta into `betas`, would have mislabelled the
source as "set in assumptions.yaml".

**Without data/.** A re-run needs `data/<T>/clean/`, which is git-ignored.
Without it the sliders are disabled with a note, and the memo, workings, logs
and downloads still work. On a hosted copy (PLAN 7.3) the sliders work only
if the cleaned data is deployed with the app. Committing the cleaned Screener
tables is a decision for the owner.

**Tabs.**
* Memo: the rendered HTML, with download buttons for the PDF and facts JSON.
* Workings: every fact, filterable.
* Red flags: all tests with their results.
* Logs: `checks.json` and the narrative `log.jsonl`, which `src.summary` now
  copies into `results/`.
* Feedback (PLAN 6.7): rate a section 1-5 and optionally edit it. Both
  versions are appended to `feedback/<T>.jsonl`, with the average rating per
  day charted. Feeding the best-rated sections back into prompts as examples
  is not built.

**Testing.** The AppTest tests run `app.py` headless: the default view, and a
slider change that triggers a re-run, with no exceptions. A browser
screenshot was not possible: headless Chrome captures the page before
Streamlit's websocket renders it.

`packages.txt` lists the Pango libraries WeasyPrint needs on Streamlit Cloud.

## Chatbot comparison

`python -m src.compare prompt T` writes the prompt a person pastes into a
chatbot. `python -m src.compare check T comparison/chatbot_t.md` compares the
saved answer with `results/T/facts.json` and writes
`comparison/report_t.md`. No model is called, and no answer is ever made up.
The INFY answer in `comparison/chatbot_infy.md` was pasted by the owner.

**Why a headline list.** The first version matched every number against
every fact by value alone. Most of its matches were coincidences: an "8%
upside" counted as matching an 8.0% profit CAGR. Its "near misses" paired
unrelated figures, such as cash and investments against operating cash flow.
The current version compares a number only with a headline metric
(`config/comparison.yaml`), and only when:
* one of that metric's words comes right before the number, or labels its
  table row;
* the phrase is not about TTM, a quarter, guidance, a target or a condition.

Per-year metrics compare with the latest year unless the phrase names
another FY. Everything else is "not compared", never called right or wrong.

**INFY result.** The verdicts differ: Buy here, Hold from the chatbot. 139
numbers were read and 11 compared:
* Revenue (₹1,78,650 cr) and net profit (₹29,440 cr) are the same as ours.
* Price differs by +2.0% and market cap by +2.1%: the chatbot used the
  8 Dec close; we used 7 Dec.
* Fair value differs by -3.1%: a different DCF.
* EPS differs by -1.4% (basic EPS) and ROE by +1.3%.
* ROCE ~40% against 36.6%, from Screener's latest figure.
* Free cash flow differs by +24.6%. The chatbot's ₹33,097 cr is close to our
  operating cash flow, so it probably did not subtract all capex.
* The remaining 95 numbers are TTM, quarterly, guidance or model inputs we
  do not hold, and 33 are bare numbers. None of those were checked.

**Bug found while writing the README: caveats printed as ticker names.**
`config.memo_caveats()` returns `{ticker: [notes]}`, but `build_facts`
enumerated the dict, so `caveat_1` was the string "HINDUNILVR". The appendix
listed bare tickers and lost every caveat's text. `caveat_lines` now gives one
line per note: the company's own notes as they are, a peer's prefixed
"Peer NESTLEIND:". All 10 memos were regenerated from the same answers, with
the same checker results.
