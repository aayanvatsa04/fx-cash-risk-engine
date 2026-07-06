"""
dashboard_engine.py — Dashboard Data Transformation Layer

This module sits between the VaR engine (exposure_engine.py) and the frontend
dashboard (calculator.html / dashboard.js). Its sole responsibility is to
transform the raw dict output of calculate_fx_var() into a clean,
chart-ready JSON structure that the frontend can render without performing
any financial mathematics itself.

=== ARCHITECTURE POSITION ===

    app.py
      ↓ calls
    exposure_engine.calculate_fx_var()
      ↓ result passed to
    dashboard_engine.prepare_dashboard_data()   ← THIS FILE
      ↓ returns
    chart-ready JSON dict  →  Flask jsonify  →  dashboard.js

This module:
  - IMPORTS FROM: exposure_engine (indirectly — receives its output dict)
  - IMPORTS FROM: scipy.stats, math (for pre-computing simulation components)
  - IS IMPORTED BY: app.py only
  - HAS NO KNOWLEDGE OF: Flask, HTML, Chart.js, or HTTP request/response

=== WHY PRE-COMPUTE SIMULATION COMPONENTS HERE (NOT IN JS) ===

The client-side simulation sliders update CFaR values live as the user drags.
To avoid needing the VaR formula in JavaScript (which would duplicate math
that only belongs in Python), the actual VaR engine (exposure_engine.py)
pre-computes the two components of each currency's Component CFaR:

    component_var = vol_part − drift_part
    where:
        vol_part   = Σ_{positions of this currency} (sᵢ × (Σs)ᵢ / σ_p) × Z
        drift_part = Σ_{positions of this currency} sᵢ × μᵢ_daily × Tᵢ  (SIGNED)

The JavaScript then only needs ONE formula, for ANY currency:
    new_cfar = (1 + Δ_vol) × vol_part − drift_part

For a spot rate shift (selected currency only):
    new_cfar = cfar * (1 + Δ_spot)     ← exact, because VaR ∝ E ∝ spot_rate

This keeps all VaR mathematics in Python and keeps the JavaScript as a pure
presentation layer — consistent with the project's separation-of-concerns principle.

=== V3.6 — vol_term/mu_term REMOVED (replaced by exact vol_part/drift_part) ===

Prior to V3.6, THIS module computed vol_term/mu_term directly, from a single
aggregate `net_notional_base` per currency:
    vol_term = |net_notional_base| × Z × σ_annual × √(effective_T/252)
    mu_term  = |net_notional_base| × μ_daily × effective_T

Two problems with this, both confirmed empirically before this rewrite:

  1. It is a fundamentally different, much cruder calculation than the
     exact component_var it was meant to approximate — a standalone
     single-position estimate that completely ignores cross-currency
     covariance (the entire reason Component CFaR exists in the first
     place). Testing against a real portfolio showed jumps of several
     hundred percent — even a sign flip (a currency that genuinely
     reduces portfolio risk appearing to increase it) — from a vol slider
     move of a few thousandths of a percent, because vol_term − mu_term
     simply did not equal component_var even in the Δ_vol → 0 limit.
  2. For a currency with zero NET notional but non-zero component_var
     (the cross-horizon residual case — see exposure_engine.py's
     calculate_cumulative_period_vars docstring), vol_term and mu_term
     were BOTH always exactly 0 (since they're built from
     net_notional_base, which is 0 by definition for this case) — so
     ANY non-zero vol delta snapped that currency's simulated CFaR
     straight to 0, regardless of how large its real risk was.

V3.6 replaces both fields with vol_part/drift_part, computed in
exposure_engine.py's _compute_component_vars_by_currency() directly from
the same per-position vol_component/drift_contribution arrays that produce
the exact component_var in the first place — not from net_notional_base at
all. By construction, vol_part − drift_part = component_var EXACTLY, so the
slider is continuous with the static baseline at Δ_vol = 0 by mathematical
necessity, not by coincidence. And under a uniform vol-regime shift (which
is exactly what this slider does — see that docstring for the full proof),
vol_part scales EXACTLY linearly — so the simulated value is no longer an
approximation at all for a pure vol shift, for any currency, long, short,
or flat.

This also corrects an architectural inconsistency: this module's own stated
purpose (above) is "transform... without performing any financial
mathematics itself" — yet the old vol_term/mu_term formula (Z × σ × √(T/252))
WAS financial mathematics, computed in the transformation layer rather than
the VaR engine layer. Moving this computation into exposure_engine.py (where
vol_component/drift_contribution were already being computed anyway, for
component_var) fixes that inconsistency as a side effect of fixing the bug.

For the cumulative period view, effective_T is still computed (and is still
useful as a DISPLAY field — see exposure_engine.py's
calculate_cumulative_period_vars docstring) but, as of V3.6, no longer feeds
any simulation math at all.

=== CUMULATIVE PERIOD VIEW (V3) ===

V3 adds a cumulative period filter to the bar chart. For each period, the
frontend receives a 'cumulative_periods' list built by _process_cumulative_periods().
Each period dict contains:
    - period_var: the exact consolidated VaR for positions in this window
    - currencies: list of per-currency dicts with net notional and component_cfar
    - vol_part / drift_part per currency: pre-computed (in exposure_engine.py)
      for the simulation sliders — V3.6: exact, not an approximation, for a
      pure vol-regime shift (see above)

The 'cfar' field in each period currency dict is the component VaR (risk
attribution), NOT a simple-sum bucket VaR. Component VaRs across all currencies
in a period sum exactly to the period_var by construction.

=== HEDGE EFFECTIVENESS FORMULA ===

Per-currency, per-bucket hedge effectiveness:

    hedge_effectiveness_pct = (1 - net_var / gross_var_at_bucket_t) × 100

This is mathematically clean because both net_var and gross_var use the SAME
T (bucket midpoint), SAME σ_annual, SAME μ_daily for the same currency.
Since VaR is linear in |E| when T, σ, μ are fixed:

    net_var / gross_var = |net_notional| / Σ|individual_notionals|

The ratio is identical whether computed in VaR or notional space.
Net effect: purely measures within-currency netting (natural hedge).
Nothing else is conflated.

LIMITATION: This metric is WITHIN-BUCKET only. A USD receivable in Bucket 1
and a USD payable in Bucket 2 do NOT net against each other here — they are
in different buckets. Their cross-bucket netting shows up only in the
consolidated V2.4 VaR (via ρ=1 and opposite signed exposures).

=== GROSS STANDALONE RISK — SCOPE (final state) ===

gross_standalone_sum = forwards_standalone_sum + cash_standalone_sum

    forwards_standalone_sum: sum of all Section 3 per-exposure standalone VaRs
                             (bucket midpoint T, no netting, no correlation)
                             Source: var_result['gross_attribution']['exposures']

    cash_standalone_sum:     simple-sum of all cash position VaRs at the FIXED
                             CASH_CONSOLIDATED_T_DAYS horizon (10 trading days)
                             (no diversification — same methodology as forwards)
                             Source: var_result['gross_cash_attribution']['exposures']
                             NOT var_result['spot_risk'] — see below.

This makes gross_standalone_sum scope-consistent with consolidated_var, which
also includes cash + forwards. The risk reduction percentage is therefore
a clean apples-to-apples comparison.

=== WHY CASH HERE USES A FIXED T, NOT cash_horizon ===

cash_standalone_sum is deliberately sourced from
var_result['gross_cash_attribution'] (computed at the fixed
CASH_CONSOLIDATED_T_DAYS = 10, matching the Bucket 1 midpoint convention used
by Bucketed Risk Detail and Consolidated Portfolio VaR) rather than from
var_result['spot_risk']['total_var'] (Section 1's own output, computed at the
user-adjustable Cash VaR Horizon dropdown).

This was a deliberate fix: the Cash VaR Horizon dropdown is documented to the
user as affecting ONLY the standalone Cash Book Risk card. Sourcing this sum
from spot_risk would have made the Gross Standalone Risk stat card — and
therefore Risk Reduction, since Risk Reduction = gross_standalone_sum −
consolidated_var — silently drift whenever the user changed that dropdown,
even though it has nothing to do with those two headline figures. Both now
use the same fixed cash convention as consolidated_var, so changing Cash VaR
Horizon affects the Cash Book Risk card and nothing else on the page.

KNOWN METHODOLOGICAL NOTE: cash VaRs use the fixed CASH_CONSOLIDATED_T_DAYS
(10 days), while forwards use bucket midpoint T (which varies per exposure,
10/42/95/189/315 depending on which bucket it falls in). Both conventions
mirror the exact T values used in the consolidated_var calculation for each
respective position type — see exposure_engine.py's CASH_CONSOLIDATED_T_DAYS
comment for the full rationale. The bucket midpoint approximation for
forwards is separately disclosed in the UI.

=== PORTFOLIO-LEVEL TOTAL RISK REDUCTION ===

    total_risk_reduction = gross_standalone_sum - consolidated_var

where:
    gross_standalone_sum  = sum of all per-position standalone VaRs
                            (forwards at bucket-midpoint T + cash at the
                            fixed CASH_CONSOLIDATED_T_DAYS, both independent
                            of the Cash VaR Horizon dropdown)
                            no netting, no cross-currency diversification
    consolidated_var      = V2.4 portfolio VaR using exact actual-T per position
                            with full cross-currency covariance (min(Ti,Tj))

The reduction combines TWO distinct effects:
    1. Natural hedging (within-currency netting, same bucket)
    2. Diversification benefit (cross-currency imperfect correlation, ρ < 1)
These are not separated at the portfolio level here — the UI labels it clearly
as a combined "Hedge + diversification (approx.)".

KNOWN APPROXIMATION: gross_standalone_sum uses bucket midpoint T for forwards,
while consolidated_var uses each position's actual T. This mismatch slightly
overstates the gross baseline (bucket midpoints can be larger than actual T for
positions early in a bucket), making risk reduction look marginally better than
strict apples-to-apples. This is disclosed in the UI tooltip.

=== LOSS-DISTRIBUTION CHART (V3.9) ===

The Cash Book Risk and Consolidated Portfolio VaR cards each display a
normal-distribution "loss distribution" bell curve, with the region beyond
the VaR cutoff shaded to visualise what the VaR figure actually means: the
boundary beyond which there is a (1 − confidence) chance of a larger loss.

This module does not compute the curve itself (that is a display concern,
handled client-side in calculator.html using the standard Gaussian PDF
formula — a generic, well-known statistical formula, not proprietary VaR
math). What this module DOES do is package the two numbers that fully
describe each card's underlying distribution:

    mean    = portfolio drift over the relevant horizon(s)
    std_dev = portfolio volatility over the relevant horizon(s)

Both were already computed inside var_engine.py's covariance functions
(calculate_portfolio_var_cov / calculate_portfolio_var_cov_mixed_t) as
intermediate steps toward the VaR figure itself, and were simply being
discarded before V3.9. Exposing them here — rather than having the frontend
try to reconstruct them, or having this module re-derive them — preserves
the project's single-source-of-truth principle: var_engine.py computes the
distribution's mean/std exactly once, and every consumer (the VaR number,
and now the chart) reads the same values. See the 'distribution' key built
in prepare_dashboard_data (Step 3b) for the exact structure sent to the
frontend, and exposure_engine.py's "Loss-distribution chart parameters
(V3.9)" module docstring section for the full chain from var_engine.py
through to this module.
"""

import math
from scipy.stats import norm


# =============================================================================
# MAIN ENTRY POINT
# =============================================================================

def prepare_dashboard_data(var_result: dict) -> dict:
    """
    Transforms the output of calculate_fx_var() into a chart-ready
    JSON dict for the dashboard frontend.

    This is a PURE TRANSFORMATION function — it contains no financial math
    beyond pre-computing simulation helper values (vol_term, mu_term) from
    the engine's existing output fields. All new computation uses only
    arithmetic on already-computed VaR outputs.

    === OPTION A — CASH INCLUDED IN GROSS BASELINE ===

    gross_standalone_sum now includes cash position standalone VaRs
    (via gross_cash_attribution — computed at the fixed
    CASH_CONSOLIDATED_T_DAYS horizon, deliberately independent of the
    user-adjustable Cash VaR Horizon dropdown / spot_risk's cash_horizon T)
    in addition to the forward standalone VaRs from Section 3.
    This makes the gross baseline scope-consistent with consolidated_var,
    which already includes cash + forwards. See this module's docstring,
    "GROSS STANDALONE RISK — SCOPE (final state)" section above, for the
    full rationale and the bug this fixed.

    Args:
        var_result: The full dict returned by calculate_fx_var().
                    Must contain:
                        'base_ccy':                str
                        'confidence':              float
                        'unified_buckets':         {'buckets': list, 'errors': list}
                        'gross_attribution':       {'exposures': list}
                        'gross_cash_attribution':  {'exposures': list} — cash
                                                    component of the gross
                                                    baseline (Option A above);
                                                    NOT the same as spot_risk
                        'consolidated_var':        {'total_var': float, ...}
                        'spot_risk':               {'total_var': float, ...} —
                                                    used only by the Cash Book
                                                    Risk card; deliberately NOT
                                                    used for gross_standalone_sum
                        'cumulative_vars':         dict — V3: per-period VaR and
                                                    components

    Returns:
        A dict with keys: base_ccy, confidence, z_score, summary, buckets,
        cumulative_periods, simulation_params, distribution, errors.
        See this function's "Step 3b" section below for the 'distribution'
        key's structure (V3.9 loss-distribution chart parameters).
    """
    confidence  = float(var_result.get('confidence', 0.95))
    base_ccy    = var_result.get('base_ccy', '')
    z_score     = float(norm.ppf(confidence))

    # -----------------------------------------------------------------------
    # Step 1: Process each bucket — extract per-currency display data and
    # pre-compute simulation helper values (vol_term, mu_term).
    # These feed the hedge effectiveness table.
    # -----------------------------------------------------------------------
    processed_buckets = []

    for bucket in var_result.get('unified_buckets', {}).get('buckets', []):
        currencies_out = []

        for ccy_data in bucket.get('currencies', []):
            ccy_entry = _process_currency_entry(ccy_data, z_score, bucket['midpoint_days'])
            currencies_out.append(ccy_entry)

        processed_buckets.append({
            'bucket_num':              int(bucket['bucket_num']),
            'bucket_label':            str(bucket['bucket_label']),
            'midpoint_days':           int(bucket['midpoint_days']),
            # covariance-adjusted total CFaR for this bucket (V2.2)
            'bucket_cfar':             round(float(bucket['bucket_var']),              2),
            # simple-sum total for comparison (assumes perfect correlation)
            'bucket_cfar_simple':      round(float(bucket['bucket_var_simple']),       2),
            # reduction from cross-currency imperfect correlation within this bucket
            'diversification_benefit': round(float(bucket['diversification_benefit']), 2),
            'currencies':              currencies_out,
        })

    # -----------------------------------------------------------------------
    # Step 2: Process cumulative period data (V3).
    # Transforms var_result['cumulative_vars'] into the chart-ready period list
    # for the bar chart dropdown filter. Relays the EXACT vol_part / drift_part
    # per currency per period (V3.6 — computed in exposure_engine.py, not here)
    # for the scenario simulation sliders. No z_score needed here any more —
    # see _process_cumulative_periods' docstring, "V3.6: NO MORE z_score
    # PARAMETER".
    # -----------------------------------------------------------------------
    cumulative_periods = _process_cumulative_periods(
        var_result = var_result,
    )

    # -----------------------------------------------------------------------
    # Step 3: Portfolio-level summary numbers.
    # -----------------------------------------------------------------------
    # Consolidated VaR (V2.4): single number using exact individual-position
    # covariance with min(Ti,Tj) cross-horizon terms. Cash + forwards included.
    consolidated_var = float(
        var_result.get('consolidated_var', {}).get('total_var', 0.0)
    )

    # Forwards standalone sum: Section 3 per-exposure VaRs summed with no
    # netting and no diversification. Forwards only, bucket-midpoint T.
    gross_exposures       = var_result.get('gross_attribution', {}).get('exposures', [])
    forwards_standalone   = sum(float(e.get('var', 0.0)) for e in gross_exposures)

    # Cash standalone sum: simple-sum of cash position VaRs at the fixed
    # CASH_CONSOLIDATED_T_DAYS horizon (10 trading days) — NOT cash_horizon.
    # Sourced from gross_cash_attribution (computed in exposure_engine.py at
    # the fixed T) rather than spot_risk (Section 1's own output, computed at
    # the user-adjustable Cash VaR Horizon dropdown). This keeps Gross
    # Standalone Risk — and therefore Risk Reduction — fully independent of
    # that dropdown, which is documented to affect only the Cash Book Risk
    # card. See the module docstring's "WHY CASH HERE USES A FIXED T" section
    # for the full rationale.
    gross_cash_exposures = var_result.get('gross_cash_attribution', {}).get('exposures', [])
    cash_standalone       = sum(float(e.get('var', 0.0)) for e in gross_cash_exposures)

    # Combined gross baseline: forwards (bucket-midpoint T) + cash (fixed
    # CASH_CONSOLIDATED_T_DAYS). No netting anywhere, no diversification
    # benefit applied. Both components are independent of cash_horizon.
    gross_standalone_sum  = forwards_standalone + cash_standalone

    # Total risk reduction: combined benefit of natural hedging AND cross-currency
    # diversification AND cross-horizon netting. Not decomposed here — use the
    # per-bucket hedge_effectiveness_pct for the isolated natural-hedge component.
    # Floored at 0 — cannot show negative risk reduction.
    total_risk_reduction = max(gross_standalone_sum - consolidated_var, 0.0)
    total_risk_reduction_pct = (
        round(total_risk_reduction / gross_standalone_sum * 100, 1)
        if gross_standalone_sum > 0 else 0.0
    )

    # Section 1 cash-only VaR (covariance-adjusted, at user-specified cash_horizon)
    spot_book_var = float(
        var_result.get('spot_risk', {}).get('total_var_cov',
        var_result.get('spot_risk', {}).get('total_var', 0.0))
    )

    # -----------------------------------------------------------------------
    # Step 3b: Loss-distribution chart parameters (V3.9).
    #
    # Two portfolio-level VaR figures — Cash Book Risk and Consolidated
    # Portfolio VaR — are each backed by an exact normal distribution:
    #     P&L ~ N(mean, std_dev²)
    # where mean/std_dev were computed by var_engine.py's covariance
    # functions as intermediate steps toward the VaR number itself (see
    # exposure_engine.py's "Loss-distribution chart parameters (V3.9)" module
    # docstring section for the full chain). This function does NO new
    # financial math here — it only reads the two already-computed numbers
    # per card and packages them, exactly like every other value in this
    # 'summary'-adjacent block above.
    #
    # The frontend (calculator.html) uses {mean, std_dev, var, confidence}
    # together with the already-provided top-level 'z_score' to draw a bell
    # curve and shade the tail beyond the VaR cutoff, which always sits at
    # exactly (mean − z_score × std_dev) on the P&L axis — this is the same
    # cutoff, by construction, as (−var) when var is the UN-floored raw VaR,
    # and is very close to −var when var was floored at 0 (a floored VaR
    # means the cutoff is on the gaining side, i.e. this loss distribution's
    # tail begins at a positive P&L value — the chart still draws correctly
    # in that case, it just shows the shaded "loss" region starting above 0).
    #
    # 'available' is False when there is no meaningful book to chart (no
    # cash positions, or zero portfolio positions) — the frontend uses this
    # to hide the chart entirely rather than drawing a degenerate flat line.
    # -----------------------------------------------------------------------
    spot_risk_dict   = var_result.get('spot_risk', {})
    consolidated_dict = var_result.get('consolidated_var', {})

    cash_book_distribution = {
        'available':   bool(spot_risk_dict.get('positions')),
        'mean':        round(float(spot_risk_dict.get('total_drift_T', 0.0)), 2),
        'std_dev':     round(float(spot_risk_dict.get('total_vol_T',   0.0)), 2),
        'var':         round(spot_book_var, 2),
        'confidence':  round(confidence, 4),
        # T used for this card — the user-adjustable Cash VaR Horizon
        # dropdown (var_result['cash_horizon']), NOT the fixed
        # CASH_CONSOLIDATED_T_DAYS used elsewhere in the app.
        'horizon_days': int(var_result.get('cash_horizon', 0)),
    }

    consolidated_portfolio_distribution = {
        'available':   bool(consolidated_dict.get('n_positions', 0) > 0),
        'mean':        round(float(consolidated_dict.get('portfolio_drift_T', 0.0)), 2),
        'std_dev':     round(float(consolidated_dict.get('portfolio_vol_T',   0.0)), 2),
        'var':         round(consolidated_var, 2),
        'confidence':  round(confidence, 4),
        # No single horizon_days here — every position keeps its own actual
        # settlement T inside the exact min(Ti,Tj) covariance calculation,
        # so there is no one T that describes "the" horizon for this card.
        'horizon_days': None,
    }

    # -----------------------------------------------------------------------
    # Step 4: Collect any engine errors to surface in the UI.
    # -----------------------------------------------------------------------
    errors = []
    bucket_errors = var_result.get('unified_buckets', {}).get('errors', [])
    gross_errors  = var_result.get('gross_attribution', {}).get('errors', [])
    for e in bucket_errors + gross_errors:
        msg = e.get('reason', str(e)) if isinstance(e, dict) else str(e)
        if msg not in errors:
            errors.append(msg)

    return {
        'base_ccy':   base_ccy,
        'confidence': round(confidence, 4),
        'z_score':    round(z_score, 6),

        'summary': {
            'consolidated_var':         round(consolidated_var,         2),
            'gross_standalone_sum':     round(gross_standalone_sum,     2),
            'total_risk_reduction':     round(total_risk_reduction,     2),
            'total_risk_reduction_pct': total_risk_reduction_pct,
            'spot_book_var':            round(spot_book_var,            2),
            # Methodology note surfaced in the UI tooltip on the Risk Reduction card.
            # Explains the one remaining known approximation in this metric.
            'methodology_note': (
                "Risk Reduction = gross standalone (all positions, no netting, no correlation) "
                "minus consolidated Portfolio VaR (full netting + correlation). "
                "Gross baseline: forwards use bucket-midpoint T (slight overstatement); "
                "cash uses a fixed 10-trading-day horizon, identical to what Consolidated VaR "
                "uses for cash — so cash contributes no mismatch here. Forwards in Consolidated "
                "VaR use each position's actual settlement T, which is what creates the one "
                "remaining approximation: the gross baseline is very slightly overstated for "
                "forwards. The reduction combines natural hedging (within-currency netting) and "
                "diversification benefit (ρ < 1 across currencies). "
                "See per-currency rows in the hedge table for the isolated natural-hedge component."
            ),
        },

        # Per-bucket data — used by the hedge effectiveness table.
        'buckets': processed_buckets,

        # V3 ADDITION: Cumulative period data for the bar chart dropdown filter.
        # One dict per period key ('1m', '3m', '6m', '12m', 'all').
        # 'cfar' field = component VaR (sums to period_var across all currencies).
        # Ordered as defined by CUMULATIVE_PERIOD_DEFINITIONS in exposure_engine.py.
        'cumulative_periods': cumulative_periods,

        # Slider range configuration. The frontend reads these to set slider
        # min/max, so changing them here automatically updates the UI.
        'simulation_params': {
            'currency_delta_min':  -0.10,   # −10%: selected currency depreciates 10%
            'currency_delta_max':  +0.10,   # +10%: selected currency appreciates 10%
            'vol_delta_min':       -0.25,   # −25%: volatility regime calms significantly
            'vol_delta_max':       +0.25,   # +25%: volatility regime spikes (stress)
        },

        # V3.9 ADDITION: loss-distribution chart parameters for the Cash Book
        # Risk and Consolidated Portfolio VaR cards. Each sub-dict is
        # {available, mean, std_dev, var, confidence, horizon_days} — see
        # this function's "Step 3b" comment block above for the full
        # derivation and the frontend rendering contract.
        'distribution': {
            'cash_book':              cash_book_distribution,
            'consolidated_portfolio': consolidated_portfolio_distribution,
        },

        'errors': errors,
    }


# =============================================================================
# INTERNAL HELPERS
# =============================================================================

def _process_cumulative_periods(var_result: dict) -> list[dict]:
    """
    Transforms var_result['cumulative_vars'] (from exposure_engine.py) into
    the list of chart-ready period dicts consumed by dashboard.js.

    Called once per calculate request during prepare_dashboard_data. Ordered
    as defined by CUMULATIVE_PERIOD_DEFINITIONS ('1m', '3m', '6m', '12m', 'all').

    === TRANSFORMATION PER PERIOD ===

    For each period in cumulative_vars:
        1. For each currency in period['currencies']:
           a. Pass through vol_part and drift_part as-is — these are already
              the EXACT decomposition computed by exposure_engine.py's
              _compute_component_vars_by_currency() (V3.6). This function
              performs NO further math on them; it is a pure passthrough,
              consistent with this module's "no financial mathematics"
              principle (see module docstring, "V3.6 — vol_term/mu_term
              REMOVED", for why the PREVIOUS version of this function
              violated that principle and how this version fixes it).
           b. Derive net_notional_foreign from base / spot_rate, preserving sign.
           c. Map component_var → cfar (named 'cfar' for simulation compatibility
              with applySimulation() in dashboard.js, which reads ccy.cfar).
        2. Sort currencies by |net_notional_base| descending (largest bars first).
        3. Build the period output dict.

    === V3.6: NO MORE z_score PARAMETER ===

    Prior to V3.6, this function took a z_score argument and used it (along
    with effective_T) to compute vol_term/mu_term itself — see module
    docstring for why that was both mathematically flawed (vol_term/mu_term
    could diverge sharply from the exact component_var they approximated)
    and an architectural inconsistency (real VaR math living in the
    transformation layer). As of V3.6, vol_part/drift_part arrive already
    computed and exact from exposure_engine.py, so this function has no
    further use for z_score — it's been removed from the signature
    entirely rather than left as a silently-unused parameter.

    Args:
        var_result: Full output dict from calculate_fx_var(). Must contain
                    'cumulative_vars' as added by V3.

    Returns:
        List of period dicts ordered ['1m', '3m', '6m', '12m', 'all'].
        Each dict:
        {
            'key':          str,         — '3m'
            'label':        str,         — 'Next 3 months'
            'period_var':   float,       — exact consolidated VaR for this window
            'max_days':     int|None,    — T cutoff in trading days (None = all)
            'n_positions':  int,         — individual positions included
            'currencies':   list[dict],  — sorted by |net_notional_base| desc
        }

        Each currency dict:
        {
            'currency':             str,     — 'USD'
            'net_notional_base':    float,   — |net signed base|
            'net_notional_foreign': float,   — signed net in foreign ccy
            'net_direction':        str,     — 'long', 'short', 'flat'
            'cfar':                 float,   — component VaR (risk attribution bar)
            'spot_rate':            float,   — base per 1 foreign
            'annualised_vol':       float,   — σ_annual
            'annualised_vol_pct':   float,   — for display as "4.56%"
            'daily_mean':           float,   — μ_daily
            'effective_T':          float,   — exposure-weighted avg T (DISPLAY
                                                ONLY as of V3.6 — see module docstring)
            'vol_part':             float,   — V3.6: EXACT vol-driven part of cfar,
                                                for the vol slider. Scales exactly
                                                linearly under a uniform vol shift.
            'drift_part':           float,   — V3.6: EXACT drift-driven part of cfar
                                                (signed). Constant under a vol shift.
                                                cfar = vol_part - drift_part, exactly.
        }
    """
    # Canonical order for period output — must match CUMULATIVE_PERIOD_DEFINITIONS
    PERIOD_ORDER = ['1m', '3m', '6m', '12m', 'all']

    cumulative_vars = var_result.get('cumulative_vars', {})
    periods_out     = []

    for key in PERIOD_ORDER:
        pdata = cumulative_vars.get(key)
        if pdata is None:
            # This period key is missing — skip silently.
            # In practice this shouldn't happen (all 5 keys are always produced),
            # but the defensive check keeps this robust against engine changes.
            continue

        currencies_out = []

        for ccy, cdata in pdata.get('currencies', {}).items():
            net_notional_base = float(cdata.get('net_notional_base', 0.0))
            ann_vol           = float(cdata.get('ann_vol',            0.0))
            daily_mean        = float(cdata.get('daily_mean',         0.0))
            effective_T       = float(cdata.get('effective_T',        1.0))
            net_direction     = str(cdata.get('net_direction',        'flat'))
            component_cfar    = float(cdata.get('component_var',      0.0))
            spot_rate         = float(cdata.get('spot_rate',          1.0))

            # --- V3.6: vol_part / drift_part pass through unchanged ---
            # These arrive already exact from exposure_engine.py's
            # _compute_component_vars_by_currency() — computed from the same
            # per-position vol_component/drift_contribution arrays that
            # produce component_cfar itself, NOT from net_notional_base.
            # No computation happens here; this function only relays them.
            # See module docstring, "V3.6 — vol_term/mu_term REMOVED", for
            # the full history and proof of exactness under a uniform vol shift.
            vol_part   = float(cdata.get('vol_part',   0.0))
            drift_part = float(cdata.get('drift_part', 0.0))

            # --- Net notional in foreign currency ---
            # Derive from base / spot_rate, preserving the direction sign.
            if spot_rate > 0:
                net_notional_foreign_abs = net_notional_base / spot_rate
            else:
                net_notional_foreign_abs = 0.0
            # Apply direction sign: short positions have negative foreign notional
            net_notional_foreign = (
                -net_notional_foreign_abs if net_direction == 'short'
                else net_notional_foreign_abs
            )

            currencies_out.append({
                'currency':             ccy,
                'net_notional_base':    round(net_notional_base,         2),
                'net_notional_foreign': round(net_notional_foreign,       2),
                'net_direction':        net_direction,
                # 'cfar': named to match the field expected by applySimulation() in
                # dashboard.js — for period currencies this is the component VaR
                # (risk attribution) rather than the per-bucket net VaR.
                # Component VaRs sum to period_var across all currencies.
                'cfar':                 round(component_cfar,            2),
                'spot_rate':            round(spot_rate,                  6),
                'annualised_vol':       round(ann_vol,                    6),
                # annualised_vol_pct: for display as "4.56%"
                'annualised_vol_pct':   round(ann_vol * 100.0,            2),
                'daily_mean':           round(daily_mean,                 8),
                # effective_T: DISPLAY ONLY as of V3.6 (Chart Detail Panel's
                # "Eff. horizon" row) — no longer feeds any simulation math.
                'effective_T':          round(effective_T,                1),
                # Simulation components (V3.6: EXACT, passed through as-is —
                # see this function's docstring)
                'vol_part':             round(vol_part,                   2),
                'drift_part':           round(drift_part,                 2),
            })

        # Sort by absolute net notional descending — largest exposure bars appear first
        currencies_out.sort(key=lambda x: x['net_notional_base'], reverse=True)

        periods_out.append({
            'key':         key,
            'label':       str(pdata.get('label', key)),
            'period_var':  round(float(pdata.get('period_var', 0.0)), 2),
            'max_days':    pdata.get('max_days'),          # None for 'all'
            'n_positions': int(pdata.get('n_positions', 0)),
            'currencies':  currencies_out,
        })

    return periods_out


def _process_currency_entry(ccy_data: dict, z_score: float, midpoint_days: int) -> dict:
    """
    Processes a single currency dict from a bucket's 'currencies' list into
    the chart-ready format, including pre-computed simulation helper values.

    Called once per (bucket, currency) pair during prepare_dashboard_data.

    === SIMULATION COMPONENT PRE-COMPUTATION ===

    The CFaR formula for a single net currency position is:

        CFaR_long  = |E| × (Z × σ_T − μ_T)   [fear FCY depreciation]
        CFaR_short = |E| × (Z × σ_T + μ_T)   [fear FCY appreciation]

    Decomposing:
        vol_term = |E| × Z × σ_T    where σ_T = σ_annual × √(T/252)
        mu_term  = |E| × μ_daily × T             (SIGNED: inherits sign of μ_daily)

    With these two values stored, JavaScript can compute exact new CFaR for any
    volatility shift Δ_vol WITHOUT knowing the VaR formula:

        new_CFaR_long  = vol_term × (1 + Δ_vol) − mu_term
        new_CFaR_short = vol_term × (1 + Δ_vol) + mu_term
        (floor both at 0 — VaR cannot be negative)

    For a spot rate shift Δ_spot on the selected currency:
        new_CFaR = CFaR × (1 + Δ_spot)       [exact, because VaR ∝ E ∝ spot_rate]

    WHY IS vol_term ALONE USED FOR THE VOL SLIDER, NOT cfar × (1 + Δ)?
        cfar = vol_term − mu_term (for long)
        cfar × (1 + Δ) = vol_term × (1 + Δ) − mu_term × (1 + Δ)   ← WRONG
        Correct:         vol_term × (1 + Δ) − mu_term                ← mu_term unchanged

    The drift term (mu_term) does NOT scale with volatility — it is driven by
    the historical daily return mean, which is independent of the vol regime.
    So scaling cfar by (1 + Δ) overstates the drift effect for large Δ.
    The decomposed formula is exact.

    === HEDGE EFFECTIVENESS ===

    hedge_effectiveness_pct = (1 − net_var / gross_var_at_bucket_t) × 100

    Only meaningful (and non-zero) when gross_var > net_var, i.e. there is at
    least one offsetting position in this currency bucket.
    When net_direction == 'flat' (perfectly hedged): net_var = 0, effectiveness = 100%.

    === SGD -0 DISPLAY FIX ===

    hedge_benefit is floored at 0.0 before rounding to prevent floating-point
    noise from producing display artifacts like "SGD -0". Theoretically,
    hedge_benefit = gross_var - net_var ≥ 0 always (net VaR ≤ gross VaR by
    construction), but floating-point arithmetic can produce tiny negatives
    (e.g. -0.0003) that round to -0.00. max(benefit, 0.0) eliminates this.

    Args:
        ccy_data:      Single currency dict from the engine's bucket output.
                       Expected keys: 'currency', 'net_notional_base',
                       'net_notional_foreign', 'net_direction', 'net_var',
                       'gross_var_at_bucket_t', 'hedge_benefit', 'spot_rate',
                       'annualised_vol', 'daily_mean'.
        z_score:       norm.ppf(confidence) — the confidence-level Z multiplier.
        midpoint_days: Bucket midpoint T in trading days (e.g. 10 for Bucket 1).

    Returns:
        Dict with all fields needed by the chart and simulation layer.
    """
    T                  = midpoint_days
    ann_vol            = float(ccy_data.get('annualised_vol',         0.0))
    daily_mean         = float(ccy_data.get('daily_mean',             0.0))
    net_notional_base  = float(ccy_data.get('net_notional_base',      0.0))
    net_var            = float(ccy_data.get('net_var',                0.0))
    gross_var          = float(ccy_data.get('gross_var_at_bucket_t',  0.0))
    net_direction      = str(ccy_data.get('net_direction',            'flat'))

    # --- Pre-compute simulation components ---

    # σ_T: annualised vol scaled to the bucket horizon
    # σ_T = σ_annual × √(T / 252)
    sigma_T   = ann_vol * math.sqrt(T / 252.0) if T > 0 else 0.0

    # vol_term: the pure volatility contribution to CFaR (always non-negative)
    # = |net_notional_base| × Z × σ_T
    vol_term  = net_notional_base * z_score * sigma_T

    # mu_term: the drift contribution (SIGNED — inherits sign of μ_daily)
    # = |net_notional_base| × μ_daily × T
    # Positive μ_daily means FCY is appreciating vs base (drifting upward).
    # This REDUCES CFaR for long positions (drift offsets downside risk).
    # This INCREASES CFaR for short positions (drift works against you).
    mu_term   = net_notional_base * daily_mean * T

    # --- Hedge effectiveness ---
    # Clean ratio when gross_var > 0 (there was at least one offsetting position).
    # For flat currencies (net = 0, gross > 0): hedge_effectiveness = 100%.
    # For unhedged currencies (only one direction, no offset): = 0%.
    if gross_var > 0:
        hedge_effectiveness_pct = round((1.0 - net_var / gross_var) * 100.0, 1)
    else:
        # gross_var = 0 only if there were no positions — shouldn't reach this
        # branch since the engine only includes currencies with data, but guard.
        hedge_effectiveness_pct = 0.0

    return {
        'currency':                str(ccy_data.get('currency',              '')),
        # Signed net notional in foreign currency (positive = net long = net receivable)
        'net_notional_foreign':    round(float(ccy_data.get('net_notional_foreign', 0.0)), 2),
        # Unsigned net notional in base currency (absolute value — for bar height)
        'net_notional_base':       round(net_notional_base,                  2),
        # Direction of net position
        'net_direction':           net_direction,
        # CFaR on the net position (covariance-adjusted if bucket has 2+ currencies)
        'cfar':                    round(net_var,                            2),
        # Sum of standalone CFaRs (no netting) at bucket T — the gross baseline
        'gross_cfar':              round(gross_var,                          2),
        # Natural hedge benefit = gross_cfar - cfar (the VaR saved by netting).
        # Floored at 0.0 before rounding to prevent floating-point noise producing
        # display artefacts like "SGD -0" (see docstring for explanation).
        'hedge_benefit':           round(max(float(ccy_data.get('hedge_benefit', 0.0)), 0.0), 2),
        # Hedge effectiveness as a percentage of gross CFaR eliminated by netting
        'hedge_effectiveness_pct': hedge_effectiveness_pct,
        # Market data (for display and info tooltips)
        'spot_rate':               round(float(ccy_data.get('spot_rate',    0.0)), 6),
        'annualised_vol':          round(ann_vol,                            6),
        # annualised_vol_pct: for display as "4.56%"
        'annualised_vol_pct':      round(ann_vol * 100.0,                    2),
        'daily_mean':              round(daily_mean,                         8),
        'midpoint_days':           int(T),
        # --- Simulation components (pre-computed for exact client-side vol slider) ---
        # JavaScript uses: new_cfar = vol_term*(1+Δv) ∓ mu_term (∓ depends on direction)
        # See module docstring and _process_currency_entry docstring for full derivation.
        'vol_term':                round(vol_term,                           2),
        'mu_term':                 round(mu_term,                            6),  # small, keep precision
    }
