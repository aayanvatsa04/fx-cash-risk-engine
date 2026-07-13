# FX Value at Risk (VaR) Engine — V3

**Finmo Product Intern Project**
Built by Aayan Vatsa · June 2026

**Live App:** https://fx-cash-risk-engine.onrender.com

---

## What This Is

A proof-of-concept web application that computes parametric FX Value at Risk
for a multi-currency portfolio covering both current cash holdings and future
FX exposures (payables and receivables).

The engine implements the full delta-normal parametric VaR formula including
drift (μ ≠ 0), time-bucketed netting of future exposures, natural hedging
benefit computation, and cross-currency covariance adjustment.

Everything lives on a single unified page. The user enters their portfolio,
clicks Calculate once, and sees:

1. **Cash Spot Rate Sensitivity** — a simple scenario table showing how each
   cash holding's base-currency equivalent changes under fixed ±% spot rate
   shifts, with no covariance, volatility, or confidence level involved.
   Appears first, answering the intuitive "if USD moves 10% against SGD,
   what do I gain or lose?" question before the more technical parametric
   VaR figure right below it.
2. **Cash Book Risk** — standalone VaR on current cash holdings at user-
   specified T, with per-currency breakdown and covariance-adjusted total.
   Appears directly below its own Cash VaR Horizon dropdown, so the
   one input that affects this card sits right next to the card it affects.
   Includes a loss-distribution bell curve (V3.9) visualising what the VaR
   figure actually means — see the Loss Distribution Chart feature below.
3. **Consolidated Portfolio VaR** — single portfolio number using the exact
   min(Ti,Tj) cross-horizon covariance formula across all positions, with
   its own independent Portfolio Scenario sliders for a live "what-if"
   stressed figure on the same card. Also includes its own loss-distribution
   bell curve (V3.9), using the exact mean/std of the full portfolio's
   combined P&L distribution across every settlement horizon.
4. **Hedge Recommendations** — ranked forward-contract proposals that
   reduce Consolidated Portfolio VaR, triggered by a dedicated "Get Hedge
   Recommendations" button on the Consolidated VaR card. Separate from
   Calculate because it re-runs the full covariance engine once per hedge
   candidate (O(N) calls). Rows that would increase portfolio VaR are
   flagged with amber visual warnings so the treasurer knows where to stop.
5. **Bucketed Risk Detail** — full per-bucket technical breakdown: individual
   positions, net VaRs, natural hedge benefit, and diversification benefit
   per bucket. Analyst-level detail.
6. **Risk Dashboard** — headline stat cards, a net notional bar chart paired
   with a separate Component CFaR bar section below it, cumulative period
   filter, its own independent scenario simulation sliders, and hedge
   effectiveness table. Appears last, since it summarises numbers already
   computed in the five sections above rather than introducing new ones.

Sections 1–3 and 5–6 are driven by a single API response from one Calculate
click. Section 4 is triggered separately on demand via a dedicated button
(POST /recommend_hedges).

---

## Page Layout (Results Order)

```
① Global Settings + inputs (cash positions, horizon, future exposures)
② Calculate VaR button
   ── results appear below ──
③ Cash Spot Rate Sensitivity (simple % scenario table on cash, no covariance/VaR)
④ Cash Book Risk (standalone cash VaR at user-specified T)
   └── Loss Distribution chart (V3.9): normal bell curve, shaded loss tail
       beyond the VaR cutoff, "Expected: {value}" label at the curve's peak
⑤ Consolidated Portfolio VaR (full portfolio, exact individual-T covariance)
   └── Portfolio Scenario sliders (±10% spot, ±25% vol) → Stressed Portfolio VaR
   └── Loss Distribution chart (V3.9) — same shared component as ④ above,
       fed by this card's own mean/std across all mixed settlement horizons
   └── ⬡ Get Hedge Recommendations button (triggers ⑥ below via POST /recommend_hedges)
⑥ Hedge Recommendations (shown only after button click — separate from Calculate)
   ├── Summary strip: Baseline VaR → Optimal Hedged VaR · % reduction
   ├── Ranked table: proposed forward per (currency, bucket), VaR before/after,
   │   marginal and cumulative reduction — amber row + ⚠ badge for any hedge
   │   that increases VaR (counterproductive due to covariance shift)
   └── PoC Simplifications disclaimer (forward rate ≈ spot, bucket midpoint T,
       cash excluded)
⑦ Bucketed Risk Detail (per-bucket netting, attribution, diversification)
⑧ RISK DASHBOARD (summary view, shown last)
   ├── Stat cards: Portfolio VaR · Spot Book VaR · Gross Standalone · Risk Reduction
   ├── Net Cashflow Exposure bar chart (net notional, labelled with its own value)
   ├── Component CFaR bars (separate horizontal bars, sorted by risk magnitude)
   │   NOTE: same currency order as Hedge Recommendations table — both rank by
   │   Component CFaR from the 'all' period, so the two sections reinforce each other
   ├── Scenario Simulation sliders (±10% spot, ±25% vol) — independent of ⑤'s sliders
   └── Natural Hedge Effectiveness table (per currency per bucket)
⑨ Model Notes & Limitations — always visible, independent of the Calculate
   button (renders on page load, before any input is entered; sections
   ③–⑧ above are hidden until the first successful Calculate response;
   section ⑥ additionally requires the explicit button click)
   (formula, confidence-level meaning, output-section definitions,
    Component CFaR, Gross Standalone Risk scope, market data sourcing,
    Known Limitations table)
```

---

## Features

- **Cash Spot Rate Sensitivity (V3.8):** A simple scenario table showing how
  each cash holding's base-currency equivalent changes under seven fixed spot
  rate scenarios (±20%, ±10%, ±5%, No Change) — deliberately simpler than the
  parametric VaR below it: no covariance, volatility, or confidence level
  involved. Answers the intuitive CFO question "if USD moves 10% against
  SGD, what do I gain or lose?" before the more technical Cash Book Risk
  figure. Cash positions only — forward exposures are excluded, since their
  payable/receivable direction needs additional sign logic already handled
  by the parametric VaR in Bucketed Risk Detail. Rendered entirely by
  `renderSensitivity()` in `calculator.html`, which reuses `spot_risk.positions`
  data already present in the `/calculate` response — no backend, engine, or
  `dashboard_engine.py` changes were required. Hidden at page load; shown
  only when cash positions exist.

- **Hedge Recommendation Engine (V3.8):** Proposes ranked FX forward contracts
  to reduce Consolidated Portfolio VaR, triggered by a dedicated "Get Hedge
  Recommendations" button on the Consolidated VaR card. Served by a new
  `POST /recommend_hedges` endpoint — deliberately separate from `POST /calculate`
  because it re-runs `calculate_consolidated_portfolio_var()` once per hedge
  candidate (O(N) engine calls), which is too expensive to include on every
  Calculate click.

  **Algorithm (four steps):**
  1. *Identify candidates* (`_identify_hedge_candidates()` in `exposure_engine.py`):
     group forward exposures by (currency, bucket), sum signed FCY notionals within
     each group. Each group with non-trivial net exposure becomes one candidate —
     a proposed forward in the exact opposite direction at bucket midpoint T.
     Cash is intentionally excluded: it is a liquid asset already held, not a
     forward obligation that needs hedging. Cash IS included in every Portfolio
     VaR measurement throughout the hedge sequence — it enters the covariance
     matrix at T=CASH_CONSOLIDATED_T_DAYS alongside all forwards and proposed
     hedges, so its natural offset against forward obligations is always captured.
  2. *Rank candidates*: primary sort by absolute Component CFaR of the currency
     (from the 'all' period, descending) — the same ranking that drives the Risk
     Dashboard Component CFaR bars, so the two sections are visually consistent.
     Secondary sort by absolute net notional within the same currency. Component
     CFaR is the right ranking signal because it already encodes cross-currency
     covariance: a large-notional currency that diversifies against another will
     rank lower than a smaller currency driving marginal portfolio risk.
  3. *Greedy cumulative pass* (`_run_cumulative_hedge_sequence()`): add each hedge
     to the running exposure list in ranked order, re-running the full min(Tᵢ,Tⱼ)
     covariance matrix after each one. This is necessary because the covariance
     structure changes as hedges are applied — the marginal reduction of hedge N
     depends on hedges 1…N-1 already being in place. Rows where marginal_reduction_abs
     < 0 (hedge increases VaR due to changed covariance structure) are flagged
     amber in the UI — they are honest, informative output, not errors.
  4. *Iterative filtered pass* (`_run_filtered_hedge_pass()`): remove counterproductive
     candidates from the greedy sequence and re-run until every remaining hedge
     reduces VaR, iterating at most N times (N = candidate count — provably
     terminates). Returns a second, clean sequence where every row has
     marginal_reduction_abs >= 0.

  **Two-table output and comparison panel (Option 2):** the UI shows both sequences
  side by side so a treasurer can compare them directly. A comparison panel at the
  top gives the headline figures (baseline VaR, greedy result with amber count,
  filtered result with iteration count). The greedy table follows with amber rows
  intact. A methodology note explains the algorithm's limitations. The filtered
  table follows with all rows teal, re-ranked 1–N within the clean list.

  **IMPORTANT — the filtered sequence is NOT guaranteed to be globally optimal.**
  Removing a counterproductive candidate can change the covariance environment for
  subsequent hedges, potentially making them more or less effective. In some
  portfolios the greedy total may actually produce more reduction than the filtered
  total. True global optimisation (evaluating all 2^N candidate subsets) is a
  planned future upgrade — for N ≤ 8 this is at most 256 engine calls, which
  is computationally feasible.

  **`recommend_hedges()` response keys:**
  - `recommendations` — greedy sequence (unchanged, backward-compatible)
  - `fully_hedged_var` — greedy fully hedged VaR (unchanged, backward-compatible)
  - `filtered_recommendations` — clean filtered sequence, all marginals >= 0
  - `comparison` — side-by-side summary: greedy and filtered counts, VaRs,
    reduction percentages, removed candidates list, iteration count

  **PoC simplifications disclosed in the UI:**
  - Forward rate ≈ spot rate (interest rate parity not modelled)
  - Settlement dates are bucket midpoint T (e.g. 42 days for Bucket 2), not
    the theoretically optimal exposure-weighted average T within the bucket
  - Cash positions excluded from candidates (but included in all VaR measurements)

  **Mathematical validity:** treating a hedging forward as a regular opposing
  exposure in the signed exposure vector is not an approximation — it is exact.
  F (the locked forward rate) is a constant that drops out of the variance
  calculation: for a perfectly matched hedge, both the volatility term (sᵀΣs)
  and drift term (sᵀμ_T) cancel exactly to zero via [+E, −E]. For imperfect
  T-match, the engine correctly captures the residual risk through the
  min(Tᵢ,Tⱼ) formula with no special-casing needed.

- **Cash Book Risk:** Standalone parametric VaR on cash holdings at user-
  specified T. Per-currency breakdown. Portfolio total is covariance-adjusted
  (currencies are not perfectly correlated — diversification benefit shown).
  A plain-language explainer states the confidence level via its complement
  probability (e.g. "5% chance this is exceeded" at 95% confidence) and notes
  the model doesn't cap the tail. When 2+ currencies are held, a teal strip
  states the diversification saving up front, backed by a two-bar visual
  comparing the gross standalone sum against the diversified portfolio VaR
  on a shared scale — see "Cash Book Risk — Diversification Benefit Display"
  below for the full design rationale.

- **Loss Distribution Chart (V3.9):** A normal-distribution bell curve on
  both the Cash Book Risk and Consolidated Portfolio VaR cards, visualising
  what the VaR figure actually means rather than leaving it as an abstract
  number. Shows:
  - The full P&L distribution — mean (portfolio drift) and standard
    deviation (portfolio volatility) over the relevant horizon(s) — as a
    normal curve, which is the exact distribution the parametric VaR
    formula already assumes (not a new modelling choice layered on top).
  - The loss tail beyond the VaR cutoff, shaded, with a dashed vertical
    line and a "{100×(1−confidence)}% chance of exceeding this" label —
    reads correctly as "10%"/"5%"/"1%" at 90%/95%/99% confidence, since
    the label is always derived live from the Confidence dropdown, never
    hardcoded to one level.
  - An "Expected: {value}" label centred under the curve's own peak,
    stating the portfolio's mean P&L explicitly. Added because the peak
    sits at the portfolio's drift, not necessarily at the P&L = 0
    breakeven line — real currency pairs rarely have an exactly-zero
    historical daily mean return, so a portfolio with net long/short
    exposure across them will usually show some non-zero expected P&L.
    Without this label, a peak that isn't centred on 0 can look like a
    rendering bug rather than the correct reflection of real historical
    drift — this was confirmed by pixel-measuring two screenshots against
    the underlying mean/std values during development, which showed the
    peak rendering exactly at the mathematically correct position (dead
    centre of the mean ± 4σ plotted range) in both cases.

  **Architecture:** `var_engine.py`'s two covariance functions
  (`calculate_portfolio_var_cov`, `calculate_portfolio_var_cov_mixed_t`)
  now return a 4-tuple instead of 2 — `portfolio_vol_T`/`portfolio_drift_T`
  were always computed internally on the way to the VaR figure, and are now
  exposed rather than discarded, so no duplicate covariance computation is
  needed anywhere else in the stack. `exposure_engine.py` threads these
  through `_add_covariance_to_spot_risk()` (Cash Book Risk) and
  `calculate_consolidated_portfolio_var()` (Consolidated Portfolio VaR).
  `dashboard_engine.py` packages `{available, mean, std_dev, var,
  confidence, horizon_days}` per card under a new `distribution` output
  key — no VaR math added there, consistent with that module's existing
  "pure transformation" charter. The curve itself (evaluating the standard
  Gaussian PDF at a range of x-values) is drawn client-side in
  `calculator.html`'s shared `renderVarDistributionChart()`, reused by both
  cards — this is a generic display formula, not proprietary VaR logic, so
  computing it in JS doesn't violate the "no VaR math in the frontend"
  principle, the same way `vol_part`/`drift_part` composition already
  happens in JS for the simulation sliders.

  **Verified across all three confidence levels:** `mean`/`std_dev` are
  confirmed identical regardless of the Confidence dropdown (they depend
  only on volatility/drift/horizon, never on the Z-score), while `var`
  scales monotonically as confidence increases — tested via a full
  `calculate_fx_var` → `prepare_dashboard_data` → `recommend_hedges` run at
  90%/95%/99%, plus a 7-scenario Node runtime test of the chart-rendering
  function itself (positive/negative/zero mean, a floored-VaR edge case,
  and a near-degenerate tiny-std case) confirming the curve peak always
  lands exactly on `mean`, the VaR cutoff line is never clipped off-canvas,
  and the percentage label always matches the selected confidence level.

- **Bucketed Risk Detail:** Cash holdings routed into Bucket 1 as synthetic
  long positions, netting against same-currency near-term payables.
  Forward exposures assigned to natural buckets by settlement date.
  Natural hedging benefit (within-currency netting) shown per bucket/currency.
  Covariance matrix applied across currencies within each bucket.
  Attribution rows show every exposure's standalone VaR, sorted by risk.

- **Gross Attribution (engine_runner.py only):** Standalone VaR per forward
  exposure at its bucket T with no netting applied. Reference view available
  via `engine_runner.py` — not shown in the web UI.

- **Consolidated Portfolio VaR (V2.4):** Single number across the full portfolio —
  cash + all forwards — using exact individual-position covariance with
  min(Ti, Tj) cross-horizon terms. Each exposure is a separate entry in the n×n
  covariance matrix. Natural hedging between same-currency positions falls out
  automatically through signed exposures (no explicit netting step needed).

- **Gross Standalone Risk:** Gross baseline includes both forward standalone
  VaRs (Section 3, bucket-midpoint T, no netting/correlation) AND cash
  standalone VaRs (at a fixed 10-trading-day horizon, no diversification).
  This makes the scope of the gross baseline consistent with
  consolidated_var, producing a clean apples-to-apples risk reduction
  percentage. The fixed cash horizon here is deliberately independent of
  the Cash VaR Horizon dropdown, which affects only the Cash Book Risk card.

- **Direction-Aware Formula:** Payables use short formula
  VaR = E × (Z × σ_T + μ_T); receivables and cash use long formula
  VaR = E × (Z × σ_T − μ_T).

- **Cross-Rate Construction:** Thinly traded pairs (e.g. MYR/SGD) automatically
  synthesised via USD legs.

- **Risk Dashboard — Cumulative Period Filter (V3):** Instead of showing one
  bucket at a time, the dashboard shows cumulative time windows (Next 1 month,
  Next 3 months, etc.). Each period runs the full covariance VaR calculation
  across all positions settling within that window, using each position's own
  actual T. Period VaR is decomposed into per-currency Component CFaRs via the
  Euler decomposition theorem — their sum equals the period VaR exactly.

- **Two Separate Bar Systems (V3.2):** The Risk Dashboard's Net Cashflow
  Exposure chart shows net notional bars only, each labelled with its own
  value (not Component CFaR) so the printed number always matches what the
  bar's height visually shows. Component CFaR has its own dedicated
  horizontal bar section directly below, scaled to its own range and sorted
  by risk magnitude — this replaced the V3 design where CFaR was printed
  inside the notional bars, which user testing found confusing (a currency
  could show near-zero notional but the chart's single largest CFaR label).
  Both bar systems share the same simulation sliders below them. As of
  V3.7, the Component CFaR bars' order and scale are locked at the moment a
  period first renders (no simulation applied yet) and stay fixed while the
  sliders are used afterwards — only each bar's own width/value moves, via
  a smooth CSS transition, rather than the whole section re-sorting and
  snapping on every tick.

- **Fixed Chart Detail Panel (V3.3):** Hovering a notional bar shows its
  Component CFaR, spot rate, vol, and horizon in a fixed-position DOM panel
  below the chart's legend — not a Chart.js floating tooltip. This replaced
  a real bug: a canvas-anchored tooltip box for the LAST bar gets flipped
  leftward by Chart.js to stay on-canvas, landing on top of the PREVIOUS
  bar's hover zone, so reading it by moving the mouse left immediately
  collapsed it. The fixed panel has no such failure mode for any bar, at
  any width. Defaults to the largest-exposure currency so it's never empty.

- **Portfolio Scenario Sliders (V3.2):** The Consolidated Portfolio VaR card
  has its own independent ±10% spot / ±25% vol slider pair, driving a live
  "Stressed Portfolio VaR" figure on that same card. This is a separate
  slider pair from the Risk Dashboard's Scenario Simulation sliders further
  down the page — moving one never affects the other. At 0%/0% the Stressed
  Portfolio VaR figure exactly equals the Consolidated Portfolio VaR above
  it, since both are computed from the same underlying covariance result
  (`cumulative_vars['all']` is mathematically guaranteed to equal
  `consolidated_var` — see the Cumulative Period Filter feature below).

- **Comma-Formatted Amount Inputs:** Cash balance and exposure amount fields
  display thousand-separator commas live as the user types (e.g. "2,000,000"),
  making order of magnitude immediately readable. These fields are
  `type="text"` rather than `type="number"` specifically to allow commas;
  `formatWithCommas()` reformats on every keystroke and `toRawNumber()`
  strips commas back out before the value is parsed and sent to the backend.
  The Python engine never sees a comma — this is purely a display-layer
  concern, fully isolated in `calculator.html`'s JS.

---

## File Structure

```
fx-cash-risk-engine/
├── app.py                  Flask web server — routes: GET /, POST /calculate,
│                           POST /recommend_hedges (V3.8)
├── var_engine.py           Core VaR math — σ, μ, parametric formula, covariance
├── exposure_engine.py      Business logic — dates, buckets, netting, unified output,
│                           hedge recommendation engine (V3.8)
├── dashboard_engine.py     Data transformation — engine output → chart-ready JSON
├── engine_runner.py        Standalone CLI runner — 8-section verification covering
│                           all engine outputs before any browser involvement, using
│                           real, live market data (see Testing and Continuous
│                           Integration below for how this differs from tests/)
├── tests/                  Automated pytest suite, run on fixed made up market data
│   ├── conftest.py         Shared fixtures — synthetic market data, a frozen "today"
│   ├── test_var_engine.py       Pure math unit tests (var_engine.py)
│   ├── test_exposure_engine.py  Full pipeline tests, all three confidence levels
│   └── test_dashboard_engine.py Tests for the 'distribution' output key
├── .github/
│   └── workflows/
│       └── tests.yml       GitHub Actions — runs the tests/ suite automatically
│                           on every push and pull request (see Testing and
│                           Continuous Integration below)
├── requirements.txt        Python dependencies for deployment
├── requirements-dev.txt    Extra dependencies needed only to run tests/ (pytest)
├── pytest.ini              Adds the repo root to Python's import path for pytest,
│                           so tests/ can import var_engine, exposure_engine, and
│                           dashboard_engine correctly
├── Procfile                Tells Render how to start the app
├── .gitignore              Files excluded from Git version control
├── templates/
│   └── calculator.html     Single unified page — form + all results sections
└── static/
    ├── css/
    │   └── dashboard.css   Shared design tokens and component styles
    └── js/
        └── dashboard.js    Chart.js rendering, slider simulation, hedge table
```

### Dependency chain (strictly one-directional)

```
HTTP Request
  ↓
app.py                    (web layer: routing, validation, JSON serialisation)
  ↓ imports                              ↓ also imports
exposure_engine.py             dashboard_engine.py
  ↓ imports                   (data transformation only — no VaR math)
var_engine.py
  ↓ imports
yfinance / numpy / pandas / scipy
```

Strict rules maintained across all files:
- `var_engine.py` has no knowledge of Flask, HTML, exposure logic, or dashboard.
- `exposure_engine.py` has no knowledge of Flask, HTML, or dashboard.
- `dashboard_engine.py` has no knowledge of Flask or HTML — it transforms dicts.
- `app.py` contains no financial math — only routing, validation, and engine calls.
- `dashboard.js` contains no VaR formulas — only arithmetic using pre-computed
  values (`vol_part`, `drift_part` — V3.6) computed by `exposure_engine.py`
  and relayed unchanged through `dashboard_engine.py`.

### When adding features

| New feature type | File to touch |
|---|---|
| New math / statistics | `var_engine.py` |
| New exposure types / bucketing logic | `exposure_engine.py` |
| New dashboard views / stat cards | `dashboard_engine.py` + `calculator.html` |
| New chart behaviour / slider logic | `dashboard.js` |
| New pages or API endpoints | `app.py` |
| New hedge strategy / ranking logic | `exposure_engine.py` (`_identify_hedge_candidates`, `recommend_hedges`) |
| New engine verification section | `engine_runner.py` (add a new `print_<feature>()` function, wire into `__main__`) |
| New automated test | `tests/` (add a test function to the relevant `test_*.py` file, or a new fixture to `conftest.py` if more than one test file will need it) |

### How the unified page works

```
User clicks Calculate
  ↓
calculator.html JS  →  POST /calculate
  ↓
app.py calls calculate_fx_var()         — raw engine result
app.py calls prepare_dashboard_data()   — chart-ready JSON attached as 'dashboard' key
  ↓
Single JSON response returned
  ↓
calculator.html JS renders sections ③–⑤ and ⑦–⑧
  ↓
fires CustomEvent('varResultReady', { detail: result.dashboard })
  ↓
dashboard.js receives event → renders chart, sliders, hedge table

── separately, on button click ──

User clicks "Get Hedge Recommendations"
  ↓
calculator.html JS reads same form inputs  →  POST /recommend_hedges
  ↓
app.py calls recommend_hedges()             — O(N) engine re-runs, one per candidate
  ↓
JSON response returned
  ↓
calculator.html JS renders section ⑥ (Hedge Recommendations)
```

### Frontend architecture note: CSS Grid vs native `<table>`

The codebase intentionally mixes two different markup patterns for tabular
content, and it's important to understand why before "cleaning this up":

- **Cash Positions and Future Exposures inputs** (`calculator.html`) are built
  with **CSS Grid** (`<div class="grid-row cash-cols">`, etc.), not `<table>`.
- **The Hedge Effectiveness table** (`calculator.html`, inside `.hedge-section`)
  and the Limitations table are still real `<table>` elements.

This is not an inconsistency to fix — it's a deliberate fix *for* an
inconsistency bug. `dashboard.css` originally had unscoped rules
(`thead th:not(:first-child) { text-align: right; }` and similar) written
for the Hedge Effectiveness table's numeric columns. Because those rules
were never scoped to `.hedge-section`, they applied to *every* `<table>` on
the page — including the Cash Positions and Future Exposures input tables,
silently right-aligning their column headers regardless of what CSS was
written locally in `calculator.html`. The unscoped rule had higher CSS
specificity than the local fix, so it won every time.

Two changes resolved this together:

1. `dashboard.css`'s table rules are now scoped to `.hedge-section table`,
   `.hedge-section thead th`, etc. — they can no longer leak onto any other
   table on the page.
2. The two input grids were rebuilt with CSS Grid instead of `<table>`, so
   even if another unscoped table rule is introduced somewhere in the future,
   these two grids are structurally immune to it (there is no `<table>`,
   `<th>`, or `<td>` for such a rule to match).

**For future developers:** if you add a new data table anywhere in this app,
either (a) scope all of its CSS under a dedicated class the way
`.hedge-section` does, or (b) follow the CSS Grid pattern used by
`.cash-cols` / `.exp-cols` if it's an input form rather than a read-only
data display. Never write bare `table`, `thead th`, `tbody td` selectors in
`dashboard.css` or `calculator.html`'s `<style>` block — they apply
page-wide and will silently affect every table that exists now or is added
later.

---

## Running Locally

**1. Create and activate a virtual environment (one-time):**
```bash
python3 -m venv .venv
source .venv/bin/activate          # macOS / Linux
# .venv\Scripts\activate           # Windows
```

**2. Install dependencies (one-time):**
```bash
pip install -r requirements.txt
```

**3. Test the engine without Flask (recommended before every push):**
```bash
python3 engine_runner.py
```
Runs all eight verification sections against a representative test scenario
and prints check marks or cross marks for every sanity check, with a final
pass or fail summary. No Flask server or browser needed, this is the first
abstraction barrier check: if a number is wrong here, it will be wrong in
the browser too.

Sections covered: [S1] Spot Book Risk, [S1b] Cash Sensitivity source data,
[S2] Bucketed Risk, [S3] Gross Attribution, [S3b] Gross Cash Attribution,
[S4] Consolidated VaR, [S5] Cumulative Period VaRs plus Component CFaR,
[S6] Hedge Recommendations.

This is a tool a developer runs by hand against real, live market data,
and is a different thing from the automated pytest suite in the tests
folder, which runs on fixed, made up data and is meant to run
automatically on every push. See the Testing and Continuous Integration
section below for the full picture of how the two fit together.

**4. Start the web server:**
```bash
python3 app.py
```

**5. Open in browser:**
```
http://127.0.0.1:8080
```

---

## Testing and Continuous Integration

This project has two separate, complementary layers of automated checking,
each answering a different question, and each deliberately kept separate
from the other.

### engine_runner.py: does today's real market data produce a sensible answer

Covered above in Running Locally. A developer runs this by hand, it fetches
real, live data from Yahoo Finance, and it prints a human readable pass or
fail summary across all eight of its verification sections. Because it
depends on live, changing market data, it is not suitable for an automated
pipeline that needs to give the exact same answer every single time it
runs.

### tests folder: does the code itself still behave correctly

A pytest based automated test suite living in the tests folder, added
specifically to give a permanent, repeatable answer to a question that came
up during development of the loss distribution chart feature: every manual
check up to that point had only ever been run at the default 95 percent
confidence level, so nothing had actually confirmed the engine behaves
correctly at 90 percent or 99 percent too.

Every test in this folder uses entirely fixed, made up market data (see
tests/conftest.py for the full explanation of why), so the whole suite runs
in a few seconds with no network access needed at all, and always produces
the exact same result no matter when or where it runs. This is what makes
it suitable for an automated pipeline, unlike engine_runner.py above.

**What is covered today:**
- var_engine.py: every core VaR formula, checked against hand worked
  expected values, including the exact mathematical identity the loss
  distribution chart depends on (the chart's cutoff line must always sit at
  precisely mean minus Z times standard deviation, which is algebraically
  identical to the VaR figure itself).
- exposure_engine.py: the full calculate_fx_var pipeline, bucket
  assignment, consolidated VaR, the covariance adjusted Cash Book Risk
  total, and hedge recommendations.
- dashboard_engine.py: the distribution output key that powers the loss
  distribution chart, including what happens when expected fields are
  missing.
- Every relevant test above is run once per confidence level this
  application offers (90, 95, and 99 percent), confirming the mean and
  standard deviation behind both loss distribution charts never change
  with confidence level while the VaR figure itself scales up correctly.
  the specific edge cases found and manually verified during the loss
  distribution chart feature's own development are now permanent,
  automated tests: a floored VaR from strong favourable drift, an empty
  portfolio, a single position portfolio, and one currency's market data
  fetch failing while others succeed.

**What is not yet covered:** the frontend JavaScript (calculator.html,
dashboard.js), app.py's Flask routes themselves, and engine_runner.py's own
correctness (which is instead verified the traditional way, by reading its
output). These are reasonable next additions but were kept out of this
first pass deliberately, to keep the initial scope focused and reviewable.

**Running the test suite locally:**
```bash
pip install -r requirements.txt -r requirements-dev.txt
python3 -m pytest tests/ -v
```

The -v flag prints one line per individual test rather than only a
summary. Running it as `python3 -m pytest` rather than the bare `pytest`
command is deliberate: a stray, separately installed `pytest` executable
elsewhere on your machine's PATH can silently run instead of your virtual
environment's own copy, even while that environment is active, which was
an actual problem encountered while first testing this suite (its symptom
was pytest reporting the wrong, much older Python version at the top of
its own output). Invoking it through `python3 -m pytest` guarantees
whichever `python3` is currently active runs it. Add `--cov=var_engine
--cov=exposure_engine --cov=dashboard_engine --cov-report=term-missing` to
also see exactly which lines in each file
were and were not exercised by any test.

### GitHub Actions: running the test suite automatically

A workflow file at .github/workflows/tests.yml tells GitHub to
automatically run the entire test suite above on its own servers, with no
setup needed beyond that file being present in the repository. It runs on
two triggers: every push to any branch, and every pull request targeting
main. The result appears directly on the relevant commit and pull request
page in GitHub as a green check or a red cross, without anyone needing to
run pytest by hand first.

This is what is generally meant by the term Continuous Integration, or CI:
an automatic check that runs the moment code changes, rather than relying
on a person remembering to test it themselves. This project's deployment
side already has a simple form of Continuous Deployment, since a push to
main triggers an automatic Render redeploy (see Deployment below). Before
this workflow file existed, that deployment had no automated test gate in
front of it at all, meaning a broken commit could have gone straight to the
live site with nothing to stop it.

### Making the check actually block a bad merge

The workflow above shows a pass or fail result on every pull request, but
by itself does not stop anyone from clicking the merge button even if the
check failed. Turning that check into an actual requirement is a separate,
one time setting inside this repository's own GitHub settings, not
something a workflow file can configure by itself:

1. On GitHub, open this repository, then Settings, then Branches.
2. Under Branch protection rules, click Add rule (or Add branch protection
   rule, depending on GitHub's current wording).
3. In Branch name pattern, type `main`.
4. Tick Require status checks to pass before merging.
5. In the search box that appears, find and select the check this
   workflow produces (it will be named after the job, `pytest`, once the
   workflow has run at least once on this repository, so this step may
   need the workflow to run once first before the check appears in this
   list).
6. Save the rule.

Once this is set up, GitHub will grey out the merge button on any pull
request into main until the automated test suite has actually passed on
that pull request's latest commit, closing the gap described above.

---

## VaR Formula

**Full parametric (delta-normal) formula:**

```
VaR = E × (Z_α × σ_T − μ_T)    [long: cash holding or receivable]
VaR = E × (Z_α × σ_T + μ_T)    [short: payable]

where:
  E     = exposure in base currency (balance × spot rate)
  Z_α   = norm.ppf(confidence)  e.g. 1.645 at 95%
  σ_T   = σ_annual × √(T/252)   volatility scaled to horizon T
  μ_T   = μ_daily × T            drift scaled linearly to horizon T
  T     = time horizon in trading days
```

**Why drift (μ) is always included:**
For stable pairs (SGD/USD), μ_daily ≈ 0 so the result is nearly identical to
the simplified μ = 0 formula. For trending currencies (TRY/USD at −0.06%/day),
the drift term compounds linearly with T and becomes material — dropping it
would understate risk for holders of depreciating currencies.

**Portfolio VaR (covariance-adjusted, exact cross-horizon):**

For the consolidated portfolio VaR, every individual position enters the
covariance matrix separately. The exact covariance matrix entry between
position i and j is:

```
Σ[i,j] = ρ[i,j] × σᵢ_daily × σⱼ_daily × min(Tᵢ, Tⱼ)

where:
  σᵢ_daily   = σᵢ_annual / √252
  min(Tᵢ,Tⱼ) = overlapping days: under the random walk assumption, only
                same-day return pairs survive when expanding Cov(rᵢ_Ti, rⱼ_Tj),
                and position i co-exists with position j for min(Ti,Tj) days

  Same-currency pairs:  ρ[i,j] = 1.0  (same exchange rate)
  Different-currency:   ρ[i,j] = historical Pearson correlation
```

Portfolio VaR:
```
Portfolio VaR = Z × √(sᵀ Σ s) − sᵀ μ_T

where:
  sᵢ      = signed exposure of position i in base currency
  μ_T[i]  = μᵢ_daily × Tᵢ   (each position's own T)
```

**Component VaR and Euler decomposition:**

Period VaR is decomposed into per-currency Component CFaRs using:

```
ComponentVaR_i = (sᵢ × (Σs)ᵢ / σ_p) × Z − sᵢ × μᵢ × Tᵢ

where:
  (Σs)ᵢ = i-th element of cov_T @ s    (full covariance matrix × signed exposures)
  σ_p   = √(sᵀ Σ s)                    (portfolio volatility)
```

(Σs)ᵢ encodes every cross-currency correlation involving currency i, weighted
by every other currency's signed exposure — so each component already contains
the full portfolio correlation structure, not just a single-currency standalone VaR.

By the Euler homogeneity theorem:
```
Σᵢ ComponentVaR_i = Portfolio VaR    (exactly)
```

This is why the Component CFaR bars sum to the Period VaR strip — not because
the components are independent, but because they are constructed as a
partition of the covariance result.

**Why Component CFaR differs from standalone VaR:**

A currency with large net notional can show low Component CFaR when its positions
partially offset others in the covariance matrix (e.g. a long USD position hedges
against short MYR because USDSGD and MYRSGD are positively correlated). This is
mathematically correct — Component CFaR measures marginal risk contribution to the
portfolio, not isolated standalone risk. For standalone risk per position, use the
Bucketed Risk Detail section.

**Zero net exposure / non-zero Component CFaR:**

A currency can have zero net notional within a period but still carry a non-zero
Component CFaR. This happens when positions in the same currency settle at
different dates — the min(Tᵢ,Tⱼ) formula does not fully cancel them because
one position outlives the other. As of V3.2 this shows naturally and clearly:
the currency's bar in the notional chart correctly shows zero (nothing to
report there), while its bar in the separate Component CFaR section below
shows the real, non-zero risk — no special-casing or floating labels needed,
since the two bar systems are on independent scales by design.

As of V3.4, the full walkthrough explanation of WHY this happens (the
T=43-vs-T=100 receivable/payable example) lives in exactly one place: a
hover tooltip on the note shown inside the Chart Detail Panel, attached
contextually to whichever specific currency is actually exhibiting the case
(`renderChartDetailPanel()` in `dashboard.js`). The Component CFaR section's
own header tooltip keeps only a short, general explanation of what Component
CFaR means and points to the chart for this specific case, rather than
repeating the full walkthrough as a generic disclaimer shown regardless of
whether anything in the current view needs it.

**Time bucketing for future exposures:**

| Bucket | Window       | Midpoint T |
|--------|--------------|------------|
| 1      | 0–1 month    | 10 days    |
| 2      | 1–3 months   | 42 days    |
| 3      | 3–6 months   | 95 days    |
| 4      | 6–12 months  | 189 days   |
| 5      | >12 months   | 315 days   |

Cash holdings are routed into Bucket 1 as synthetic receivables (settlement =
1 trading day). Positions are netted within each bucket/currency before VaR
is computed. Covariance is applied across currencies within each bucket.

**Cumulative period filter (V3):**

| Period key | Label          | Settlement cutoff |
|------------|----------------|-------------------|
| 1m         | Next 1 month   | T ≤ 21 days       |
| 3m         | Next 3 months  | T ≤ 63 days       |
| 6m         | Next 6 months  | T ≤ 126 days      |
| 12m        | Next 12 months | T ≤ 252 days      |
| all        | All            | No cutoff         |

Each period runs the full covariance VaR calculation (same min(Tᵢ,Tⱼ) formula)
on only the positions whose actual settlement T falls within that window. The
'all' period is identical to the consolidated portfolio VaR. The Settlement Cutoff
shown in the info strip is a position filter — it is NOT a horizon used in any
VaR calculation.

---

## Cash Book Risk — Diversification Benefit Display

The Cash Book Risk card surfaces two pieces of information that previously
lived only in a single quiet sentence, both purely in `calculator.html` —
no engine, math, or API changes were needed for either, since `total_var`,
`total_var_cov`, and `diversification_benefit` were already computed and
returned by `var_engine.py` / `exposure_engine.py`.

**Plain-language explainer.** A second sentence beneath the existing bold
one-liner restates the VaR figure using the complement-probability framing —
e.g. at 95% confidence: "there is a 5% chance that your actual loss... could
exceed [VaR]" — rather than "95% chance of NOT losing more than [VaR]".
This was a deliberate choice over the equally-valid 95%-framing, for two
reasons: it is closer to how VaR is formally defined (the threshold such
that the probability of exceeding it is at most the complement), and it
avoids a known communication problem where a large confident-sounding
percentage reads as reassurance and says nothing about how bad the
remaining tail could be. The explainer always reads the actual `confidence`
value from the result (`compPct = Math.round((1 - confidence) * 100)`), so
it is correct at any Confidence dropdown setting (90/95/99%) and is never
hardcoded to one level. An earlier draft of this sentence also referenced
"1 trading day in 20" as an intuition aid for the 5% case — this was
deliberately dropped, not just for clarity but for correctness: VaR makes a
single one-shot probability statement about the cumulative loss over the
whole horizon, and a day-counting frequency analogy nudges the reader
toward a different (and wrong) per-day repeated-trial mental model.

**Diversification benefit strip + comparison bars.** When 2+ cash currencies
are held and the covariance-adjusted total differs meaningfully from the
simple sum (same condition the old single-sentence note used:
`diversification_benefit > 0.01` and more than one position), a teal strip
states the benefit and percentage saved up front, followed by two stacked
bars on a shared scale: "Gross Standalone Sum" (always the full-width
reference bar, since it is the larger of the two by construction) and
"Portfolio VaR (diversified)" (drawn at `headlineVar / simpleSum × 100`
percent of that width). The bar-width comparison makes the size of the
benefit visually obvious without requiring the reader to parse any numbers.
Colour choice is deliberate: teal (`--teal`) is the same token already used
for "diversification" / "risk reduction" everywhere else in the app (the
Risk Dashboard's Risk Reduction stat card, per-bucket
`diversification_benefit` fields) — kept distinct from the purple
(`--hedge`) used by `.hedge-strip` elsewhere, since that colour is reserved
for *natural* hedging (within-currency netting), a related but different
effect from cross-currency diversification. With a single currency held,
there is nothing to diversify against, so the whole block stays hidden,
consistent with the old note's behaviour.

---

## Dashboard — Design Decisions

### CFaR vs VaR labelling

| Term | What E represents | Where shown |
|---|---|---|
| VaR | Market value of cash holding | Cash Book Risk section |
| CFaR | Notional of future cash flow | Bucketed Risk Detail |
| Component CFaR | Marginal covariance contribution per currency | Dashboard Component CFaR bars |
| Portfolio VaR | All positions combined | Consolidated + period strip |
| *(none — not a VaR/CFaR figure)* | Raw spot-rate scenario arithmetic, no probability or confidence level | Cash Spot Rate Sensitivity table |

### Gross Standalone Risk — Scope

Gross Standalone Risk includes both:
- **Forward standalone VaRs** (Section 3 internal, no netting, bucket-midpoint T)
- **Cash standalone VaRs** (simple sum at a fixed 10-trading-day horizon —
  CASH_CONSOLIDATED_T_DAYS, independent of the Cash VaR Horizon dropdown —
  no diversification)

This makes the scope of the gross baseline consistent with the Consolidated
Portfolio VaR (which includes cash + forwards), so the Risk Reduction percentage
is a clean comparison. Both use the "no diversification" methodology (positions
summed assuming perfect correlation) for the gross side.

Known approximation: forwards use bucket-midpoint T (which can overstate for
positions early in a bucket), while the consolidated VaR uses actual T per
position. This makes the gross baseline very slightly overstated, disclosed in
the UI tooltip.

### Simulation slider mathematics and accuracy

**Currency spot shift (Δ_spot), applied to selected currency only:**
```
new_CFaR         = CFaR × (1 + Δ_spot)
new_net_notional = net_notional_base × (1 + Δ_spot)      ← exact (notional conversion is genuinely linear in spot rate)
```
`new_net_notional` is exact. `new_CFaR` is only exact if the shifted
currency has zero correlation with the rest of the portfolio — in a
realistic portfolio it's a first-order approximation, confirmed
empirically: a +5% spot shift on a correlated currency showed roughly a
0.8% gap between this formula's prediction and a real engine re-run for
that currency's own component, and other currencies (left frozen by this
formula) moved by a few percent in the real re-run when the formula shows
0% movement for them. This is a disclosed, by-design PoC tradeoff (see
Known Limitations) — **not** the same kind of issue the vol slider had
before V3.6. Tested with shifts as small as ±0.01% around zero: both the
true values and this formula's predictions move smoothly, with no jump at
Δ_spot = 0 or anywhere else — the inaccuracy grows gradually with shift
size rather than appearing suddenly. Re-run Calculate for the exact figure
at a genuinely different spot-rate assumption.

**Volatility regime shift (Δ_vol), applied to all currencies — V3.6, exact:**
```
new_CFaR = (1 + Δ_vol) × vol_part − drift_part
```
ONE formula for every currency — long, short, or flat alike. `vol_part` and
`drift_part` are computed in `exposure_engine.py`'s
`_compute_component_vars_by_currency()` from the same per-position arrays
that produce the exact static CFaR itself (not from `net_notional_base`,
and not from any single-T approximation).

This replaced a prior approach (`vol_term`/`mu_term`, derived from
`net_notional_base` and an exposure-weighted `effective_T`) that could
diverge sharply from the exact CFaR it was meant to approximate — testing
against a real portfolio found jumps of several hundred percent, and even
sign flips, from a vol delta of a few thousandths of a percent. The deeper
flaw: `vol_term`/`mu_term` were a standalone, single-position-style
estimate that ignored cross-currency covariance entirely, while Component
CFaR is fundamentally a *marginal* quantity that only means what it means
because of the full covariance matrix — there's no reason these two
calculations should agree, and empirically they often didn't.

**Why this is now exact, not just continuous:** under a *uniform* vol-regime
shift (every currency's σ scaled by the same factor k = 1+Δ_vol — exactly
what this slider does), the volatility-driven part of Component VaR scales
EXACTLY linearly by k. This is a provable identity:
```
Σ[i,j](k) = ρ[i,j] × (kσᵢ)(kσⱼ) × min(Tᵢ,Tⱼ) = k² × Σ[i,j](1)
⟹ σ_p(k) = k × σ_p(1)   and   (Σ(k)s)ᵢ = k² × (Σ(1)s)ᵢ
⟹ vol_componentᵢ(k) = sᵢ(Σ(k)s)ᵢ/σ_p(k) × Z = k × vol_componentᵢ(1)
```
It holds regardless of net notional — including the cross-horizon residual
case (a currency with zero net notional but real Component CFaR, from
same-currency positions settling at different dates), which previously
forced `vol_term = mu_term = 0` and made that currency's simulated CFaR
snap straight to zero on any vol move (patched as an interim measure in
V3.5, fully superseded by this exact fix).

Verified empirically, not just symbolically: a full engine re-run at a
+25% vol level matched this formula's prediction for every currency, and
for the portfolio-level sum, to within floating-point rounding.

**At Δ = 0:** Component CFaRs equal their exact server-side covariance values.
Their sum equals Period VaR exactly (Euler decomposition theorem).

**At Δ_vol ≠ 0, Δ_spot = 0:** exact — the Period VaR strip (sum of components)
equals what a full server-side re-run at that vol level would produce.

**At Δ_spot ≠ 0 (with or without a simultaneous vol shift):** still an
approximation, for the reason given above — re-run Calculate for the exact
figure at a genuinely different spot-rate assumption.

**No floor at zero:** neither formula clamps its result to ≥ 0. The static
CFaR itself is never floored server-side (a currency that hedges the rest
of the portfolio can have a genuinely negative component VaR — see
`exposure_engine.py`'s docstring, "Negative component VaR"), so flooring
only the simulated path would create a mismatch right at the Δ=0 boundary.

**Two independent slider pairs (V3.2):** The Risk Dashboard's stat cards
(including its own "Portfolio VaR (exact)" card) are never updated by either
slider pair — those stay fixed at the exact server-computed values for the
original inputs, full stop. The ONE deliberate exception is the Consolidated
Portfolio VaR card's own "Stressed Portfolio VaR" figure, which has its own
independent Portfolio Scenario slider pair (separate JS state, separate DOM
elements, fully decoupled from the Risk Dashboard's sliders below) and
recomputes live using the identical method described above — summing
simulated Component CFaRs from the `'all'` cumulative period, which
`exposure_engine.py` guarantees equals `consolidated_var` exactly at Δ=0.
Re-run Calculate to get an exact server-computed figure at a genuinely new
spot assumption, for either slider pair.

### Hedge effectiveness

```
hedge_effectiveness = (1 − net_var / gross_var) × 100%
```
Clean ratio because both net_var and gross_var use the same bucket-midpoint T,
same σ, same μ for the same currency. Invariant to both slider types.

Limitation: cross-bucket same-currency netting is not captured here — it only
appears in the consolidated portfolio VaR via ρ=1 and opposite-signed exposures.

---

## Known Limitations (PoC)

This table is for things that are still actually true about the current
build — open gaps, deliberate PoC tradeoffs, and known approximations.
Once something here gets fixed, the row moves out of this table and into
Changes Made below, rather than being marked "✅ Fixed" in place — that
keeps this table a reliable list of what to still watch out for, instead
of a mix of "still a problem" and "no longer a problem" rows that a future
developer has to read carefully to tell apart.

| Limitation | Status | Planned fix |
|---|---|---|
| yfinance is an unofficial scrape — can break without notice | ⚠️ Open | Replace with FRED + CurrencyLayer or Bloomberg API |
| Normal distribution understates fat tails for crashing currencies (TRY, ARS) | ⚠️ Open | Monte Carlo with Student's t distribution |
| Bucket midpoint T approximates each exposure's actual settlement T | ⚠️ Open | Exposure-weighted average T per bucket |
| No public holiday calendar — counts Mon–Fri only | ⚠️ Open | Market-specific calendar (SGX, NYSE, MAS) |
| Spot slider is a smooth but imprecise approximation when the shifted currency correlates with others — even its own component is only first-order correct (~0.8% gap measured at a 5% shift), and other currencies are left frozen instead of reflecting the real cross-covariance effect | ⚠️ By design (PoC) | Add /simulate endpoint or pass correlation matrix to frontend |
| Gross standalone uses bucket-midpoint T for forwards (slight overstatement) | ⚠️ Known, disclosed | Recompute at actual T for clean apples-to-apples |
| Cash Book Risk's Low/Medium/Risk badge thresholds are fixed against VaR-as-%-of-exposure and don't account for which confidence level produced that VaR — the same portfolio can show "Medium Risk" at 90% confidence and "High Risk" at 99%, purely from the Confidence dropdown choice rather than a real change in underlying exposure | ⚠️ Open, noted during V3.9 confidence-level testing | Scale the badge thresholds by the same Z-score (`norm.ppf(confidence)`) the VaR formula itself uses, so the badge reflects genuine risk rather than the confidence level chosen |
| The automated test suite under `tests/` covers `var_engine.py`, `exposure_engine.py`, and `dashboard_engine.py` only. The frontend (`calculator.html`, `dashboard.js`), `app.py`'s own Flask routes, and `engine_runner.py` itself are not yet covered by any automated check | ⚠️ Open, scoped deliberately for the first pass | Add frontend tests (for example using Playwright, already used for manual mobile responsiveness checks) and route level tests for `app.py` using Flask's own test client |

---

## Changes Made

A running log of everything that's been fixed, in roughly the order it
happened. New entries get **appended to the bottom** of this table — that
way the file's own edit history (oldest change at the top, newest at the
bottom) matches how you'd read a normal changelog, and there's never a
question of where a new row goes.

| Change | Detail |
|---|---|
| Covariance matrix applied within each bucket (V2.2) | Replaced the simple sum across currencies within a bucket, which had assumed perfect correlation |
| Cash routed into Bucket 1 as synthetic receivables (V2.3) | Implemented cash vs. forward netting, which wasn't previously possible |
| Exact individual-position covariance with min(Tᵢ,Tⱼ) cross-terms (V2.4) | Replaced naively summing bucket VaRs across different time horizons, which can't be meaningfully aggregated that way |
| Cumulative period filter with period-level Component CFaR decomposition (V3) | Replaced the old per-bucket dropdown, which only showed one bucket at a time |
| Component CFaR printed as a text label inside each bar (V3) | Replaced the separate blue CFaR bar, which distorted the chart whenever notional and CFaR sat on very different scales |
| Cash standalone VaRs included in the Gross Standalone Risk baseline (Option A) | Previously excluded, creating a scope mismatch against the Consolidated Portfolio VaR baseline it's compared to |
| Component CFaR labels inside bars now render immediately on chart load | Previously only appeared on hover; fixed via `chart.update('none')` after `_cfarValues` is set |
| "SGD -0" display bug fixed at the root | Originally point-fixed only in `dashboard_engine.py`'s `hedge_benefit` field via `max(benefit, 0.0)`; recurred in a different field, since JS's `(-0).toLocaleString()` renders the literal string "-0" for any tiny negative float that survives rounding. Fixed properly at the shared formatting chokepoint instead: `fmtNum()`/`fmtShort()` in dashboard.js and `fmt()`/`fmtC()` in calculator.html all now normalise values within half a cent/unit of zero to a real `0` before formatting |
| Horizontal scroll added to input grids and the Hedge Effectiveness table | Previously clipped or crushed their own content on phone-width screens; `overflow-x:auto` (`.table-wrapper` in calculator.html, `.hedge-table-wrapper` in dashboard.css) with a `minmax` floor on the flexible column lets fields scroll into view instead of collapsing to nothing |
| Vertical stack reflow for result cards and the Known Limitations table on phone-width screens | CSS-only, below 640px (`.breakdown-row`, `.ccy-row-top`, `.limitations-table`) — labels injected via `::before`/`nth-child`, no HTML duplication; the JS render functions are unchanged |
| Duplicate Component CFaR tooltip merged into one; tooltip positioning bug fixed | A tooltip icon was rendering pinned to the page's corner instead of next to the chart legend it explains, because it inherited `position:absolute` with no positioned ancestor to anchor to |
| Component CFaR bar labels abbreviated on narrow charts | `isNarrowChart()` switches to a compact K/M format and smaller font below a 500px chart-width threshold, preventing the label from overflowing past its own bar |
| Dead/duplicate CSS removed (`.dir-badge`, `.eff-bar-wrap/bg/fill`); `.direction-recv` renamed to `.direction-receivable` | Leftovers from an earlier `.dash-`-prefix rename; the renamed selector had never matched its actual generated class name (no visible change, since the fallback colour happened to already match) |
| Design tokens (`:root`) consolidated into dashboard.css only | Was duplicated in both dashboard.css and calculator.html with identical values; dashboard.css's own comment claimed "change the `:root` block only," which wasn't true while a second copy existed and would have silently won the cascade |
| Amount/Balance input columns widened on mobile | The flexible column's floor (`minmax(110px, 1fr)`) only left ~62px for digits after padding, clipping 9-figure amounts (e.g. "2,000,000" displayed as "2,000,0…"); widened to `minmax(160px, 1fr)` |
| Future Exposures table header background fixed to span its full scrollable width | `.grid-header`/`.grid-row` had no explicit width, so their box stretched to the viewport instead of their actual (wider) grid content — backgrounds only paint within an element's own box, not its children's overflow, which created a visible seam partway across the row; fixed with `width: max-content` |
| Cash Positions / Future Exposures table headers rebuilt as CSS Grid | Native `<table>` column widths could drift from body row widths depending on browser/zoom; unscoped table CSS in dashboard.css is now scoped to `.hedge-section` so it can't leak onto these grids either |
| Risk Reduction info tooltip popup fixed | Was clipped/cut off by `overflow:hidden` on `.stat-card`; the accent strip was given its own border-radius instead so the card no longer needs to clip overflow |
| Cash VaR Horizon dropdown decoupled from Consolidated VaR / Risk Dashboard / Component CFaR bars | Previously silently affected all of these, not just the Cash Book Risk card it's documented to affect; cash now uses a fixed `CASH_CONSOLIDATED_T_DAYS = 10` everywhere except Section 1, with a new `calculate_gross_cash_var()` decoupling Gross Standalone Risk's cash component too |
| Results sections reordered: Cash Book Risk → Consolidated Portfolio VaR → Bucketed Risk Detail → Risk Dashboard | Previously Risk Dashboard rendered first, ahead of the three detailed sections it summarises; reordered so the primary/granular figures come first and the summary view comes last, and so Cash Book Risk now sits directly below the Cash VaR Horizon dropdown that's the only input affecting it. Pure DOM reorder in `calculator.html` — no JS, CSS, or Python logic changed, since each section is shown/hidden independently via `getElementById` rather than by position |
| Cash Book Risk: diversification benefit raised from a quiet footnote to a teal strip + gross-vs-net comparison bars; VaR explainer expanded with a complement-probability plain-language sentence | Previously the only mention of the diversification saving was a single muted sentence (`#rPortfolioNote`), and the only explanation of the VaR figure was one short bold line; mentor feedback during a demo prompted both additions. Frontend-only — `total_var`, `total_var_cov`, and `diversification_benefit` were already computed by the engine, no Python changes |
| Risk Dashboard chart redesigned into two separate bar systems (V3.2) — net notional bars (unchanged position, now labelled with their own value) above a new horizontal Component CFaR bar section (`renderCfarBarsForPeriod`, sorted by risk magnitude, on its own scale) | User testing found the previous design unintuitive: bar height encoded net notional while the printed label encoded Component CFaR — two different quantities sharing one visual, so a currency with near-zero notional could carry the single largest CFaR label on the chart. Splitting "where is my money" (notional bars) from "what can I lose" (CFaR bars) resolves this without losing any data — Component CFaR is still shown alongside the notional chart's per-currency details (originally a floating tooltip, later replaced — see the V3.3 row below). Frontend-only (`dashboard.js`, `calculator.html`, `dashboard.css`) — no Python changes, since `dashboard_engine.py`'s existing per-currency `cfar`/`vol_term`/`mu_term`/`net_notional_base` fields already covered both bar systems |
| Independent "Portfolio Scenario" spot/vol sliders added to the Consolidated Portfolio VaR card, driving a new "Stressed Portfolio VaR" figure | Previously the only simulation sliders lived in the Risk Dashboard, far down the page from the Consolidated VaR card they'd need to scroll up to see reflected in. This second slider pair is fully independent (separate JS state, separate DOM elements) and stresses the Consolidated VaR card's own figure in place. Required no new backend computation: `exposure_engine.py` already guarantees `cumulative_vars['all']['period_var']` equals `consolidated_var['total_var']` exactly, so the existing `'all'` period's per-currency `vol_term`/`mu_term`/`cfar` values (already sent to the frontend) are reused as-is via the same `applySimulation()` function the Risk Dashboard sliders use — pure frontend wiring, no Python changes |
| Notional chart's floating Chart.js tooltip replaced with a fixed-position DOM panel (V3.3) — `#dashChartDetail`, rendered by the new `renderChartDetailPanel()`, driven by the chart's `onHover` callback instead of `plugins.tooltip` | Real, reproducible bug, caught by screenshot: for the LAST bar on the x-axis, Chart.js flips its floating tooltip box leftward to keep it on-canvas, landing the box's pixels on top of the PREVIOUS bar's hover-detection column (chart uses `interaction: {mode:'index', intersect:false}`, so hover is driven purely by x-proximity). Moving the mouse left to read the box re-triggered hover on that previous bar, collapsing the very box being read — made the last bar's details unreadable, no matter how the mouse moved. A fixed DOM element has no such failure mode for any bar, at any width, since its screen position never overlaps a bar's hover-detection zone. Defaults to showing the largest-exposure currency so it's never empty. Frontend-only (`dashboard.js`, `calculator.html`, `dashboard.css`) — no Python changes |
| Zero-notional/non-zero-CFaR explanation split into two tooltips (V3.4) — the full T=43-vs-T=100 walkthrough moved from the Component CFaR section's header tooltip into a hoverable "ⓘ" on the Chart Detail Panel's own note, attached contextually to whichever currency actually exhibits the case | The header tooltip previously carried the full walkthrough as a generic disclaimer, shown identically regardless of whether anything in the current view needed it, making it long. The Chart Detail Panel's note (added in V3.3) initially showed this as plain, non-interactive text with no further detail. Moving the full explanation there instead — using the same `.dash-tooltip-icon`/`.tip-inline` CSS-only hover mechanism already used elsewhere (a plain `:hover::after` popup reading `data-tip`, NOT the buggy Chart.js canvas tooltip fixed in V3.3 — no shared mechanism, no risk of reintroducing that bug) — makes the explanation appear exactly when and where it's relevant, and lets the header tooltip stay short and general. Frontend-only (`dashboard.js`, `calculator.html`) — no Python changes |
| Vol slider no longer snaps a flat currency's Component CFaR to exactly 0 on any non-zero move (V3.5 interim fix) — `applySimulation()`'s flat-direction branch now scales the static exact `cfar` by `(1+Δvol)` instead of hardcoding `cfar = 0` | Caught via screenshot: a −0.1% vol nudge sent MYR's Component CFaR from SGD 55,406 straight to SGD 0. Root cause was two-layered — an explicit `else { cfar = 0 }` branch for flat currencies, AND the deeper fact that `vol_term`/`mu_term` are both precomputed server-side as `net_notional_base × (something)`, which is always 0 for a flat (net-zero-notional) currency regardless of how large its real cross-horizon-residual Component CFaR is. This interim patch is frontend-only (`dashboard.js`, `calculator.html` sim-note copy) and is an approximation, not an exact fix — it's tracked as a remaining item in Known Limitations, with the exact fix (a provable linear-scaling identity under uniform vol shifts) requiring a backend change to expose a proper vol-part/drift-part decomposition per currency, deliberately deferred per the user's request to scope it as a separate, future, branch-worthy change |
| Vol slider made fully EXACT, not just continuous (V3.6) — superseded the V3.5 interim patch entirely. `net_notional_base`-derived `vol_term`/`mu_term` removed completely; replaced with `vol_part`/`drift_part`, computed in `exposure_engine.py`'s `_compute_component_vars_by_currency()` from the same per-position arrays that produce the exact static Component CFaR. `applySimulation()` is now ONE formula for every currency (long, short, or flat) — `new_cfar = (1+Δvol)×vol_part − drift_part` — with no direction branching and no zero-floor (negative components are meaningful, not errors) | User pushed back on whether a 0.1% vol move should really change numbers as much as it did, even after the V3.5 patch — testing confirmed it was much worse than the flat-currency case alone: real currencies in a real portfolio showed jumps of several hundred percent (one case 4,070%) and even sign flips from a vol delta of a few thousandths of a percent, because the old `vol_term`/`mu_term` was a standalone single-position-style estimate that completely ignored cross-currency covariance — fundamentally a different quantity from the exact, marginal Component CFaR it was meant to approximate. The fix isn't a better approximation; it's mathematically exact, provable from the covariance matrix being homogeneous of degree 2 in σ under a uniform vol-regime shift (see `_compute_component_vars_by_currency`'s docstring for the full derivation). Verified empirically, not just symbolically: every currency's simulated value at +25% vol matched a full engine re-run to within floating-point rounding, including MYR's cross-horizon residual case, with zero special-casing required in the new code. Branch-worthy (`exposure_engine.py`, `dashboard_engine.py` both touched) — `dashboard.js` and `calculator.html` updated to match; `effective_T` retained as a display-only field (Chart Detail Panel), no longer feeding any simulation math. The spot slider's approximation (shifting one currency's exposure doesn't have the same exact-scaling identity) is unchanged and remains disclosed in Known Limitations |
| Component CFaR bars no longer re-sort or rebuild on every slider tick (V3.7) — `renderCfarBarsForPeriod()` now locks display order and the scaling denominator ONCE per period render (a fresh Calculate or a period-dropdown change, both of which reset sliders to 0 first), and a new `updateCfarBarsInPlace()` handles every subsequent slider tick by mutating each row's existing width/value directly instead of rebuilding the section | Even after V3.6 made the underlying numbers exact, the bars still visually behaved badly: `renderCfarBarsForPeriod()` was being called again on every tick, re-sorting by current `\|CFaR\|` (letting two close-magnitude currencies visually swap rank from a small real change) and rebuilding the section's entire `innerHTML` every time (which silently defeated the `.cfar-bar-fill` CSS width transition — a transition only animates an EXISTING element's property change, and destroying/recreating every element every tick gave the browser nothing to animate from, so bars snapped instead of sliding). Verified empirically with a deliberately-engineered two-currency scenario where one genuinely overtakes the other in magnitude under a vol shift: order stayed locked at its Δ=0 baseline throughout the full slider range, and the same DOM nodes persisted across every tick (confirmed via object identity), proving the CSS transition can now actually animate. Frontend-only (`dashboard.js`, plus a `dashboard.css` comment update) — no Python changes. Also removed an unnecessary `CSS.escape()` call added during this work (currency codes are always simple 3-letter uppercase ISO codes from the backend, never arbitrary/user-controlled strings, so escaping added a Web API dependency for no real benefit) |
| New Cash Spot Rate Sensitivity card added above Cash Book Risk (V3.8) — `renderSensitivity()` and `fmtSensChange()` in `calculator.html` render a simple ±20/±10/±5/No-Change scenario table per cash currency | Mentor feedback: stakeholders wanted an immediate, intuitive "what if the rate moves X%" answer ahead of the more technical parametric VaR figure, without needing to understand confidence levels or covariance first. Implemented as pure spot-rate arithmetic (`change_base = exposure_base × (scenario_pct / 100)`) reusing `exposure_base` already present in `spot_risk.positions` — no backend, engine, or `dashboard_engine.py` changes required. Scoped to cash positions only; forward exposures are excluded since their payable/receivable sign logic is already handled by the parametric VaR in Bucketed Risk Detail. Frontend-only — same negative-zero formatting guard as `fmt()`/`fmtC()` reused via the new `fmtSensChange()` |
| Hedge Recommendation Engine added (V3.8) — new `POST /recommend_hedges` endpoint (`app.py`), `_identify_hedge_candidates()` + `recommend_hedges()` in `exposure_engine.py`, ranked table UI with "Get Hedge Recommendations" button in `calculator.html` | Adds a sixth output section proposing ranked FX forward contracts to reduce Consolidated Portfolio VaR. Algorithm: (1) identify one hedge candidate per (currency, bucket) from forward exposures only — cash excluded; (2) rank by baseline Component CFaR magnitude (same ranking as Risk Dashboard Component CFaR bars, so the two sections are visually consistent); (3) apply cumulatively, re-running `calculate_consolidated_portfolio_var()` after each hedge for an exact marginal reduction figure. Treating hedging forwards as opposing exposures in the signed exposure vector is mathematically exact — F (the locked forward rate) is a constant that drops out of the variance calculation. Intentionally separate from `/calculate` because it is O(N) engine re-runs vs a fixed computation set. `dashboard_engine.py` untouched — hedge recommendation data is already clean for the frontend. Section hidden at page load and reset on every new Calculate click so stale results never persist. |
| Counterproductive hedge visual warning added — rows where `marginal_reduction_abs < 0` (hedge increases portfolio VaR due to changed covariance structure after prior hedges) are flagged in amber: row tint, ⚠ rank badge, amber "adds risk" label in the marginal column | After verifying hedge recommendation output on a real portfolio, rank 7 (AUD) produced a marginal reduction of −SGD 379 — the hedge increased VaR by 0.4%. This is a known property of the greedy sequential algorithm: the ranking uses baseline Component CFaR, which becomes stale as hedges are applied and the portfolio covariance structure changes. The summary strip now distinguishes "Optimal Hedged VaR (stop at rank N)" from "Fully Hedged VaR" when counterproductive rows exist, directing the treasurer to the actual minimum-risk stopping point. Frontend-only (`calculator.html`) — no engine changes. |
| `getHedgeRecommendations()` DOM selector bug fixed — wrong class names (`.cash-row`, `.cash-ccy` etc.), wrong `toRawNumber()` usage (passed `.value` string instead of DOM element), wrong element IDs (`baseCurrency` → `baseCcy`, `period` → `lookback`) | Button was silently collecting zero positions due to non-existent class selectors, causing an early return before any network call fired. Root cause: function was written without reading the actual DOM structure — input rows are `<div class="grid-row">` inside `#cashBody`/`#expBody`, with inputs accessed via element ID (`cashCcy-N`, `cashBal-N` etc.), not via class selectors. Fixed to mirror `calculate()` exactly, with a detailed comment explaining the DOM pattern for future developers. |
| `engine_runner.py` expanded from 3 sections to 8 — now covers every engine output at the terminal level | New sections: [S1b] Cash Sensitivity source data verification (applies the same scenario arithmetic in Python to confirm what the browser will show), [S3b] Gross Cash Attribution (confirms fixed T=10 independent of `cash_horizon`), [S4] Consolidated VaR (full position breakdown), [S5] Cumulative Period VaRs + Component CFaR (verifies Euler identity Σ component_var = period_var for every period, vol_part/drift_part decomposition, and the critical cross-check that 'all' period = consolidated_var), [S6] Hedge Recommendations (all mathematical invariants A–G including cross-check of baseline_var against consolidated_var). Each section returns a boolean; a final pass/fail summary table prints at the bottom. S1 sanity check A updated from absolute threshold (< 1 SGD) to 0.01% relative tolerance to handle cross-rate rounding (MYR/SGD via USD cross-multiplication leaves a ~2 SGD difference on 5mn MYR balance — not an engine error, just stored spot_rate precision). |
| Iterative filtered hedge pass added — Option 2 (V3.8) — two new private helpers `_run_cumulative_hedge_sequence()` and `_run_filtered_hedge_pass()` in `exposure_engine.py`; `recommend_hedges()` now returns both greedy and filtered sequences plus a `comparison` block; UI updated to a three-panel layout (comparison panel + greedy table + filtered table) | After verifying the greedy sequence on a real portfolio, the AUD candidate was counterproductive (+SGD 379 marginal VaR increase) because the baseline Component CFaR ranking became stale after prior hedges restructured the covariance matrix. The filtered pass iteratively removes counterproductive candidates and re-runs the cumulative sequence until clean — terminating in at most N iterations (provably, since each iteration removes at least one candidate from an N-candidate list). The filtered sequence is NOT guaranteed to be globally optimal: removing a counterproductive candidate can make subsequent hedges more or less effective depending on covariance interactions. Both sequences are shown side by side with a methodology note explaining this caveat. True global optimisation (all 2^N subsets, at most 256 calls for N ≤ 8) is planned as a future upgrade. All existing response keys (`recommendations`, `fully_hedged_var`, `baseline_var`, `errors`) unchanged — backward-compatible. New keys: `filtered_recommendations`, `comparison`. 11 new pytest tests added (85 total, up from 74), all passing. `engine_runner.py` [S6] updated with sanity checks A–K covering both sequences. |
| Loss Distribution Chart added to Cash Book Risk and Consolidated Portfolio VaR (V3.9) — normal-distribution bell curve with a shaded loss tail beyond the VaR cutoff and a dashed cutoff line, rendered by a new shared `renderVarDistributionChart()` in `calculator.html` | Mentor feedback: a raw VaR number doesn't convey what "95% confidence" actually means to a reader unfamiliar with the methodology — a visual showing the shaded "5% chance of a worse loss" region makes the concept immediately intuitive. Backend change: `var_engine.py`'s `calculate_portfolio_var_cov()` and `calculate_portfolio_var_cov_mixed_t()` now return a 4-tuple `(var_floored, var_raw, portfolio_vol_T, portfolio_drift_T)` instead of 2 — the two new values were always computed internally on the way to the VaR figure and are now exposed instead of discarded, so no covariance math is duplicated anywhere else in the stack. Every existing call site in `exposure_engine.py` was updated to match the new signature (two call sites needed the new values — `_add_covariance_to_spot_risk()` and `calculate_consolidated_portfolio_var()` — and two didn't, discarding them with `_`). `dashboard_engine.py` adds a new `distribution` output key packaging `{available, mean, std_dev, var, confidence, horizon_days}` per card — pure transformation, no new math, consistent with that module's existing charter. Scoped to these two cards only in this pass; Bucketed Risk Detail (per-bucket/currency) and an overlaid before/after hedge comparison were both considered and deliberately deferred as natural follow-ons once this pattern was proven. Verified with real functional tests at every layer (not just read-through): the covariance functions' mean/std exactly reproduce the VaR cutoff to floating-point precision; `_add_covariance_to_spot_risk`'s three branches (single position, missing-returns-data fallback, real covariance) are internally consistent; a full `calculate_fx_var` → `prepare_dashboard_data` run with a synthetic mixed cash+forward portfolio populates both distribution blocks correctly; and the extracted JS rendering function was run under Node with lightweight Chart.js/DOM stubs across 7 scenarios. Branch-worthy (`var_engine.py`, `exposure_engine.py`, `dashboard_engine.py`, `calculator.html` all touched) — `dashboard.js` untouched, since both cards' STATIC content (which now includes their loss-distribution chart) is owned by `calculator.html`, not the Risk Dashboard module. |
| "Expected: {value}" label added to both Loss Distribution charts, centred under the curve's own peak; chart caption updated to restate the same figure in words | During review, the curve's peak not sitting under the P&L = 0 breakeven line was flagged as looking like a possible bug. Investigation (pixel-measuring two screenshots against the actual mean/std values behind them) confirmed the peak was rendering exactly at the mathematically correct position in both cases — dead centre of the `mean ± 4σ` plotted range — and the apparent "off-centre" look was simply the 0 gridline sitting away from centre, which is the expected result whenever a portfolio's historical currency drift isn't exactly zero (the normal case for real market data). Rather than leave this as something a reader has to ask about, the peak's value is now stated directly in-chart via a small "Expected: {value}" label positioned at a fixed 35%-of-height row (so it clears both the top VaR-cutoff label and the bottom axis ticks regardless of curve width/height), and restated in words in the caption sentence below the chart. Frontend-only (`calculator.html`) — no engine or Python changes, since `mean` was already being sent to the frontend as part of V3.9 above. Re-verified across the same 7 Node-runtime scenarios used for the base chart, confirming the label text and position are correct at every mean/std/confidence combination tested, including a `mean = 0` exact case and a floored-VaR edge case. |
| Automated pytest test suite added under `tests/`, plus a GitHub Actions workflow at `.github/workflows/tests.yml` that runs it on every push and pull request | Prompted directly by a gap found during the loss distribution chart's own development: every manual check up to that point had only ever used the default 95 percent confidence level, so nothing had actually confirmed the engine behaves correctly at 90 percent or 99 percent too. New `tests/conftest.py` provides fixed, made up market data and a frozen calendar date, so the whole suite runs in a few seconds with no network access needed and always produces the same result. Covers `var_engine.py`'s core formulas including the exact cutoff identity the loss distribution chart depends on, `exposure_engine.py`'s full pipeline parametrized across all three confidence levels plus the specific edge cases found earlier in development (floored VaR, an empty portfolio, a single position portfolio, one currency's fetch failing), and `dashboard_engine.py`'s distribution output key. Writing this test suite directly caught and fixed one real production bug in `calculate_consolidated_portfolio_var`, where the empty portfolio early return branch had been left without the `portfolio_vol_T`/`portfolio_drift_T` keys the non empty branch always includes, an inconsistency introduced during the original V3.9 change and never previously noticed since it only manifests for a portfolio with zero positions. `requirements-dev.txt` added to list test only dependencies separately from `requirements.txt`, which Render still only installs the latter of. `engine_runner.py` deliberately left out of this automated pipeline, since it depends on live market data and is meant for a human to read by hand; see the new README section "Testing and Continuous Integration" for the full division of responsibility between the two. |

---

## Deployment (Render)

This app is deployed on [Render](https://render.com) at
**https://fx-cash-risk-engine.onrender.com**.

Render does not auto-read the `Procfile` for native (non-Docker) runtimes —
the Start Command is set explicitly in the Render dashboard to match it:

    gunicorn app:app --bind 0.0.0.0:$PORT --timeout 120 --workers 1

The `PORT` environment variable is injected by Render automatically; gunicorn
binds directly to it via `$PORT` in the start command above. (Note: the
`os.environ.get('PORT', 8080)` fallback inside `app.py`'s `__main__` block is
only exercised when running locally with `python app.py` — gunicorn never
calls that block, since it imports the `app` object directly.)

To redeploy: push any commit to the `main` branch on GitHub. Render
automatically detects the push and redeploys within ~2 minutes.

---

## Tech Stack

| Layer | Technology |
|---|---|
| Web framework | Flask (Python) |
| Production server | Gunicorn |
| Market data | yfinance (Yahoo Finance) |
| Numerical computation | NumPy, Pandas, SciPy |
| Frontend | Vanilla HTML/CSS/JS + Chart.js 4.4 + chartjs-plugin-datalabels 2.2 |
| Hosting | Render |
| Version control | Git / GitHub |
