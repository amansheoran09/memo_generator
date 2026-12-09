"""
The standard shape of the data (Step 2.2).

Everything downstream - metrics, valuation, rules, memo - reads these models and
nothing else, so there is one definition of "a year of financials".
"""

from datetime import date
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, field_validator


class FinancialYear(BaseModel):
    """One financial year of one company, all figures in Rs crore.

    `source` and `fetched_on` travel with every row so any number in the memo
    can be traced back to the file it came from. `derived` records the formula
    used for any field that was computed rather than read off the sheet.
    """

    model_config = ConfigDict(extra="forbid")

    # Which year this is
    label: str                      # "FY26"
    fiscal_year: int                # 2026 (the March it ends in)
    period_end: date                # 2026-03-31
    # How long the period actually is, from the previous period end. Usually
    # 12, but a company changing its year end reports a long or short one -
    # Nestle India's period ending March 2024 is 15 months. None for the oldest
    # year in the file, which has no earlier period end to measure from.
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
    capex: Optional[float] = None   # None in the oldest year: it is derived
                                    # from the change in fixed assets, and the
                                    # year before it is not in the file.

    # Per-share and working capital
    shares_outstanding: float       # in crore of shares
    debtors: float

    # Extras the later steps need (dividend yield, capex derivation, unit checks)
    other_income: Optional[float] = None
    equity_share_capital: Optional[float] = None
    reserves: Optional[float] = None
    net_block: Optional[float] = None
    capital_work_in_progress: Optional[float] = None
    inventory: Optional[float] = None
    face_value: Optional[float] = None
    dividend_amount: Optional[float] = None
    # Screener's PRICE: row - the share price at each year end, in Rs. Lets
    # Step 4 compare today's multiple with the company's own history, and
    # cross-checks the yfinance price series.
    year_end_price: Optional[float] = None

    # PBT - Tax - Net Profit: the profit that does not belong to the parent's
    # shareholders. Positive is minority interest in partly-owned subsidiaries
    # (L&T runs at 15-17% of after-tax profit); negative means profit was added
    # below the tax line, usually the share of profit of associates. It is the
    # net of those items, not minority interest alone - Screener's Data Sheet
    # does not break them out.
    minority_and_associates: Optional[float] = None

    # Total investments on the balance sheet, as the export gives them: one row
    # mixing treasury holdings with strategic stakes. Never treated as cash
    # without a manual split (see treasury_investments).
    investments: Optional[float] = None

    # From config/manual_figures.yaml, not from the export.
    # Non-controlling interests on the balance sheet. EBIT includes all of a
    # partly-owned subsidiary's profit while equity includes none of the
    # minority's share, so ROCE and EV have to add this back. None means
    # nobody has supplied it, which is not the same as zero.
    minority_interest: Optional[float] = None
    # The amount inside reported net profit, signed as it hits profit, so a
    # charge is negative. Reported profit is still what ROE and EPS use.
    exceptional_items: Optional[float] = None
    # The part of `investments` that is treasury - liquid holdings parked in
    # funds or bonds, which is cash in all but name and so is netted off debt.
    # The rest is strategic and stays out of the valuation (or is valued
    # separately). Hand-entered, because the export does not split the row.
    treasury_investments: Optional[float] = None

    # Where a hand-entered field came from, e.g.
    #   {"minority_interest": "L&T Annual Report FY26, consolidated balance
    #    sheet"}
    # The memo prints this beside any number computed from it.
    field_sources: dict[str, str] = {}

    # Provenance
    unit: str = "INR_crore"
    source: str
    fetched_on: date
    derived: dict[str, str] = {}

    # These cannot be negative in a real set of accounts, so a negative value
    # means the file was parsed wrongly. Net profit, PBT and equity are left
    # free: losses and negative net worth are real.
    @field_validator("revenue", "depreciation", "interest", "cash",
                     "total_debt", "debtors")
    @classmethod
    def must_not_be_negative(cls, value, info):
        if value < 0:
            raise ValueError(f"{info.field_name} is negative ({value}); "
                             "the file was probably parsed wrongly")
        return value

    # A company always has shares outstanding; zero would break every
    # per-share number downstream.
    @field_validator("shares_outstanding")
    @classmethod
    def must_be_positive(cls, value):
        if value <= 0:
            raise ValueError(f"shares_outstanding must be > 0, got {value}")
        return value

    # Length of the period in months, falling back to 12 when the file gives
    # no earlier period end to measure from.
    @property
    def months(self):
        return self.period_months if self.period_months else 12

    # True for an ordinary 12-month year. An unknown length counts as a full
    # year, because the file offers nothing better; the validation report says
    # which years had no measurable length.
    @property
    def is_full_year(self):
        return self.months == 12

    # Multiply a flow - revenue, profit, cash flow - by this to put a long or
    # short period on a 12-month footing: 12 / 15 for a 15-month year.
    @property
    def annual_factor(self):
        return 12.0 / self.months

    # EBIT = EBITDA - Depreciation. Used by ROCE and interest coverage later.
    @property
    def ebit(self):
        return self.ebitda - self.depreciation

    # Net debt = Total Debt - Cash - Treasury Investments.
    # Negative means the company is net cash. Treasury investments are netted
    # off only where they have been identified by hand as liquid; the rest of
    # the Investments row is strategic and left alone.
    @property
    def net_debt(self):
        return self.total_debt - self.cash - (self.treasury_investments or 0.0)

    # Investments not yet classified as treasury or strategic. At any size this
    # is a gap in the valuation, and the output names the companies where it is
    # big enough to matter.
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
    # Minority interest is added because EBIT includes all of a partly-owned
    # subsidiary's profit while equity includes none of the minority's share.
    # When no minority interest has been supplied this is just Equity + Debt,
    # and the validation report says whether that is a gap.
    @property
    def capital_employed(self):
        return self.total_equity + self.total_debt + (self.minority_interest or 0.0)

    # Reported net profit with the exceptional item taken back out, when one is
    # known. None means no figure was supplied, not that there was none.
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
    # The month the financial year is expected to end in (3 for India). Kept on
    # the table so the checks can spot a company that ends its year elsewhere -
    # Nestle India in December before its change, Siemens in September.
    fiscal_year_end_month: int = 3
    # Anything the parser had to fix or skip, in plain English, so it shows up
    # in the memo's sources section instead of staying hidden.
    notes: list[str] = []

    # The most recent financial year in the table.
    def latest(self):
        return self.years[-1]

    # The last n financial years, oldest first (fewer if the file is shorter).
    def last_n(self, n):
        return self.years[-n:]

    # Look up one year by its label, e.g. "FY26". Returns None if absent.
    def year(self, label):
        for row in self.years:
            if row.label == label:
                return row
        return None

    # All year labels, oldest first.
    def labels(self):
        return [row.label for row in self.years]


class CheckResult(BaseModel):
    """The outcome of one validation check (Step 2.3)."""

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

    # True only if no fatal check failed. No memo is generated unless this is True.
    @property
    def ok(self):
        return len(self.failures()) == 0

    # Fatal checks that failed: these are the reasons a memo is refused.
    def failures(self):
        return [c for c in self.checks
                if not c.passed and c.severity == "fatal"]

    # Non-fatal checks that failed: worth showing, not worth stopping for.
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
    """One computed ratio, with its formula and the numbers that went into it
    (Step 3.3).

    `value` is None when the ratio is not meaningful - a CAGR from a loss, a
    coverage ratio with no interest cost, ROE on negative equity - and `note`
    says why. The memo prints "n/m" for those; it never prints a number that
    does not mean what it says.
    """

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

    # The id Step 6 cites facts by, e.g. "roe_fy26", "revenue_cagr_5y_fy21_fy26".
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
    """Every metric computed for one company (Step 3)."""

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

    # {fact_id: metric} for the facts file in Step 6.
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
    # How the explicit stage's cash flow is built: "fcf_margin" (operating cash
    # flow less capex, as a margin on revenue) or "nopat" (EBIT x (1 - t) less
    # the reinvestment growth needs). The L&T core uses "nopat" so that nothing
    # below EBIT - Other Income, subsidiary dividends - can reach it.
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
    # Return on newly invested capital, which decides what growth is worth in
    # the terminal value, and the return the fade stage starts from.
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

    # How much of the value comes from the terminal value rather than the five
    # projected years. Above about 75% the answer is mostly an assumption.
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
    # What the "expensive vs peers" rule needs beside the multiple: is a premium
    # earned by higher returns or faster growth? Both in percent.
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
    # Own P/E on earnings excluding exceptional items, which every comparison
    # uses; the reported multiple is kept beside it for the memo.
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
    """How long the company must keep up a given pace to justify the price.

    Reported at two paces - the recent 5-year CAGR and the long-run full-file
    CAGR - because the window changes the answer. `years` is None when no
    runway reaches the price, which happens whenever the pace is below the
    discount rate: the value then converges to `ceiling` and stops.
    """

    label: str                      # "recent pace (5y CAGR)"
    growth: float
    years: Optional[float] = None
    ceiling: Optional[float] = None     # per share, when there is no answer
    note: Optional[str] = None


class Valuation(BaseModel):
    """Everything Step 4 produces for one company."""

    ticker: str
    company_name: str
    computed_on: date
    current_price: Optional[float] = None
    scenarios: dict[str, DcfResult] = {}
    peers: Optional[PeerComparison] = None
    sensitivity: Optional[Sensitivity] = None
    # Reverse DCF: the discount rate at which the base case equals today's
    # price, and the beta that implies. None when no rate in range explains the
    # price, which is itself worth saying.
    implied_discount_rate: Optional[float] = None
    implied_beta: Optional[float] = None
    implied_rate_note: Optional[str] = None
    # The growth the price is paying for, against what the company has actually
    # delivered. This pair is the most useful line in the valuation: "the price
    # needs 18% and the company has managed 11%" is a statement a reader can
    # argue with, which a fair value is not.
    implied_start_growth: Optional[float] = None
    implied_average_growth: Optional[float] = None
    implied_growth_note: Optional[str] = None
    # When no growth rate in range explains the price, which side it fell off:
    # "above" (even the top of the range is worth less than the price) or
    # "below". Step 5 scores the two opposite ways, so it must not have to read
    # the note text to tell them apart.
    implied_growth_outside: Optional[str] = None
    # How many years the company would have to keep up its recent growth and
    # current return on capital to justify the price. Almost always answerable,
    # unlike the growth rate itself, because the rate is capped but the runway
    # is not.
    # The runway question answered at two paces, because the choice of window
    # changes the answer and the reader should see both.
    runways: list["Runway"] = []
    historical_growth: Optional[float] = None
    historical_growth_period: Optional[str] = None

    # The riskless rupee rate actually used (bond yield less default spread),
    # and the three rates behind the discount rate with their sources and
    # dates, so the memo can print where they came from.
    riskless_rate: Optional[float] = None
    rate_sources: dict[str, str] = {}
    notes: list[str] = []

    # The base case, which is the one the verdict uses.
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
    # This is what Step 5's verdict rule reads.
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
    """One red-flag rule's answer for one company (Step 5.1).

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
    """Step 5 for one company: the flags, the pillars and the verdict, with
    every point traceable to a band in config."""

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
    """Everything Step 2 produces for one company."""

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
