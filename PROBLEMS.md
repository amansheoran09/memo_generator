# Problems hit while building this, and how they were solved

Notes for talking about this project. Each entry is: what went wrong, how it was
found, what fixed it, and what it actually teaches. The interesting thing about
almost all of them is that **the code ran fine and produced wrong numbers** —
nothing crashed.

The through-line, if you need one sentence: *the hard part of a finance data
pipeline is not the formulas, it is knowing when a number does not mean what it
appears to mean.*

---

## 1. The share count was out by a factor of 10 million

**Symptom.** Infosys loaded, every figure looked plausible, and the units check
failed on `face_value`. Share count read 4,240,753,210 where it should have been
about 424 crore.

**Root cause, in two layers.** Screener's Data Sheet has a `DERIVED:` block
holding `Adjusted Equity Shares in Cr` — the figure we want, in crore, restated
for splits and bonuses. But that block has **no `Report Date` row of its own**;
it borrows the year columns from the grid above it. My parser required each
section to carry its own dates, so every row in `DERIVED` was unreadable. It
then silently fell back to the balance sheet's `No. of Equity Shares`, which
Screener reports as an **absolute count**, not crore.

**Why it mattered.** Market cap = price × shares. Out by 10⁷, every valuation
figure in the memo would have been nonsense — but *every year-on-year ratio
would have looked perfectly normal*, because the error was consistent.

**Fix.** `fallback_date_section: profit_loss` in config: a section with no dates
borrows them. Plus a safety net that derives the unit from the data itself (see
next entry).

**What it teaches.** A consistent error is invisible to trend analysis. You need
at least one check that ties a figure to something external to it.

---

## 2. The check that caught it: a self-verifying identity

A "is revenue a plausible size" band would have passed — revenue was fine. What
caught the share count was an accounting identity that must hold exactly:

```
Equity Share Capital (₹ crore) / Shares (crore) = Face Value (₹ per share)
```

Infosys: ₹2,074 cr / 414.86 cr = ₹5.00, which is the reported face value. All
three numbers are in the file, so the file checks itself. When the share count
was absolute, the implied face value came out at ₹0.0000005.

**Then this check was itself wrong.** It failed on Infosys FY17–FY18 even after
the fix. Reason: Screener *restates* the adjusted share count for later bonuses
and splits, but leaves `Equity Share Capital` as originally reported. Infosys'
1:1 bonus in FY19 means FY17 reads ₹1,144 cr / 459.39 cr = ₹2.49, not ₹5 — and
that is correct behaviour, not an error.

**Fix.** Apply the identity to the **latest year only**, where there is nothing
left to restate for. The revenue band still runs across all five years.

**What it teaches.** Prefer checks built from identities that must hold over
checks built from plausible ranges. But an identity only holds where its
assumptions hold, and "restated for corporate actions" is one of those
assumptions.

---

## 3. Blank is not the same as missing

**Symptom (Infosys).** Three good years, FY17–FY19, were being dropped because
`Interest` and `Borrowings` had no values.

**Root cause.** Infosys had no borrowings until Ind AS 116 put leases on the
balance sheet in FY20. Screener leaves those cells blank rather than writing 0.
My parser treated a blank as "data missing → year unusable".

**Symptom (TCS), same bug, worse.** Nine of TCS's ten years were dropped. TCS
reports `Change in Inventory` in FY17 only and `Power and Fuel` never — it is a
services company. My expense rule was all-or-nothing: total a year's expenses
only if *every* expense row has a value for that year.

**Fix.** A config list, `blank_is_zero`, of fields where an empty cell means
nil. Critically, this applies **only to rows that exist in the file** — a row
missing altogether still fails loudly, because that means the export changed
shape. For expenses, a blank counts as nil provided at least one expense row has
a value; a year with no expense rows at all still gets no EBITDA rather than
having EBITDA silently set equal to Sales.

**What it teaches.** "Missing" has at least three meanings in real data — not
applicable, not reported, and not read correctly — and they need different
handling. Collapsing them is how you lose data or invent it.

---

## 4. The worst bug: a sign, and how it was proved

**Symptom.** A soft one. A cross-check I had added — does
`EBITDA + Other Income − Depreciation − Interest` come back to the reported PBT?
— was failing on 6 of 10 companies. Easy to dismiss as exceptional items.

**The tell.** The gaps were **all negative and systematic**: BEL was out by
15–23% in *every* year. Exceptional items are not systematic.

**Root cause.** `Change in Inventory` must be **subtracted** from operating
expenses, not added. The row holds the *increase* in inventory over the year,
and goods made but not sold are not a cost of this year's sales. I was adding
it, understating EBITDA by twice the figure.

**How it was proved, rather than guessed.** For every company and year, EBITDA
was compared against the figure implied by the file's own PBT
(`PBT + Depreciation + Interest − Other Income`), under both sign conventions:

| | error adding | error subtracting |
| --- | --- | --- |
| 40 manufacturer-years | up to **31.8%** (Cipla FY22) | **0.0%**, every single year |
| Infosys, TCS | 0.0% | 0.0% (no inventory row at all) |

Maruti FY26 was out by 21%, BEL by 15–23% every year.

**Why it hid for so long.** Infosys was the first file tested, and it is a
services company with no inventory. It could not show the bug.

**What it teaches.** Two things. First, test on the awkward case, not the clean
one — the first test subject passing everything was luck, not validation.
Second, when you have a redundant relationship in the data, use it to *decide*
between hypotheses instead of reasoning about which is right. After the fix,
EBITDA reconciles to reported PBT exactly for all ten companies, so that check
went from firing on 6 of 10 (noise) to 0 of 10 — and now a warning means a real
exceptional item.

---

## 5. An identity from the plan that is simply false

The build plan specified a validation check: `PBT − Tax = Net Profit`. L&T and
Sun Pharma both failed it, on completely correct data.

**Root cause.** Screener's "Net profit" is profit attributable to the parent's
shareholders — **after** minority interest and after the share of profit of
associates. PBT and Tax are before. So for any group with partly-owned
subsidiaries the identity cannot hold:

| | residual as % of after-tax profit |
| --- | --- |
| L&T (LTIMindtree, LTTS, L&T Finance partly owned) | 15.0, 17.1, 16.1, 15.0, 16.1 — every year |
| Sun Pharma (Taro ~78% owned) | 3.9, 1.0, 0.8, 0.5, 0.7 |

**The wrong fix** would be loosening the tolerance to 20%, which makes the check
useless for its actual purpose (catching a column read off the wrong row).

**The fix.** Judge whether the residual **behaves like ownership or like a
mistake**: same sign in at least 3 of 5 years, and never more than 30% of
after-tax profit. L&T's dead-steady 15–17% passes and is explained in the
output; a one-off gap, a sign flip, or anything larger still fails. Both
directions are tested.

The residual is also now *kept*, not merely tolerated, as
`minority_and_associates` — because it is needed downstream.

**What it teaches.** A specification written from the single-company case can be
flatly wrong, and "the data fails my check" is sometimes "my check is wrong".
The resolution is not to weaken the check but to model the thing that was
missing.

---

## 6. Where minority interest does and does not belong

Having captured minority interest, where does it go? Checked against L&T's
annual report, Screener's `Equity Share Capital + Reserves` equals net worth
attributable to owners **exactly** (FY24–FY26: 86,359 / 97,656 / 109,290 cr),
and minority interest (16,190 / 17,748 / 19,241 cr) is *not* in it.

| | adjustment | why |
| --- | --- | --- |
| ROE | **none** | Net profit is attributable to owners and so is equity. The two already match. |
| ROCE | **add it** to capital employed | EBIT includes 100% of a partly-owned subsidiary's operating profit while equity includes none of the minority's net worth |
| EV | **add it** | Same reason: EBITDA includes all of the subsidiary, so the value compared with it must too |

For L&T FY26 this moves ROCE from **13.6% to 12.6%**. Getting it wrong in the
other direction would have flattered a conglomerate against a wholly-owned peer.

**What it teaches.** Numerator and denominator have to describe the same claim
on the same business. Most ratio mistakes in practice are a mismatch of scope,
not a mistake in arithmetic.

---

## 7. Calibrating a threshold against real data, not intuition

The check "this company has minorities, please supply the balance sheet figure"
needs a materiality threshold. My first version reused the ₹2 crore rounding
tolerance — and flagged **all ten companies**, including Infosys, whose residual
is 0.12% of profit. A check that fires on everything is worth nothing.

So I measured the actual distribution:

| | residual, share of net profit |
| --- | --- |
| L&T | 17.6–20.6% |
| Sun Pharma | 4.1% |
| Cipla | 1.7% |
| Infosys, TCS, HUL, Nestlé, Maruti, Eicher | 0.00–0.50% |
| BEL | **−0.6 to −1.9%** |

A 1% threshold separates the groups cleanly. And BEL revealed a second point:
its residual is **negative**, which is the share of profit of *associates* being
added below the tax line (its JVs) — the opposite situation, needing no addition
to capital employed. So only positive residuals count.

**What it teaches.** Thresholds should be set by looking at the distribution you
will actually run against. Also: a sign you did not expect is information, not
noise.

---

## 8. Derived capex can be an accounting illusion

The Screener export has no capex row, so capex is derived:
`Δ(Net Block + CWIP) + Depreciation`.

That works until something moves the asset base without cash being spent:

| | flagged | what actually happened |
| --- | --- | --- |
| Infosys, TCS, L&T | FY20 | Ind AS 116 put leased offices on the balance sheet |
| Hindustan Unilever | FY21, **43.9× depreciation** | the GSK Consumer / Horlicks merger |
| L&T | FY26, **−₹8,102 cr** | asset base shrank — a disposal, not spending |

Infosys FY20 derives to ₹10,538 cr of capex against ₹2,893 cr of depreciation.
Free cash flow for that year is overstated by thousands of crore, and it would
flow straight into a DCF as if it were a permanent spending level.

**Fix.** A warning when derived capex exceeds 3× depreciation or goes negative,
naming the years whose free cash flow should not be averaged into a projection.
It is a warning rather than fatal because a genuine factory build looks
identical from the outside, and the figure is still the best available — but it
must be labelled.

**What it teaches.** When a figure is derived from a difference of balances, any
accounting change to those balances contaminates it. Also: a check that fires on
9 of 10 companies is usually too noisy to be useful — this one is the exception,
because every hit marks a real event.

---

## 9. A 15-month year

**Symptom.** Nestlé India's FY24 revenue is ₹24,394 cr, between FY23's ₹16,897
cr and FY25's ₹20,202 cr. Growth of 44%, then a fall of 17%.

**Root cause.** Nestlé changed its financial year end from December to March, so
the period ending March 2024 is **15 months long**. Nothing grew and nothing
fell. Worse, every flow in that year is a quarter too big against a balance
sheet that is a position on a single date, so ROE came out at 135.6% instead of
108.5%.

**Fix, four parts:**
1. store the length of every period in months, measured from the previous period
   end (`31-Dec-2022 → 31-Mar-2024` = 15);
2. warn on any period that is not 12 months, and on any year end in an
   unexpected month;
3. for CAGR, use the **years actually elapsed between the two period-end dates**,
   not the difference between the FY labels — Nestlé's FY21→FY26 is 5.25 years;
4. annualise flows (× 12/15) wherever a ratio compares a flow with a position or
   with another period, and say so in the metric's note.

The last part needs care about *which* ratios. A margin is one flow over another
flow from the same period, so the adjustment cancels and must not be applied. A
level figure like free cash flow is left exactly as reported — it is a statement
of how much cash that period threw off — with a note saying how long the period
was.

Result: FY24 ROE 135.6% → 108.5% (matching FY23 exactly), and the FY24→FY25
revenue "fall" of −17% becomes **+3.5% real growth**, with the annualised
working shown.

A second, subtler issue: Nestlé's pre-change years end in December but get
labelled by the following March, so its "FY20" ended three months before every
other company's FY20. That cannot be fixed, only flagged — it is in the data
caveats file and prints in the memo.

**What it teaches.** Never assume a row labelled as a year is a year. Time is a
dimension of the data that has to be modelled explicitly, not inferred from a
label.

---

## 10. Some numbers are not in the file at all, and must not be invented

Two figures the memo needs cannot be derived from the export:

- **Minority interest** on the balance sheet (needed for ROCE and EV).
- **Exceptional items**: HUL's FY26 includes a ₹4,611 cr gain on the ice cream
  demerger and a ₹576 cr Labour Codes charge — net +₹4,035 cr, which is **26.8%
  of net profit**. Read as business performance, FY26 looks transformational.

And they genuinely cannot be inferred: once the expense signs were fixed,
Screener's PBT reconciles *exactly* from the Data Sheet rows, so there is no
residual from which an exceptional item could be detected. It is simply absent.

**Fix.** A `manual_figures.yaml` holding hand-entered figures from annual
reports, where **every entry requires a `source`** that travels with any ratio
computed from it, into the memo. A missing entry is reported in the validation
output ("ROCE is overstated and EV understated for these years") rather than
assumed to be zero.

**What it teaches.** The honest answer to "the data does not contain this" is a
cited manual input plus a visible statement of what its absence weakens —
not a default of zero, and not a plausible-looking estimate.

---

## 11. Every company came out overvalued

**Symptom.** The DCF ran across all ten companies and said every one was
expensive, by 19% to 83%. Nothing failed; the numbers were all plausible
individually.

**Why that is a bug report and not a finding.** The build plan's own sense check
asks that verdicts spread out. A model that calls the entire Nifty 100
overvalued is describing its own assumptions, not the market.

**The arithmetic was fine** — checked by hand for Infosys: year-1 revenue
178,650 × 1.122 = 200,448; terminal value 43,145 × 1.05 / 0.088 = 514,795,
discounted by 1.138⁵ = 1.9089 to 269,728; net *cash* of 13,025 correctly added
rather than subtracted.

**How the cause was located: a reverse DCF.** Instead of asking "what is it
worth", ask "what discount rate would make our model agree with the market
price", and bisect for it:

| | implied cost of equity | implied beta |
| --- | --- | --- |
| Infosys | 12.1% | 0.76 |
| TCS | 10.7% | 0.56 |
| L&T | 9.4% | 0.37 |
| Sun Pharma, Cipla | 8.0–8.3% | 0.17–0.21 |
| HUL, Nestlé, Maruti, Eicher, BEL | no rate above 7.5% explains the price | — |

Infosys at 0.76 and TCS at 0.56 are believable betas — for those two the model
and the market differ only in the discount rate. For the rest, no plausible
discount rate closes the gap, which proves the fault is in the *cash flows*
being projected, not the rate they are discounted at. Three causes, each
isolated to specific companies:

1. **Beta 1.0 for everybody** (none are in config), so every company is
   discounted at 13.8%. That penalises defensives hardest — which is exactly
   where the biggest gaps are.
2. **Terminal growth of 5% against a 13.8% rate** implies a terminal multiple of
   `1.05/0.088` = 11.9× final-year free cash flow. No five-year projection with
   that terminal multiple will ever justify a 60× earnings consumer staple.
3. **Only `Cash & Bank` is counted as cash.** Maruti's free cash flow margin
   comes out at 3.2% while it holds a large `Investments` balance that is
   effectively treasury — but `Investments` also holds strategic stakes
   elsewhere (L&T's finance arm, BEL's JVs), so it cannot be reclassified
   across the board.

**What it teaches.** When a model disagrees with the market everywhere, the
model is usually wrong. The reverse DCF is the tool that makes the disagreement
diagnosable: it converts "the share is 19% expensive" into "the market is
pricing a 12.1% cost of equity against our 13.8%", and an analyst can argue
about an assumption in a way they cannot argue about a conclusion.

---

## 12. "Not meaningful" is a real answer

A recurring design decision rather than a bug. Several ratios have inputs for
which no number is correct:

| Ratio | not meaningful when | why a number would be worse |
| --- | --- | --- |
| Any CAGR | either end ≤ 0 | the root of a negative number is not a growth rate; growth "from" a loss means nothing |
| Interest coverage | interest = 0 | coverage is unbounded. Infosys FY17–FY19 had no interest cost — and a huge number here would later be *averaged into a scorecard pillar* |
| ROE, D/E, P/B | equity ≤ 0 | a return on negative net worth has no meaning |
| Cash conversion | net profit ≤ 0 | the sign of cash over a loss says nothing about cash quality |

So every metric carries `value=None` plus a note saying why, and displays as
`n/m`. The interest coverage case is the one worth telling: returning a large
number instead of `n/m` would have quietly corrupted a *score*, several steps
away from where the problem was.

**What it teaches.** Make "no valid answer" representable in your data model
from the start. If the only way to say "undefined" is a sentinel number, the
sentinel will eventually be used in arithmetic.

---

## 13. Country risk, counted twice

**The error.** The discount rate was built as
`India 10-year G-sec yield + beta × Damodaran's India ERP`. That looks right and
is wrong, because it charges India's country risk twice: a rupee G-sec yield
*contains* India's own default risk, and Damodaran's India ERP *already
includes* the country risk premium.

**The fix**, which is Damodaran's own method:

```
riskless INR rate = bond yield 7.30% - India default spread 1.87% = 5.43%
r                 = 5.43% + beta x ERP 7.08%
```

**Worth about 1.1 points of discount rate** once a stale bond yield was also
corrected (+0.80 on the yield, −1.87 on the spread). Infosys' cost of equity
went from 12.4% to 11.2%, and its fair value from a 6% discount to a 12%
premium to the market price — the sign of the conclusion changed on one
conceptual error in a single line of arithmetic.

**What it teaches.** The three inputs to a CAPM rate are not independent: what
each one includes has to be checked against what the others include. They are
now stored as three separate config entries, each with its own source and date,
precisely so that the question "does this already include country risk?" is
answerable by reading the file.

---

## 14. The right figures attached to the wrong export

**Symptom.** None, which is the point. L&T's standalone (parent-company only)
Screener export loaded, passed all four fatal checks, and looked fine. Then
the FY26 row was printed field by field. It carried a minority interest of
₹19,241 cr and an exceptional item of −₹1,154 cr. Both are **consolidated**
figures. A parent-company statement has no minority interest at all, and the
confirmed standalone exceptional (−₹7,121.73 cr = Hyderabad Metro impairment
−₹6,013.00 cr + Labour Codes −₹1,108.73 cr, pre-tax) was in the config but
never read.

**Root cause.** `load_financials(subfolder="standalone")` reused the same parser
and the same lookup of hand-entered figures as the consolidated load. The
lookup was keyed by ticker, so it returned L&T's whole block, and its top-level
entries are consolidated numbers. The standalone figures sat in a nested
`standalone:` block that nothing read.

**Why it mattered.** The core DCF for the sum of the parts subtracts minority
interest from enterprise value. On that row it would have subtracted ₹19,241
cr (₹140 a share) that does not exist. No check could fire: the PBT identity,
units and jumps all concern the export, and the hand-entered figures were
real, correctly sourced numbers. They were just about a different entity.

**Fix.** A standalone load reads only the `standalone:` block. A test loads the
same fake file as consolidated and as standalone and asserts that each picks up
only its own figures.

**What it teaches.** Provenance needs to say *which entity* a figure describes,
not just which document it came from. "L&T Annual Report FY26" is a correct
source for both ₹19,241 cr and −₹7,121.73 cr. Only one of them belongs to the
parent company.

---

## 15. Smaller things worth knowing

- **openpyxl read-only mode** pads rows with `EmptyCell`, which has `.value` but
  no `.column`. Checking `cell.value is None` before touching `.column` avoids
  an `AttributeError` on every blank cell.
- **The workbook's formatted `Profit & Loss` sheet is useless** with
  `data_only=True`: it is formula-driven with no cached values, so every cell
  reads `None`. Only the `Data Sheet` has real numbers. Worth checking before
  assuming a nicer-looking sheet is the better source.
- **yfinance returns timezone-aware timestamps** for Indian tickers;
  `.dt.tz_localize(None)` raises on an already-naive series, so the timezone has
  to be tested for rather than stripped unconditionally.
- **Pydantic copies the lists you give it.** The peer comparison was built as a
  model first and then had notes appended to `comparison.notes` — and every one
  of those notes silently vanished, because validation had already copied the
  list. Build the model last, after all its content exists. A test caught this;
  nothing would have raised.
- **Market cap cross-check.** The export's own `Market Capitalization` cell says
  ₹499,330 cr for Infosys; price × our share count gives ₹498,393 cr — 0.19%
  apart, the difference being the FY26 year-end share count against today's.
  Two independent sources agreeing is worth more than either alone, and it was
  the final confirmation that the share-unit bug was really fixed.

---

## Questions an interviewer might ask

**"How do you know the numbers are right?"**
Three independent layers. Deterministic validation on the inputs (four fatal
checks: the PBT identity, no missing years, units in ₹ crore, no 10× jumps).
Redundancy inside the data used as a cross-check — EBITDA computed from expense
rows must reconcile to the reported PBT, and it does to 0.0% for all ten
companies. And every metric carries its formula and inputs, so any figure can be
recomputed by hand; the 180 values that were checked independently against the
raw files all matched within 0.1%.

**"What was the hardest bug?"**
The `Change in Inventory` sign, because nothing failed — EBITDA was just 15–23%
too low for every manufacturer. The lesson is in how it was found: not by
reasoning about accounting, but by noticing the errors were systematically
negative, then testing both sign conventions against the file's own PBT across
all 40 company-years.

**"Why not just ask an LLM to read the financials?"**
Because of entries 4, 5, 6 and 9 in this file. Each is a case where the numbers
look plausible and are wrong, and where being right requires a decision — which
sign convention, which definition of capital employed, whether a year is 12
months — that has to be made once, written down, tested, and applied the same
way every time. The AI layer in this project writes prose around numbers it is
not allowed to produce, and a checker rejects any figure it invents.

**"What would you do differently?"**
Test the awkward case first. Infosys passing everything first time was luck — it
is a services company with no inventory, no minority interest and no year-end
change, so it could not reveal three of the biggest bugs. A deliberately chosen
first subject (a conglomerate like L&T) would have surfaced them a week earlier.

**"What's still weak?"**
Capex is derived from balance-sheet differences, so acquisition and lease years
are unreliable and are flagged rather than fixed. Exceptional items and minority
interest depend on hand entry. Peer medians for BEL rest on two comparable names
plus two much smaller ones. All of these are recorded in the limitations rather
than smoothed over.
