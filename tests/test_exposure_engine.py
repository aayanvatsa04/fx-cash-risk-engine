"""
tests/test_exposure_engine.py

Automated tests for exposure_engine.py, the business logic layer that sits
between the raw math in var_engine.py and the Flask web layer in app.py.

WHAT THIS FILE COVERS
======================

Unlike test_var_engine.py, most of the functions tested here need market
data to run at all, and several also need a stable, known settlement date
to work out which time bucket a future exposure falls into. Every test
below therefore uses the mock_market_fetch and fixed_today fixtures
defined in tests/conftest.py, so nothing in this file ever makes a real
network call or depends on which real world calendar day it happens to run
on.

THE THREE SPECIFIC QUESTIONS THIS FILE DIRECTLY ANSWERS
==========================================================

This test file exists because of one direct question raised during manual
testing of the loss distribution chart feature: does anything break at
confidence levels other than the default 95 percent, since all of that
manual testing had only ever used 95 percent. The tests in this file give
a permanent, automatically re checked answer to that question, plus two
closely related questions that came up in the same conversation:

  1. Do the mean and standard deviation behind the loss distribution
     chart stay exactly fixed while only the VaR figure itself changes,
     across every confidence level the Confidence dropdown offers.
  2. Does a floored VaR (strong favourable drift dominating volatility)
     still produce a sensible, usable result rather than a crash or a
     nonsensical chart.
  3. Do genuinely empty or partially broken inputs (no positions at all,
     a single position only, or one currency's market data fetch having
     failed) get handled gracefully rather than raising an unexpected
     exception.
"""

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from exposure_engine import (
    _add_covariance_to_spot_risk,
    assign_to_bucket,
    calculate_consolidated_portfolio_var,
    calculate_fx_var,
    count_trading_days,
    recommend_hedges,
)


ALL_CONFIDENCE_LEVELS = [0.90, 0.95, 0.99]


# =============================================================================
# count_trading_days and assign_to_bucket
# =============================================================================
#
# These two functions are pure date arithmetic with no market data
# dependency, so only the fixed_today fixture is needed here, not
# mock_market_fetch.

class TestCountTradingDays:
    def test_past_date_returns_zero(self, fixed_today):
        """
        A settlement date that has already passed carries no future risk,
        so the function must return exactly zero rather than a negative
        number of days.
        """
        assert count_trading_days("2020-01-01") == 0

    def test_todays_date_returns_zero(self, fixed_today):
        """
        A settlement date equal to today itself has already settled by
        the time risk would need to be measured, so this is also treated
        as zero trading days of remaining exposure.
        """
        assert count_trading_days(fixed_today.strftime("%Y-%m-%d")) == 0

    def test_one_week_ahead_counts_five_business_days(self, fixed_today):
        """
        fixed_today is a Monday (2026 07 06). Exactly one calendar week
        later is also a Monday, which is five business days away
        (Tuesday through Friday of this week, plus the following Monday),
        a simple, hand countable sanity check of the underlying pandas
        business day range logic.
        """
        one_week_later = (fixed_today + pd_offset_days(7)).strftime("%Y-%m-%d")
        assert count_trading_days(one_week_later) == 5


def pd_offset_days(n):
    """Small local helper avoiding a top level pandas Timedelta import just for one test."""
    return pd.Timedelta(days=n)


class TestAssignToBucket:
    """
    Confirms every trading day count lands in the bucket the project's own
    BUCKET_DEFINITIONS table promises: 0 to 21 days is Bucket 1, 21 to 63
    is Bucket 2, 63 to 126 is Bucket 3, 126 to 252 is Bucket 4, and 252
    days or more is Bucket 5, with no gaps and no overlaps at the exact
    boundary values.
    """

    @pytest.mark.parametrize(
        "trading_days,expected_bucket_num",
        [
            (0, 1),
            (20, 1),
            (21, 2),  # exact lower boundary of Bucket 2
            (62, 2),
            (63, 3),  # exact lower boundary of Bucket 3
            (125, 3),
            (126, 4),  # exact lower boundary of Bucket 4
            (251, 4),
            (252, 5),  # exact lower boundary of Bucket 5, open ended
            (10_000, 5),  # far in the future, still Bucket 5
        ],
    )
    def test_boundary_values_land_in_the_correct_bucket(self, trading_days, expected_bucket_num):
        bucket = assign_to_bucket(trading_days)
        assert bucket["num"] == expected_bucket_num


# =============================================================================
# calculate_fx_var: the full engine pipeline, run end to end
# =============================================================================

def _sample_portfolio():
    """
    One small, fixed, mixed portfolio (cash plus forwards, both
    currencies) reused across most of the tests below, so each test only
    needs to describe what is different about it rather than repeating
    the whole portfolio definition every time.
    """
    cash_positions = [
        {"currency": "USD", "balance": 200_000.0},
        {"currency": "MYR", "balance": 500_000.0},
    ]
    exposures = [
        {
            "currency": "MYR",
            "amount": 1_000_000.0,
            "settlement_date": "2026-12-01",
            "direction": "payable",
        },
        {
            "currency": "USD",
            "amount": 50_000.0,
            "settlement_date": "2026-09-01",
            "direction": "receivable",
        },
    ]
    return cash_positions, exposures


class TestCalculateFxVarAcrossConfidenceLevels:
    """
    The direct, permanent answer to "does the engine break at confidence
    levels other than 95 percent". Runs the entire calculate_fx_var
    pipeline, the same function app.py's POST /calculate route calls,
    once per confidence level, and checks every important invariant holds
    at every single one of them.
    """

    @pytest.mark.parametrize("confidence", ALL_CONFIDENCE_LEVELS)
    def test_runs_without_raising_at_every_confidence_level(
        self, mock_market_fetch, fixed_today, confidence
    ):
        cash_positions, exposures = _sample_portfolio()
        result = calculate_fx_var(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            confidence=confidence,
            period="1y",
            cash_horizon=10,
        )

        # Every top level key documented in calculate_fx_var's own
        # docstring must be present, so a future change can never
        # silently drop one of them without a test noticing.
        for key in (
            "base_ccy",
            "confidence",
            "cash_horizon",
            "spot_risk",
            "unified_buckets",
            "gross_attribution",
            "gross_cash_attribution",
            "consolidated_var",
            "cumulative_vars",
        ):
            assert key in result

        assert result["confidence"] == pytest.approx(confidence)
        assert result["consolidated_var"]["total_var"] > 0

    def test_mean_and_std_are_identical_across_confidence_levels(
        self, mock_market_fetch, fixed_today
    ):
        """
        Runs the sample portfolio once per confidence level and confirms
        the underlying P&L distribution behind BOTH loss distribution
        charts (Cash Book Risk and Consolidated Portfolio VaR) is
        completely unaffected by which confidence level was requested,
        while the VaR figure itself scales up as confidence increases.
        This is the single most direct, end to end version of the check
        that prompted this whole test file to be written.
        """
        cash_positions, exposures = _sample_portfolio()

        results_by_confidence = {}
        for confidence in ALL_CONFIDENCE_LEVELS:
            results_by_confidence[confidence] = calculate_fx_var(
                cash_positions=cash_positions,
                exposures=exposures,
                base_ccy="SGD",
                confidence=confidence,
                period="1y",
                cash_horizon=10,
            )

        baseline = results_by_confidence[ALL_CONFIDENCE_LEVELS[0]]

        for confidence in ALL_CONFIDENCE_LEVELS[1:]:
            this_result = results_by_confidence[confidence]

            # Cash Book Risk's distribution parameters (added in V3.9)
            assert this_result["spot_risk"]["total_vol_T"] == pytest.approx(
                baseline["spot_risk"]["total_vol_T"], rel=1e-9
            )
            assert this_result["spot_risk"]["total_drift_T"] == pytest.approx(
                baseline["spot_risk"]["total_drift_T"], rel=1e-9
            )

            # Consolidated Portfolio VaR's distribution parameters
            assert this_result["consolidated_var"]["portfolio_vol_T"] == pytest.approx(
                baseline["consolidated_var"]["portfolio_vol_T"], rel=1e-9
            )
            assert this_result["consolidated_var"]["portfolio_drift_T"] == pytest.approx(
                baseline["consolidated_var"]["portfolio_drift_T"], rel=1e-9
            )

            # But the actual VaR figures themselves must scale UP as
            # confidence increases, since ALL_CONFIDENCE_LEVELS is listed
            # in increasing order.
            assert (
                this_result["consolidated_var"]["total_var"]
                >= baseline["consolidated_var"]["total_var"]
            )

    def test_empty_portfolio_does_not_raise(self, mock_market_fetch, fixed_today):
        """
        Calling the engine with no cash positions and no future exposures
        at all must return a well defined, all zero style result rather
        than crashing. In the real, deployed application, app.py's own
        request validation (_parse_and_validate_request) already rejects
        this case before the engine is ever called, so this scenario
        should never actually reach production code. This test exists
        anyway as a second, independent line of defence directly on the
        engine itself, in case a future caller of calculate_fx_var is
        ever added that does not go through that same validation step.
        """
        result = calculate_fx_var(
            cash_positions=[],
            exposures=[],
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
            cash_horizon=10,
        )

        assert result["spot_risk"]["total_var"] == 0.0
        assert result["consolidated_var"]["total_var"] == 0.0
        assert result["consolidated_var"]["n_positions"] == 0

    def test_single_cash_position_only_does_not_raise(self, mock_market_fetch, fixed_today):
        """
        A single cash position with no future exposures at all exercises
        the "fewer than two positions" fallback branch inside
        _add_covariance_to_spot_risk (see that function's own docstring),
        where no real correlation matrix can be built at all. This must
        still produce a usable result with a positive VaR figure.
        """
        result = calculate_fx_var(
            cash_positions=[{"currency": "USD", "balance": 300_000.0}],
            exposures=[],
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
            cash_horizon=10,
        )

        assert result["spot_risk"]["total_var"] > 0
        assert result["spot_risk"]["total_var_cov"] == pytest.approx(
            result["spot_risk"]["total_var"]
        )
        assert result["spot_risk"]["diversification_benefit"] == 0.0

    def test_one_currencys_missing_market_data_is_excluded_gracefully(
        self, monkeypatch, fixed_today
    ):
        """
        Simulates a real world situation where Yahoo Finance successfully
        returns data for one currency but fails for another (for example,
        an exotic or thinly traded pair with no available history). The
        engine must exclude only the broken currency, report it in the
        relevant errors list, and still return a usable result built from
        whichever currencies DID succeed, rather than the whole request
        failing outright just because of one bad currency.

        This test deliberately does not use the shared mock_market_fetch
        fixture, since that fixture is built to raise loudly on an
        unrecognised currency rather than simulate a soft, partial
        failure. A small, purpose built mock is defined inline instead,
        which is exactly the pattern mock_market_fetch's own docstring in
        conftest.py recommends for a scenario like this one.
        """
        good_returns = pd.Series(
            np.random.default_rng(1).normal(0.0001, 0.08 / np.sqrt(252), 300),
            index=pd.bdate_range("2025-01-01", periods=300),
        )

        def fake_fetch_market_data_batch(currencies, base_ccy, period="1y"):
            wanted = {c.upper().strip() for c in currencies if c.upper().strip() != base_ccy.upper()}
            result = {}
            for ccy in wanted:
                if ccy == "USD":
                    result[ccy] = {
                        "ann_vol": 0.08,
                        "daily_mean": 0.0001,
                        "returns": good_returns,
                        "spot_rate": 1.35,
                        "used_cross_rate": False,
                        "error": None,
                    }
                else:
                    # Every other currency simulates a failed fetch, the
                    # same shape fetch_market_data_batch itself produces
                    # when an individual currency's own fetch raises.
                    result[ccy] = {
                        "ann_vol": None,
                        "daily_mean": None,
                        "returns": None,
                        "spot_rate": None,
                        "used_cross_rate": False,
                        "error": "Simulated fetch failure for this test",
                    }
            return result

        monkeypatch.setattr(
            "exposure_engine.fetch_market_data_batch", fake_fetch_market_data_batch
        )

        def fake_fetch_pair_returns(foreign_ccy, base_ccy, period="1y"):
            if foreign_ccy == "USD":
                return (0.08, 0.0001, good_returns, 1.35, False)
            raise ValueError(
                f"Simulated fetch failure for this test: {foreign_ccy}"
            )

        monkeypatch.setattr("var_engine.fetch_pair_returns", fake_fetch_pair_returns)

        result = calculate_fx_var(
            cash_positions=[
                {"currency": "USD", "balance": 200_000.0},
                {"currency": "MYR", "balance": 500_000.0},  # this one will fail
            ],
            exposures=[],
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
            cash_horizon=10,
        )

        # USD alone should have produced a positive VaR figure.
        assert result["spot_risk"]["total_var"] > 0
        # Exactly one position (USD) should have succeeded.
        assert len(result["spot_risk"]["positions"]) == 1
        assert result["spot_risk"]["positions"][0]["currency"] == "USD"
        # MYR's failure should be visible in the errors list, not silently swallowed.
        assert any(
            e["currency"] == "MYR" for e in result["spot_risk"]["errors"]
        )

    def test_strong_favourable_drift_still_produces_a_valid_floored_result(
        self, monkeypatch, fixed_today
    ):
        """
        Engineers a currency with an unrealistically large positive daily
        mean return relative to its volatility, deliberately pushing the
        raw VaR figure negative (see test_var_engine.py's equivalent unit
        test on calculate_parametric_var for the same idea at the single
        function level). At the full engine level, this must still
        produce a sensible, usable spot_risk block: the displayed VaR
        floored at zero, the var_was_floored flag set, and a still valid
        (finite, non crashing) mean and standard deviation for the loss
        distribution chart to draw from.
        """
        extreme_returns = pd.Series(
            np.random.default_rng(1).normal(0.01, 0.02 / np.sqrt(252), 300),
            index=pd.bdate_range("2025-01-01", periods=300),
        )

        def fake_fetch_market_data_batch(currencies, base_ccy, period="1y"):
            return {
                "USD": {
                    "ann_vol": 0.02,
                    "daily_mean": 0.01,
                    "returns": extreme_returns,
                    "spot_rate": 1.35,
                    "used_cross_rate": False,
                    "error": None,
                }
            }

        monkeypatch.setattr(
            "exposure_engine.fetch_market_data_batch", fake_fetch_market_data_batch
        )

        def fake_fetch_pair_returns(foreign_ccy, base_ccy, period="1y"):
            return (0.02, 0.01, extreme_returns, 1.35, False)

        monkeypatch.setattr("var_engine.fetch_pair_returns", fake_fetch_pair_returns)

        result = calculate_fx_var(
            cash_positions=[{"currency": "USD", "balance": 500_000.0}],
            exposures=[],
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
            cash_horizon=60,
        )

        position = result["spot_risk"]["positions"][0]
        assert position["var_was_floored"] is True
        assert position["var"] == 0.0
        assert position["var_raw"] < 0

        # The distribution parameters must still be finite, real numbers,
        # never NaN or infinite, so the loss distribution chart always has
        # something sensible to draw even in this extreme scenario.
        assert np.isfinite(result["spot_risk"]["total_vol_T"])
        assert np.isfinite(result["spot_risk"]["total_drift_T"])


# =============================================================================
# calculate_consolidated_portfolio_var, tested directly
# =============================================================================

class TestCalculateConsolidatedPortfolioVar:
    def test_empty_portfolio_returns_zero_without_raising(self, mock_market_fetch, fixed_today):
        result = calculate_consolidated_portfolio_var(
            cash_positions=[],
            exposures=[],
            base_ccy="SGD",
            market_data={},
            confidence=0.95,
        )
        assert result["n_positions"] == 0
        assert result["total_var"] == 0.0
        assert result["portfolio_vol_T"] == 0.0
        assert result["portfolio_drift_T"] == 0.0

    @pytest.mark.parametrize("confidence", ALL_CONFIDENCE_LEVELS)
    def test_cutoff_identity_holds_at_every_confidence_level(
        self, mock_market_fetch, fixed_today, confidence
    ):
        """
        The same cutoff identity proven at the pure math level in
        test_var_engine.py's TestCutoffIdentity class, checked again here
        one layer up, against the actual dict this function returns to
        the rest of the application. Two layers of the same check are
        deliberately kept: the lower level test proves the formula itself
        is correct, and this test proves calculate_consolidated_portfolio_var
        correctly passes that formula's output through into its own
        return value without accidentally dropping or corrupting it along
        the way.
        """
        cash_positions, exposures = _sample_portfolio()
        market_data = {
            "USD": {"ann_vol": 0.08, "daily_mean": 0.0001, "spot_rate": 1.35,
                     "returns": _series(1), "used_cross_rate": False, "error": None},
            "MYR": {"ann_vol": 0.10, "daily_mean": -0.00005, "spot_rate": 0.29,
                     "returns": _series(2), "used_cross_rate": False, "error": None},
        }

        result = calculate_consolidated_portfolio_var(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            market_data=market_data,
            confidence=confidence,
        )

        z = norm.ppf(confidence)
        cutoff = result["portfolio_drift_T"] - z * result["portfolio_vol_T"]
        assert cutoff == pytest.approx(-result["total_var_raw"], abs=0.02)


def _series(seed):
    return pd.Series(
        np.random.default_rng(seed).normal(0.0001, 0.08 / np.sqrt(252), 300),
        index=pd.bdate_range("2025-01-01", periods=300),
    )


# =============================================================================
# _add_covariance_to_spot_risk, tested directly against each of its three branches
# =============================================================================

class TestAddCovarianceToSpotRisk:
    """
    _add_covariance_to_spot_risk has three distinct code paths depending
    on how much usable data is available (see that function's own
    docstring for the full explanation). Each one is tested directly
    here, matching exactly the three scenarios manually verified during
    the loss distribution chart feature's own development.
    """

    def test_single_position_branch(self):
        spot_risk = {
            "total_var": 1000.0,
            "days": 10,
            "positions": [
                {
                    "currency": "USD",
                    "exposure_base": 500_000.0,
                    "annualised_vol": 0.08,
                    "daily_mean": 0.0001,
                    "var": 1000.0,
                }
            ],
        }
        _add_covariance_to_spot_risk(spot_risk, market_data={}, confidence=0.95)

        assert spot_risk["total_var_cov"] == spot_risk["total_var"]
        assert spot_risk["diversification_benefit"] == 0.0
        assert spot_risk["total_vol_T"] > 0
        assert np.isfinite(spot_risk["total_drift_T"])

    def test_missing_returns_data_fallback_branch(self):
        """
        Two positions exist, but no returns series data was supplied for
        either (market_data is empty), so no real correlation matrix can
        be built and the function must fall back to the same simple sum
        assumption calculate_portfolio_var itself already uses.
        """
        spot_risk = {
            "total_var": 3000.0,
            "days": 10,
            "positions": [
                {"currency": "USD", "exposure_base": 500_000.0, "annualised_vol": 0.08,
                 "daily_mean": 0.0001, "var": 1000.0},
                {"currency": "MYR", "exposure_base": 300_000.0, "annualised_vol": 0.10,
                 "daily_mean": -0.00005, "var": 2000.0},
            ],
        }
        _add_covariance_to_spot_risk(spot_risk, market_data={}, confidence=0.95)

        assert spot_risk["total_var_cov"] == spot_risk["total_var"]
        assert spot_risk["diversification_benefit"] == 0.0

    def test_real_covariance_branch_produces_a_diversification_benefit(self):
        """
        With genuine returns data available for both positions, the
        covariance adjusted total must be strictly lower than the naive
        simple sum, since the two currencies are not perfectly
        correlated. This is the diversification benefit the Cash Book
        Risk card's teal strip advertises to the user.

        The individual 'var' and 'total_var' figures fed into spot_risk
        below are deliberately computed from calculate_parametric_var
        itself, using the exact same annualised_vol, daily_mean, and
        exposure_base values given to each position, rather than made up
        numbers. An earlier version of this test used arbitrary,
        internally inconsistent numbers here, which produced a
        meaningless comparison, since total_var_cov and total_var were
        never derived from the same underlying inputs in the first place.
        """
        from var_engine import calculate_parametric_var

        confidence, days = 0.95, 10
        usd_var, _ = calculate_parametric_var(500_000.0, 0.08, 0.0001, confidence, days, "long")
        myr_var, _ = calculate_parametric_var(300_000.0, 0.10, -0.00005, confidence, days, "long")

        market_data = {
            "USD": {"returns": _series(1)},
            "MYR": {"returns": _series(2)},
        }
        spot_risk = {
            "total_var": round(usd_var + myr_var, 2),
            "days": days,
            "positions": [
                {"currency": "USD", "exposure_base": 500_000.0, "annualised_vol": 0.08,
                 "daily_mean": 0.0001, "var": round(usd_var, 2)},
                {"currency": "MYR", "exposure_base": 300_000.0, "annualised_vol": 0.10,
                 "daily_mean": -0.00005, "var": round(myr_var, 2)},
            ],
        }
        _add_covariance_to_spot_risk(spot_risk, market_data=market_data, confidence=confidence)

        assert spot_risk["total_var_cov"] < spot_risk["total_var"]
        assert spot_risk["diversification_benefit"] > 0


# =============================================================================
# recommend_hedges
# =============================================================================

class TestRecommendHedges:
    @pytest.mark.parametrize("confidence", ALL_CONFIDENCE_LEVELS)
    def test_runs_without_raising_and_baseline_matches_consolidated_var(
        self, mock_market_fetch, fixed_today, confidence
    ):
        """
        recommend_hedges independently re derives its own baseline
        Portfolio VaR figure. That figure must always exactly match what
        calculate_consolidated_portfolio_var itself would produce for the
        identical portfolio, at every confidence level, since both are
        meant to be the same number by construction (see
        recommend_hedges's own docstring for this guarantee).
        """
        cash_positions, exposures = _sample_portfolio()

        hedge_result = recommend_hedges(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            confidence=confidence,
            period="1y",
        )

        var_result = calculate_fx_var(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            confidence=confidence,
            period="1y",
            cash_horizon=10,
        )

        assert hedge_result["baseline_var"] == pytest.approx(
            var_result["consolidated_var"]["total_var"], rel=1e-6
        )
        assert len(hedge_result["recommendations"]) > 0
        assert hedge_result["fully_hedged_var"] <= hedge_result["baseline_var"]

    def test_cash_only_portfolio_has_no_hedge_candidates(self, mock_market_fetch, fixed_today):
        """
        Cash holdings are deliberately excluded from hedge recommendation
        candidates (see _identify_hedge_candidates's own docstring: cash
        is a liquid asset already held, not a forward obligation that
        needs hedging). A portfolio with cash positions but no future
        exposures at all must therefore hit the function's documented
        early exit branch: an empty recommendations list, and a fully
        hedged VaR figure exactly equal to the baseline, since there is
        nothing this engine is willing to propose hedging.
        """
        result = recommend_hedges(
            cash_positions=[{"currency": "USD", "balance": 300_000.0}],
            exposures=[],
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
        )

        assert result["recommendations"] == []
        assert result["fully_hedged_var"] == result["baseline_var"]
        assert result["fully_hedged_reduction_pct"] == 0.0


# =============================================================================
# recommend_hedges — filtered pass (V3.8 Option 2)
# =============================================================================
#
# Tests for the iterative filtered pass added in Option 2. These tests are
# deliberately separate from TestRecommendHedges above so it is immediately
# clear which behaviour changed and which was pre-existing.
#
# The core mathematical guarantee of the filtered pass is that every returned
# row has marginal_reduction_abs >= 0. The tests below verify this guarantee
# plus the structural correctness of the comparison block and backward
# compatibility of all pre-existing response keys.

class TestRecommendHedgesFilteredPass:
    """
    Tests for the filtered_recommendations and comparison keys introduced
    in V3.8 Option 2. All existing keys (recommendations, fully_hedged_var,
    baseline_var, etc.) must continue to pass their original tests unchanged,
    since backward compatibility is a hard requirement of this change.
    """

    def test_new_keys_present_in_response(self, mock_market_fetch, fixed_today):
        """
        filtered_recommendations and comparison must exist in every response,
        including normal runs with forward exposures. A future developer
        changing the response structure must not silently drop these keys.
        """
        cash_positions, exposures = _sample_portfolio()
        result = recommend_hedges(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
        )
        assert "filtered_recommendations" in result
        assert "comparison" in result

    def test_new_keys_present_in_early_exit_response(self, mock_market_fetch, fixed_today):
        """
        The early exit path (no forward exposures — cash only) must also
        include the new keys. A future developer adding new early exit
        paths must include these keys in every return statement.
        """
        result = recommend_hedges(
            cash_positions=[{"currency": "USD", "balance": 300_000.0}],
            exposures=[],
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
        )
        assert "filtered_recommendations" in result
        assert "comparison" in result
        assert result["filtered_recommendations"] == []

    def test_filtered_recommendations_all_marginals_nonnegative(
        self, mock_market_fetch, fixed_today
    ):
        """
        The core guarantee of the filtered pass: every row in
        filtered_recommendations must have a non-negative marginal reduction,
        meaning each hedge reduces Portfolio VaR (or at worst leaves it
        unchanged within floating-point tolerance). This is the single most
        important property the filtered pass is designed to guarantee.

        Tolerance of 0.01 SGD accounts for rounding of marginal_reduction_abs
        to 2 decimal places in _run_cumulative_hedge_sequence. A genuine
        counterproductive hedge would have a value like -19,000.00 (orders
        of magnitude larger), not -0.01.
        """
        cash_positions, exposures = _sample_portfolio()
        result = recommend_hedges(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
        )
        for rec in result["filtered_recommendations"]:
            assert rec["marginal_reduction_abs"] >= -0.01, (
                f"Filtered recommendation for {rec['currency']} B{rec['bucket_num']} "
                f"has negative marginal reduction: {rec['marginal_reduction_abs']}"
            )

    def test_filtered_is_subset_of_greedy_by_currency_bucket(
        self, mock_market_fetch, fixed_today
    ):
        """
        Every (currency, bucket_num) pair in filtered_recommendations must
        also appear somewhere in recommendations (the greedy sequence).
        The filtered pass can only remove candidates — it cannot introduce
        new ones or change the candidate pool. Any (currency, bucket) in
        the filtered table that does not appear in the greedy table would
        indicate a logic error in _run_filtered_hedge_pass.
        """
        cash_positions, exposures = _sample_portfolio()
        result = recommend_hedges(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
        )
        greedy_keys   = {
            (r["currency"], r["bucket_num"]) for r in result["recommendations"]
        }
        filtered_keys = {
            (r["currency"], r["bucket_num"]) for r in result["filtered_recommendations"]
        }
        assert filtered_keys.issubset(greedy_keys), (
            f"Filtered candidates not a subset of greedy: "
            f"extra keys {filtered_keys - greedy_keys}"
        )

    def test_comparison_block_has_all_required_keys(self, mock_market_fetch, fixed_today):
        """
        The comparison block must contain exactly the keys both the frontend
        renderHedgeRecommendations function and the engine_runner verification
        expect. A future developer changing the comparison structure must
        update this test to match.
        """
        cash_positions, exposures = _sample_portfolio()
        result = recommend_hedges(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
        )
        comp = result["comparison"]

        assert "greedy"   in comp
        assert "filtered" in comp

        for key in (
            "n_recommendations",
            "n_counterproductive",
            "fully_hedged_var",
            "fully_hedged_reduction_abs",
            "fully_hedged_reduction_pct",
        ):
            assert key in comp["greedy"], (
                f"Missing key '{key}' in comparison['greedy']"
            )

        for key in (
            "n_recommendations",
            "n_iterations",
            "fully_hedged_var",
            "fully_hedged_reduction_abs",
            "fully_hedged_reduction_pct",
            "candidates_removed",
        ):
            assert key in comp["filtered"], (
                f"Missing key '{key}' in comparison['filtered']"
            )

    def test_comparison_counts_are_internally_consistent(
        self, mock_market_fetch, fixed_today
    ):
        """
        The comparison block's counts must be arithmetically consistent
        with the actual recommendation lists:
          - greedy n_recommendations == len(recommendations)
          - filtered n_recommendations == len(filtered_recommendations)
          - filtered n_recommendations == greedy n_recommendations
            minus the number of removed candidates
        """
        cash_positions, exposures = _sample_portfolio()
        result = recommend_hedges(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
        )
        comp = result["comparison"]

        assert comp["greedy"]["n_recommendations"] == len(result["recommendations"])
        assert comp["filtered"]["n_recommendations"] == len(
            result["filtered_recommendations"]
        )
        assert (
            comp["filtered"]["n_recommendations"]
            == comp["greedy"]["n_recommendations"]
               - len(comp["filtered"]["candidates_removed"])
        )

    def test_filtered_fully_hedged_var_nonnegative(self, mock_market_fetch, fixed_today):
        """
        The filtered sequence's final Portfolio VaR must always be >= 0.
        VaR is by construction non-negative (floored at zero in the engine),
        so a negative filtered_fully_hedged_var would indicate a serious
        engine bug.
        """
        cash_positions, exposures = _sample_portfolio()
        result = recommend_hedges(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
        )
        assert result["comparison"]["filtered"]["fully_hedged_var"] >= 0.0

    def test_both_sequences_start_from_same_baseline(self, mock_market_fetch, fixed_today):
        """
        Both the greedy and filtered sequences start from the same unhedged
        portfolio, so the first row's portfolio_var_before in each sequence
        must equal the top-level baseline_var. A discrepancy here would mean
        one of the sequences is using a different starting portfolio, which
        would make their comparison meaningless.
        """
        cash_positions, exposures = _sample_portfolio()
        result = recommend_hedges(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            confidence=0.95,
            period="1y",
        )
        baseline = result["baseline_var"]

        if result["recommendations"]:
            assert result["recommendations"][0]["portfolio_var_before"] == pytest.approx(
                baseline, rel=1e-6
            )
        if result["filtered_recommendations"]:
            assert result["filtered_recommendations"][0][
                "portfolio_var_before"
            ] == pytest.approx(baseline, rel=1e-6)

    @pytest.mark.parametrize("confidence", ALL_CONFIDENCE_LEVELS)
    def test_filtered_pass_runs_at_every_confidence_level(
        self, mock_market_fetch, fixed_today, confidence
    ):
        """
        The filtered pass must run without raising at every confidence level
        the application offers. If the engine ever raises at a non-default
        confidence level, this test will catch it immediately without
        requiring a manual browser test.
        """
        cash_positions, exposures = _sample_portfolio()
        result = recommend_hedges(
            cash_positions=cash_positions,
            exposures=exposures,
            base_ccy="SGD",
            confidence=confidence,
            period="1y",
        )
        assert "filtered_recommendations" in result
        assert "comparison" in result
        # The filtered sequence must still be a subset of greedy at any confidence
        greedy_keys   = {
            (r["currency"], r["bucket_num"]) for r in result["recommendations"]
        }
        filtered_keys = {
            (r["currency"], r["bucket_num"]) for r in result["filtered_recommendations"]
        }
        assert filtered_keys.issubset(greedy_keys)
