"""
The standard data models: everything downstream reads these and nothing else.
"""

from datetime import date
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, field_validator


class FinancialYear(BaseModel):
    """One financial year of one company, all figures in Rs crore.

    `source` and `fetched_on` trace every row to its file; `derived` records the
    formula for any computed field.
    """

    model_config = ConfigDict(extra="forbid")

    label: str                      # "FY26"
    fiscal_year: int                # 2026 (the March it ends in)
    period_end: date                # 2026-03-31
    # Months since the previous period end (Nestle India's to March 2024: 15).
    # None for the oldest year.
    period_months: Optional[int] = None

    # Profit and loss
    revenue: float
    ebitda: float
    depreciation: float
    interest: float
    pbt: float
    tax: float
    net_profit: float

    # Balance sheet
    total_equity: float
    total_debt: float
    cash: float

    # Cash flow
    operating_cash_flow: float
    capex: Optional[float] = None   # derived; None in the oldest year

    # Per-share and working capital
    shares_outstanding: float       # in crore of shares
    debtors: float

    # Extras (dividend yield, capex derivation, unit checks)
    other_income: Optional[float] = None
    equity_share_capital: Optional[float] = None
    reserves: Optional[float] = None
    net_block: Optional[float] = None
    capital_work_in_progress: Optional[float] = None
    inventory: Optional[float] = None
    face_value: Optional[float] = None
    dividend_amount: Optional[float] = None
    # Screener's PRICE: row, the year-end share price in Rs (for own-history P/E).
    year_end_price: Optional[float] = None

    # PBT - Tax - Net Profit: positive is mostly minority interest (L&T 15-17% of
    # after-tax profit), negative mostly share of associates. Only the net is
    # available.
    minority_and_associates: Optional[float] = None

    # Total investments (treasury and strategic mixed); never treated as cash
    # without a manual split.
    investments: Optional[float] = None

    # From config/manual_figures.yaml, not from the export.
    # Non-controlling interests, added back in ROCE and EV. None = not supplied.
    minority_interest: Optional[float] = None
    # Signed as it hits profit (a charge is negative).
    exceptional_items: Optional[float] = None
    # The liquid (treasury) part of `investments`, netted off debt like cash.
    treasury_investments: Optional[float] = None

    # Source of each hand-entered field, printed beside numbers that use it.
    field_sources: dict[str, str] = {}

    # Provenance
    unit: str = "INR_crore"
    source: str
    fetched_on: date
    derived: dict[str, str] = {}

    # Never negative in real accounts (unlike profit, PBT and equity).
    @field_validator("revenue", "depreciation", "interest", "cash",
                     "total_debt", "debtors")
    @classmethod
    def must_not_be_negative(cls, value, info):
        if value < 0:
            raise ValueError(f"{info.field_name} is negative ({value}); "
                             "the file was probably parsed wrongly")
        return value

    @field_validator("shares_outstanding")
    @classmethod
    def must_be_positive(cls, value):
        if value <= 0:
            raise ValueError(f"shares_outstanding must be > 0, got {value}")
        return value

    # Period length in months, 12 when unknown.
    @property
    def months(self):
        return self.period_months if self.period_months else 12

    # True for a 12-month year (or an unknown length).
    @property
    def is_full_year(self):
        return self.months == 12

    # 12 / months: multiply a flow by this to annualise it.
    @property
    def annual_factor(self):
        return 12.0 / self.months

    # EBIT = EBITDA - Depreciation.
    @property
    def ebit(self):
        return self.ebitda - self.depreciation

    # Net debt = Total Debt - Cash - Treasury Investments.
    # Negative means net cash.
    @property
    def net_debt(self):
        return self.total_debt - self.cash - (self.treasury_investments or 0.0)

    # Investments not yet classified as treasury or strategic.
    @property
    def unclassified_investments(self):
        if self.investments is None:
            return 0.0
        return max(0.0, self.investments - (self.treasury_investments or 0.0))

    # Free cash flow = Operating Cash Flow - Capex. None when capex is unknown.
    @property
    def free_cash_flow(self):
        if self.capex is None:
            return None
        return self.operating_cash_flow - self.capex

    # Capital employed = Equity + Debt + Minority Interest.
    # (Equity + Debt when minority interest was not supplied.)
    @property
    def capital_employed(self):
        return self.total_equity + self.total_debt + (self.minority_interest or 0.0)

    # Net profit less exceptional items; None if none was supplied.
    @property
    def net_profit_excluding_exceptionals(self):
        if self.exceptional_items is None:
            return None
        return self.net_profit - self.exceptional_items


class CompanyFinancials(BaseModel):
    """The whole table for one company: oldest year first."""

    ticker: str
    company_name: str
    years: list[FinancialYear]
    source_file: str
    downloaded_on: date             # when the Screener file was saved
    fetched_on: date                # when we parsed it
    unit: str = "INR_crore"
    # Expected year-end month (3 for India), to spot others (Siemens: September).
    fiscal_year_end_month: int = 3
    # What the parser fixed or skipped, shown in the memo's sources.
    notes: list[str] = []

    # The most recent financial year in the table.
    def latest(self):
        return self.years[-1]

    # The last n financial years, oldest first (fewer if the file is shorter).
    def last_n(self, n):
        return self.years[-n:]

    # One year by label ("FY26"), or None.
    def year(self, label):
        for row in self.years:
            if row.label == label:
                return row
        return None

    # All year labels, oldest first.
    def labels(self):
        return [row.label for row in self.years]


class CheckResult(BaseModel):
    """The outcome of one validation check."""

    name: str
    passed: bool
    severity: str                   # "fatal" blocks the memo, "warning" does not
    message: str                    # plain English, shown in the app
    details: dict = {}              # the numbers that made it pass or fail


class ValidationReport(BaseModel):
    """All checks for one company."""

    ticker: str
    checked_on: date
    checks: list[CheckResult]

    # True if no fatal check failed; no memo is generated otherwise.
    @property
    def ok(self):
        return len(self.failures()) == 0

    def failures(self):
        return [c for c in self.checks
                if not c.passed and c.severity == "fatal"]

    def warnings(self):
        return [c for c in self.checks
                if not c.passed and c.severity != "fatal"]

    # One-line-per-check summary for the CLI and the app.
    def summary(self):
        lines = []
        for c in self.checks:
            mark = "PASS" if c.passed else ("FAIL" if c.severity == "fatal" else "WARN")
            lines.append(f"[{mark}] {c.name}: {c.message}")
        return "\n".join(lines)


class PriceSnapshot(BaseModel):
    """Latest share price and market cap, from yfinance."""

    ticker: str
    yahoo_symbol: str
    as_of: date                     # date of the latest close we have
    close: float                    # Rs per share
    currency: str = "INR"
    week52_high: Optional[float] = None
    week52_low: Optional[float] = None
    shares_outstanding_cr: Optional[float] = None
    market_cap_cr: Optional[float] = None
    source: str
    fetched_on: date


class Metric(BaseModel):
    """One computed ratio with its formula and inputs. `value` is None (printed
    "n/m") when not meaningful, and `note` says why."""

    model_config = ConfigDict(extra="forbid")

    key: str                        # "roe", machine name
    name: str                       # "ROE", for the memo
    value: Optional[float]
    unit: str                       # "%", "x", "days", "Rs cr", "Rs"
    period: str                     # "FY26", or "FY21-FY26" for a CAGR
    formula: str
    inputs: dict[str, Optional[float]]
    source: str
    note: Optional[str] = None

    # The fact id, e.g. "roe_fy26", "revenue_cagr_5y_fy21_fy26".
    @property
    def fact_id(self):
        slug = self.period.lower().replace("-", "_").replace(" ", "")
        return f"{self.key}_{slug}"

    # What the memo shows: "n/m" when the ratio is not meaningful.
    @property
    def display(self):
        if self.value is None:
            return "n/m"
        if self.unit == "%":
            return f"{self.value:.1f}%"
        if self.unit == "x":
            return f"{self.value:.2f}x"
        if self.unit == "days":
            return f"{self.value:.0f} days"
        if self.unit == "Rs cr":
            return f"{self.value:,.0f}"
        return f"{self.value:,.2f}"


class MetricSet(BaseModel):
    """Every metric computed for one company."""

    ticker: str
    company_name: str
    computed_on: date
    window_years: int
    metrics: list[Metric]
    notes: list[str] = []

    # One metric by key and period, or None if it was not computed.
    def get(self, key, period=None):
        for metric in self.metrics:
            if metric.key == key and (period is None or metric.period == period):
                return metric
        return None

    # Every metric with this key, oldest period first.
    def series(self, key):
        return [m for m in self.metrics if m.key == key]

    # All metrics for one financial year.
    def for_period(self, period):
        return [m for m in self.metrics if m.period == period]

    # {fact_id: metric} for the facts file.
    def by_fact_id(self):
        return {m.fact_id: m for m in self.metrics}


class ProjectedYear(BaseModel):
    """One projected year inside a DCF, so the whole working can be printed.

    Two stages, which use different drivers:
      * "explicit" - revenue projected on a growth path, cash flow as a margin
        on that revenue;
      * "fade" - growth and return on capital fading to their long-run levels,
        cash flow as NOPAT less the reinvestment that growth requires.
    """

    stage: str = "explicit"
    year: int
    growth: float                   # growth applied this year, as a fraction
    free_cash_flow: float           # Rs crore
    discount_factor: float          # 1 / (1 + r) ^ year
    present_value: float            # Rs crore

    # Explicit stage only
    revenue: Optional[float] = None
    fcf_margin: Optional[float] = None

    # Fade stage only
    nopat: Optional[float] = None
    roic: Optional[float] = None
    reinvestment_rate: Optional[float] = None    # growth / roic


class DcfResult(BaseModel):
    """One DCF scenario, with every input and intermediate figure kept."""

    scenario: str                   # "bear", "base", "bull"
    # "fcf_margin" ((OCF - capex) / revenue) or "nopat" (EBIT x (1 - t) less
    # reinvestment); the L&T core uses "nopat" to keep Other Income out.
    explicit_basis: str = "fcf_margin"
    discount_rate: float
    terminal_growth: float
    beta: float
    beta_source: str
    start_growth: float             # year 1 revenue growth
    fade_to_growth: float           # industry growth the explicit stage ends at
    fcf_margin: float
    ebit_margin: float = 0.0
    tax_rate: float = 0.0
    # Return on newly invested capital (the terminal value's growth charge).
    ronic: float = 0.0
    ronic_source: str = ""
    current_roic: float = 0.0
    terminal_reinvestment_rate: float = 0.0     # g / RONIC
    final_nopat: float = 0.0
    projections: list[ProjectedYear]
    present_value_of_projections: float         # the explicit stage
    present_value_of_fade: float = 0.0
    terminal_value: float
    present_value_of_terminal: float
    enterprise_value: float
    net_debt: float
    minority_interest: float
    equity_value: float
    shares_outstanding: float
    fair_value_per_share: float
    notes: list[str] = []

    # Terminal value's share of total value; above ~75% it is mostly assumption.
    @property
    def terminal_share(self):
        if self.enterprise_value == 0:
            return None
        return self.present_value_of_terminal / self.enterprise_value


class PeerMultiple(BaseModel):
    """One peer's multiples, for the median."""

    ticker: str
    company_name: str
    period: str                     # the peer's latest FY label
    period_end: date
    market_cap_cr: Optional[float] = None
    pe: Optional[float] = None
    ev_ebitda: Optional[float] = None
    # For "expensive vs peers": is a premium earned by returns or growth? (%)
    roe: Optional[float] = None                 # latest year
    revenue_cagr_3y: Optional[float] = None
    source: str
    note: Optional[str] = None


class PeerComparison(BaseModel):
    """The company against its peers, and what their multiples imply."""

    peers: list[PeerMultiple] = []
    unavailable: dict[str, str] = {}     # ticker -> why it could not be used
    median_pe: Optional[float] = None
    median_ev_ebitda: Optional[float] = None
    # Own clean P/E (excluding exceptional items), used by every comparison.
    own_pe: Optional[float] = None
    own_pe_reported: Optional[float] = None
    own_ev_ebitda: Optional[float] = None
    own_average_pe: Optional[float] = None       # own 5-year average, clean
    implied_value_from_pe: Optional[float] = None
    implied_value_from_ev_ebitda: Optional[float] = None
    notes: list[str] = []

    # Premium or discount to the peer median P/E, as a fraction.
    @property
    def premium_to_peer_pe(self):
        if not self.own_pe or not self.median_pe:
            return None
        return self.own_pe / self.median_pe - 1.0


class Sensitivity(BaseModel):
    """Fair value per share across a grid of discount rate and terminal growth."""

    discount_rates: list[float]
    terminal_growths: list[float]
    # values[i][j] is the fair value at discount_rates[i], terminal_growths[j].
    # None where the combination is not valid (g too close to r).
    values: list[list[Optional[float]]]


class Runway(BaseModel):
    """Years at a given pace needed to justify the price. `years` is None when
    the pace is below the discount rate; the value then converges to `ceiling`."""

    label: str                      # "recent pace (5y CAGR)"
    growth: float
    years: Optional[float] = None
    ceiling: Optional[float] = None     # per share, when there is no answer
    note: Optional[str] = None


class Valuation(BaseModel):
    """The full valuation for one company."""

    ticker: str
    company_name: str
    computed_on: date
    current_price: Optional[float] = None
    scenarios: dict[str, DcfResult] = {}
    peers: Optional[PeerComparison] = None
    sensitivity: Optional[Sensitivity] = None
    # Reverse DCF: the rate (and beta) at which the base case equals the price.
    implied_discount_rate: Optional[float] = None
    implied_beta: Optional[float] = None
    implied_rate_note: Optional[str] = None
    # The growth the price is paying for, against what was delivered.
    implied_start_growth: Optional[float] = None
    implied_average_growth: Optional[float] = None
    implied_growth_note: Optional[str] = None
    # "above" or "below" when no growth in range explains the price; the
    # scorecard scores the two opposite ways.
    implied_growth_outside: Optional[str] = None
    # Years of recent growth and current ROIC needed to justify the price, at
    # two paces (the window changes the answer).
    runways: list["Runway"] = []
    historical_growth: Optional[float] = None
    historical_growth_period: Optional[str] = None

    # Riskless rate (bond yield less default spread) and the discount rate's
    # inputs with sources and dates.
    riskless_rate: Optional[float] = None
    rate_sources: dict[str, str] = {}
    notes: list[str] = []

    # The base case (used by the verdict).
    def base(self):
        return self.scenarios.get("base")

    # Low, base and high fair value per share.
    def fair_value_range(self):
        bear = self.scenarios.get("bear")
        base = self.scenarios.get("base")
        bull = self.scenarios.get("bull")
        return (bear.fair_value_per_share if bear else None,
                base.fair_value_per_share if base else None,
                bull.fair_value_per_share if bull else None)

    # Upside to the base case fair value, as a fraction of today's price.
    def upside_to_base(self):
        base = self.base()
        if not base or not self.current_price:
            return None
        return base.fair_value_per_share / self.current_price - 1.0


class InvestmentsSplit(BaseModel):
    """The parent's single Investments row, split three ways from the annual
    report, and what each part does in the sum of the parts.

      * listed subsidiaries at cost - excluded: valued at market instead;
      * unlisted subsidiaries and JVs - a sum-of-the-parts line at book value;
      * treasury - netted off debt as cash.

    Any part not yet read from the annual report is valued at zero, which is
    conservative, and `gap_note` says so for the memo.
    """

    period: str
    total_cr: float                         # Screener's Investments row
    listed_at_cost_cr: Optional[float] = None
    unlisted_at_book_cr: Optional[float] = None
    treasury_cr: Optional[float] = None
    unclassified_cr: float = 0.0            # in none of the three: valued at zero
    provisional: bool = True
    sources: dict[str, str] = {}
    # What each line is made of, from the annual report note: {line: [{name,
    # value}]}. Treasury lists InvITs separately, being less liquid.
    components: dict[str, list[dict]] = {}
    gap_note: Optional[str] = None
    notes: list[str] = []


class SumOfTheParts(BaseModel):
    """A parent valued as its own business plus what it owns (L&T).

        equity value = core DCF equity            (standalone EBIT, core net debt)
                     + listed stakes at market x (1 - holding discount)
                     + unlisted subsidiaries and JVs at book
    Treasury investments enter through core net debt.
    """

    ticker: str
    company_name: str
    computed_on: date
    current_price: Optional[float] = None
    shares_outstanding: float
    core: dict[str, DcfResult] = {}             # bear / base / bull
    core_notes: list[str] = []
    # The base case with the explicit stage on the historical OCF - capex
    # margin instead of EBIT: one line in the output, never the headline.
    cash_basis_sensitivity: Optional[dict] = None
    listed_stakes: list[dict] = []
    listed_stakes_gross_cr: float = 0.0
    listed_stakes_complete: bool = False
    holding_company_discount: float             # the headline one, from config
    holding_discounts_shown: list[float] = []
    investments: InvestmentsSplit
    # Cash-like, netted off core debt beside treasury, under its own label.
    held_for_sale_cr: Optional[float] = None
    held_for_sale_label: Optional[str] = None
    held_for_sale_source: Optional[str] = None
    excluded_from_core: list[str] = []
    reconciliation: CheckResult
    # fair value per share by scenario, then by holding discount. None when
    # the revenue reconciliation failed and the figure was withheld.
    per_share: Optional[dict[str, dict[str, float]]] = None
    per_share_withheld_reason: Optional[str] = None
    # Gaps the memo must print beside the figure, conservative or not.
    known_gaps: list[str] = []
    notes: list[str] = []


class RedFlag(BaseModel):
    """One red-flag rule's answer for one company.

    `status` is "triggered", "clear" or "not_evaluated". A rule whose inputs
    are missing is not evaluated and says why; it is never quietly clear.
    """

    rule: str                       # "profit_without_cash"
    name: str                       # "Profit without cash"
    status: str
    severity: str                   # low / medium / high
    reason: str                     # one plain sentence
    numbers: dict[str, Any] = {}    # what the rule looked at

    @property
    def triggered(self):
        return self.status == "triggered"


class ScoredItem(BaseModel):
    """One metric or signal inside a pillar, with the band that scored it.

    `score` is None when the input is missing: the item then drops out of the
    pillar's average instead of scoring zero, and `basis` says why.
    """

    key: str
    name: str
    value: Optional[float] = None
    display: str = "n/m"
    score: Optional[float] = None
    basis: str                      # "18.3% is at least 15 -> 10", or why dropped
    sub_items: list["ScoredItem"] = []
    # The working behind a computed value, for the facts file (e.g. g_implied
    # and the P/E, r and ROE it came from).
    extra: dict[str, Any] = {}

    @property
    def dropped(self):
        return self.score is None


class Pillar(BaseModel):
    """One of the five pillars: its items, its score and its weight."""

    key: str
    name: str
    weight: float                   # from config
    score: Optional[float] = None   # None when every item dropped out
    items: list[ScoredItem] = []
    notes: list[str] = []


class Scorecard(BaseModel):
    """The flags, pillars and verdict for one company, each point traceable to
    a band in config."""

    ticker: str
    company_name: str
    computed_on: date
    current_price: Optional[float] = None
    upside: Optional[float] = None
    upside_source: str = ""
    # The growth today's P/E implies, from the value driver formula, as a
    # fraction. Printed in the memo beside what the company has achieved.
    implied_growth: Optional[float] = None
    # Trailing P/E as reported and excluding exceptional items; the second is
    # the one every P/E-based signal uses. Both are printed.
    pe_reported: Optional[float] = None
    pe_clean: Optional[float] = None
    flags: list[RedFlag] = []
    pillars: list[Pillar] = []
    # Weights after any empty pillar is taken out and the rest rescaled.
    weights_used: dict[str, float] = {}
    overall: Optional[float] = None
    verdict: str
    verdict_rule: str               # which line of the verdict table fired
    verdict_reason: str
    notes: list[str] = []

    def pillar(self, key):
        for pillar in self.pillars:
            if pillar.key == key:
                return pillar
        return None

    def triggered(self, severity=None):
        return [f for f in self.flags if f.triggered
                and (severity is None or f.severity == severity)]


class CompanyData(BaseModel):
    """The parsed table, validation report and price for one company."""

    ticker: str
    company_name: str
    financials: CompanyFinancials
    validation: ValidationReport
    price: Optional[PriceSnapshot] = None
    cache_dir: Optional[str] = None


class DataFileError(Exception):
    """The Screener file is missing, unreadable, or is missing a needed row.

    Raised instead of guessing a number.
    """


class DataValidationError(Exception):
    """A fatal validation check failed, so no memo may be generated.

    Carries the full report so the app can show which check failed and why.
    """

    def __init__(self, report):
        self.report = report
        reasons = "; ".join(f"{c.name} - {c.message}" for c in report.failures())
        super().__init__(f"{report.ticker}: validation failed ({reasons})")
