# Investment Memo Generator: Build Plan

## Instructions for the AI agent

You are helping build the project described in this file. Follow these rules:

- Build **one step at a time**, in order. Stop at the end of each step, show me how to run and check it, and wait for my go-ahead before the next step.
- I will do Step 1 (scope, template, hand-written benchmark memo) and the data downloads myself. Start with the code for Step 2.
- Keep every assumption (thresholds, weights, discount rate, growth caps, peers) in `config/` files. Never hard-code them.
- Put a short plain-English comment above every function saying what it does, with the formula where there is one.
- Write pytest tests for every formula and every rule.
- Never invent financial data. If data is missing or fails validation, stop and tell me.
- Keep a `NOTES.md` that records each design decision and why it was made.
- Never put API keys in code or commit them to Git. Use environment variables or Streamlit secrets.
- Each step ends with a **Done when** line. The step is only finished when that line is true.

---

## What we're building

A web app where you type an Indian listed company's ticker and get a 2–3 page investment memo in under a minute. Every number in the memo is calculated by code and traceable to its source, and the AI only writes the prose around those numbers.

**What makes it stand out from a "ChatGPT wrapper"**

- **Deterministic finance core:** ratios, valuation and red flags are computed in Python, not guessed by an AI model.
- **Explainable verdict:** the Buy / Hold / Sell call comes from a scorecard you designed, and the memo shows how each score was reached.
- **No made-up numbers:** a checker rejects any AI-written sentence containing a figure that isn't in the computed data.
- **Citations:** each figure links back to its source (annual report, quarterly result, price data).
- **Benchmarked:** you compare its output with memos you wrote by hand and report how close it gets.

## Architecture

The app is a pipeline of six stages; each stage hands clean, saved data to the next, so any number can be traced backwards.

1. **Data layer:** fetch and clean 5–10 years of financials and prices; save them with their source.
2. **Metrics engine:** compute growth, profitability, efficiency, leverage and cash-flow ratios.
3. **Valuation engine:** DCF (bear, base, bull) plus valuation against peers.
4. **Rules and scorecard:** run red-flag checks and score the company on five pillars; turn the score into a verdict.
5. **Narrative layer:** an AI model turns the computed facts into memo prose; a checker blocks any invented number.
6. **Output:** render the memo as a web page and a PDF with charts and a sources list.

Steps 2, 3 and 4 all read from the same saved data, and their results are merged into one **facts file** (JSON) that steps 5 and 6 use. That facts file is the single source of truth.

**Tech stack**

| Layer | Tool | Why |
| --- | --- | --- |
| Language | Python 3.11+ | Standard for finance and data work |
| Data handling | pandas | Tables of financials and prices |
| Charts | Plotly or matplotlib | Revenue, margin and valuation charts |
| Validation | pydantic | Enforce the data schema; catch bad inputs |
| AI model | Any API model (Claude, GPT, Gemini) or a local model via Ollama | Writes the narrative only |
| Web app | Streamlit | A working app in pure Python, no front-end code |
| PDF | WeasyPrint or Jinja2 + HTML | Memo as a downloadable PDF |
| Tests | pytest | Check every formula and rule |
| Hosting | Streamlit Community Cloud or Hugging Face Spaces | Free public demo link |

**Folder structure**

```
memo-generator/
  data/            # cached raw and cleaned data, one folder per company
  src/
    fetch.py       # data layer
    clean.py       # cleaning and validation
    metrics.py     # ratios
    valuation.py   # DCF and peers
    rules.py       # red flags
    scorecard.py   # pillar scores and verdict
    narrative.py   # AI writing + number checker
    render.py      # HTML and PDF
  templates/       # memo layout (HTML)
  config/
    assumptions.yaml   # discount rate, growth caps, thresholds, weights
    peers.yaml         # peer groups by sector
  tests/           # pytest files
  app.py           # Streamlit app
  NOTES.md         # design decisions
  README.md
```

## Step 1: Scope, memo template and a benchmark memo (done by me)

**1.1 Scope**

- Universe: Nifty 100 companies only, excluding banks, NBFCs and insurers (lenders need different metrics; version 2).
- 10 test companies across 4–5 sectors (e.g. 2 IT, 2 FMCG, 2 auto, 2 pharma, 2 capital goods).
- Horizon: 12-month view.

**1.2 Memo template** (2–3 pages)

1. Header: company, sector, price, market cap, verdict, fair value range, date
2. Investment thesis: 3 bullet points
3. Business snapshot: what it does, segments, revenue mix
4. Financial performance: 5-year table and 2 charts (revenue and profit; margins)
5. Quality and balance sheet: ROE, ROCE, debt, cash conversion
6. Valuation: DCF range, peer comparison, P/E vs its own history
7. Red flags and risks
8. Scorecard: five pillar scores and how the verdict was reached
9. Sources and assumptions
10. Disclaimer

**1.3 Benchmark memo:** one memo written by hand for one test company, used in Step 8.

**1.4 Disclaimer on every memo:** "Educational project. Not investment advice. The author is not a SEBI-registered research analyst."

## Step 2: Data layer

Get clean, validated financials into one standard format, with the source saved next to every number.

**2.1 Data sources**

| Data | Source | Notes |
| --- | --- | --- |
| Share price history | yfinance (NSE tickers end in `.NS`, e.g. `INFY.NS`) | Good for prices, weaker for Indian financial statements |
| 10-year financials | Screener.in Excel export, downloaded manually by me into `data/<ticker>/raw/` | Code must parse these files; do not scrape |
| Official figures | Annual reports and quarterly results | Used to verify |
| Peer groups | `config/peers.yaml` | Filled in by me |

**2.2 Standard schema:** one row per financial year with columns `revenue`, `ebitda`, `depreciation`, `interest`, `pbt`, `tax`, `net_profit`, `total_equity`, `total_debt`, `cash`, `operating_cash_flow`, `capex`, `shares_outstanding`, `debtors`, plus `source` and `fetched_on`. Implement as a pydantic model.

**2.3 Validation checks** (run after every load)

- PBT minus tax equals net profit (within rounding).
- No year missing in the 5-year window.
- Units consistent (all ₹ crore).
- No sudden 10× jumps (units error).

If a check fails, no memo is generated; the app shows which check failed and why.

**2.4 Cache** raw and cleaned data under `data/<ticker>/` with the download date.

**Done when:** all 10 companies load, pass validation and are cached.

## Step 3: Metrics engine

One function per ratio, each returning the value, formula and inputs.

**3.1 Ratios** (each of the last 5 years)

| Pillar | Metrics |
| --- | --- |
| Growth | Revenue CAGR, profit CAGR, EPS CAGR (3- and 5-year) |
| Profitability | EBITDA margin, net margin, ROE, ROCE |
| Balance sheet | Debt-to-equity, interest coverage, net cash or net debt |
| Cash quality | Operating cash flow ÷ net profit, free cash flow, debtor days |
| Valuation | P/E, EV/EBITDA, P/B, dividend yield |

**3.2 Formulas**

- CAGR = (Value_latest / Value_n_years_ago)^(1/n) − 1
- ROE = Net Profit / Average Shareholders' Equity × 100
- ROCE = EBIT / (Equity + Debt) × 100
- Interest Coverage = EBIT / Interest Expense
- Cash Conversion = Operating Cash Flow / Net Profit
- FCF = Operating Cash Flow − Capex
- EV/EBITDA = (Market Cap + Debt − Cash) / EBITDA
- Debtor Days = Debtors / Revenue × 365

**3.3 Output record per metric:**

```python
{"name": "ROE", "value": 24.3, "unit": "%", "year": "FY26",
 "formula": "Net Profit / Avg Equity x 100",
 "inputs": {"net_profit": 6120, "avg_equity": 25190},
 "source": "Annual report FY26"}
```

**3.4 Edge cases:** negative equity, zero interest, loss-making years (CAGR undefined when start value ≤ 0: return "n/m", never a wrong number).

**Done when:** all metrics compute for 10 companies and match my Excel within 0.1%.

## Step 4: Valuation engine

Fair value **range** from a DCF and a peer comparison.

**4.1 DCF**

1. Project FCF for 5 years: start from the 5-year revenue CAGR, fade towards the industry average, cap at the `growth_cap` in config.
2. Discount rate (CAPM): r = R_f + β × Equity Risk Premium (all three from `assumptions.yaml`).
3. PV = Σ (t = 1 to 5) FCF_t / (1 + r)^t
4. Terminal value: TV = FCF_5 × (1 + g) / (r − g), with g < r enforced.
5. Fair value per share = (PV + TV / (1 + r)^5 − Net Debt) / Shares Outstanding

**4.2 Scenarios**

| Scenario | Revenue growth | Margin | Discount rate |
| --- | --- | --- | --- |
| Bear | Base − 3 pts | Base − 2 pts | Base + 1 pt |
| Base | Faded historical CAGR | 5-year average | CAPM |
| Bull | Base + 3 pts | Base + 2 pts | Base − 1 pt |

**4.3 Peers:** P/E and EV/EBITDA vs peers in `peers.yaml` and vs own 5-year average; implied value = peer median multiple × company earnings (or EBITDA).

**4.4 Sensitivity table:** fair value across a grid of discount rates and terminal growth rates.

**Done when:** base-case DCF for the benchmark company matches my Excel DCF within 1%.

## Step 5: Red-flag rules and explainable scorecard

**5.1 Red-flag rules** (thresholds in `assumptions.yaml`)

| Rule | Trigger (example) | Why it matters |
| --- | --- | --- |
| Profit without cash | Cash conversion < 0.7 for 3 years | Profit may not be real cash |
| Rising debt | D/E > 1.5, or up 50% in 2 years | Financial risk |
| Weak interest cover | Interest coverage < 3 | Struggles to service debt |
| Shrinking margins | EBITDA margin down 3+ pts over 3 years | Losing pricing power |
| Growth slowing | Last-year revenue growth < half the 5-year CAGR | Momentum fading |
| Expensive vs peers | P/E > 30% above peer median without higher ROE or growth | Little margin of safety |
| Receivables piling up | Debtor days up 20+ in 2 years | Aggressive revenue booking |
| Low return on capital | ROCE < discount rate | Destroys value as it grows |

Each rule returns: triggered or not, severity (low / medium / high), the triggering numbers, and a one-line plain-English reason.

**5.2 Five-pillar scorecard** (0–10 each)

| Pillar | Weight | Scored on |
| --- | --- | --- |
| Growth | 20% | Revenue and profit CAGR |
| Quality | 25% | ROE, ROCE, margin stability |
| Balance sheet | 20% | Debt, interest cover, cash conversion |
| Valuation | 25% | Upside to base fair value, premium to peers |
| Red flags | 10% | Starts at 10; −2 per medium flag, −4 per high flag |

Score each metric on fixed bands from config (e.g. ROE > 20% = 10, 15–20% = 7, 10–15% = 4, < 10% = 1), average within the pillar. Overall score = Σ weight_i × pillar_i.

**5.3 Verdict**

| Overall score | Upside to base fair value | Verdict |
| --- | --- | --- |
| ≥ 7 | ≥ 15% | Buy |
| 5 to 7 | Any | Hold |
| < 5, or any high-severity red flag | Any | Avoid / Sell |

**5.4** The memo shows pillar scores as a bar chart, which metrics moved each pillar, and the rule that produced the verdict.

**Done when:** all 10 companies get a verdict, and every point of each score can be explained.

## Step 6: AI narrative with guardrails

**6.1 Facts file:** merge outputs of Steps 3–5 into one JSON; each fact has an id (e.g. `roe_fy26`).

**6.2 Prompt rules:** use only numbers in the facts file and cite each by id in square brackets; never change the verdict or fair value; mention every high-severity red flag; write one section per call with a word limit; neutral language, no hype words.

**6.3 Guardrail 1, number checker:**

```python
import re

def check_numbers(text, facts, tolerance=0.05):
    found = re.findall(r"\d[\d,]*\.?\d*", text)
    allowed = [float(v) for v in facts.values() if isinstance(v, (int, float))]
    bad = []
    for n in found:
        x = float(n.replace(",", ""))
        if not any(abs(x - a) <= tolerance * max(abs(a), 1) for a in allowed):
            bad.append(n)
    return bad  # empty list = section passes
```

On failure: regenerate (max 2 retries), then fall back to a template sentence built from the facts.

**6.4 Guardrail 2, citation checker:** every cited id exists; every number has a citation; ids become footnotes.

**6.5 Guardrail 3, verdict lock:** header, verdict and fair value are filled in by code, never by the AI.

**6.6 Log** prompt, raw AI answer and checker result for every run.

**6.7 Feedback loop:** after each memo I can rate each section 1–5 and edit it; save both versions. Use my best-rated or edited sections as examples in future prompts, and chart average ratings over time.

**Done when:** 10 memos generate with zero unverified numbers in the final text.

## Step 7: Memo output and web app

**7.1 Render:** Jinja2 HTML template following Step 1.2; charts (revenue and profit, margin trend, DCF range vs price, pillar scores); footnotes; sources and assumptions section; PDF via WeasyPrint.

**7.2 Streamlit app (`app.py`):** ticker picker; sidebar sliders for discount rate, terminal growth, growth cap (re-run valuation and verdict live); tabs for Memo, Workings, Red flags, Logs, Feedback; download buttons for PDF and facts JSON.

**7.3 Deploy** on Streamlit Community Cloud or Hugging Face Spaces; keys as secrets; cache generated memos so visitors don't trigger new AI calls.

**Done when:** a stranger can open the link, pick a company, move a slider and download a PDF.

## Step 8: Testing and evaluation

- pytest: formulas vs hand calculations; each red-flag rule fires on a test company built to trigger it and stays silent otherwise; number checker catches a planted fake number.
- Compare with the hand-written benchmark memo: metric accuracy, valuation gap, red flags found or missed, verdict match, blind readability rating by 3 people.
- Sense checks: verdicts spread out (not all Hold); known high-quality companies score well on quality; 1-point discount-rate change moves fair value sensibly.
- Optional look-back: run on data from one year ago and compare verdicts with actual 12-month performance (sense check only).
- Write limitations in the README.

**Done when:** a results table is ready for the README.

## Step 9: Presenting it

- README: pitch and demo link, screenshot/GIF, pipeline, why it's trustworthy, results table, limitations, how to run.
- 2-minute demo video and LinkedIn post.
- Resume bullets with real numbers.

## Schedule (about 6 weeks at 2–3 hours a day)

| Week | Build |
| --- | --- |
| 1 | Step 1 (me) and Step 2 |
| 2 | Step 3 |
| 3 | Step 4 |
| 4 | Step 5 |
| 5 | Steps 6 and 7 |
| 6 | Steps 8 and 9 |

**If time is short:** build Steps 1–5 with a template-filled memo first, then add the AI layer.

**Version 2:** learned scorecard weights (logistic regression / gradient boosting on Nifty 500 × 10 years, explained with SHAP, with strict train/test split by year and no look-ahead or survivorship bias); banks and NBFCs; automatic reading of quarterly result PDFs.
