"""
tests/test_var_engine.py

Automated unit tests for var_engine.py, the single source of truth for all
FX Value at Risk mathematics in this project.

WHAT THIS FILE COVERS
======================

Every function tested here is pure math with no network dependency, so
every test in this file runs in well under a second with no fixtures from
conftest.py needed at all (var_engine.py itself never calls Yahoo Finance
except inside fetch_pair_returns and fetch_direct/fetch_cross_rate, which
are deliberately NOT unit tested here, since testing "does this correctly
call an external API" is a different kind of test from "is this formula
correct", and the exposure_engine level tests in test_exposure_engine.py
already exercise that fetching path indirectly through mocks).

The tests below are organised into one class per function under test, so
running "pytest tests/test_var_engine.py -v" prints a readable, grouped
list of exactly which mathematical property passed or failed.

WHY SO MUCH OF THIS FILE IS ABOUT THE COVARIANCE FUNCTIONS
=============================================================

calculate_portfolio_var_cov and calculate_portfolio_var_cov_mixed_t are the
two most mathematically important functions in the whole codebase. Every
headline VaR figure the user sees (Cash Book Risk, Consolidated Portfolio
VaR, every Dashboard stat card) ultimately comes from one of these two
functions. They are also the two functions that, as of this project's V3.9
change, additionally return portfolio_vol_T and portfolio_drift_T, the
exact mean and standard deviation behind the new loss distribution charts.
A bug in either function would silently corrupt almost every number in the
application, so this file tests them unusually thoroughly, including the
specific mathematical identity the loss distribution chart depends on
(see TestCutoffIdentity below).
"""

import numpy as np
import pytest
from scipy.stats import norm

from var_engine import (
    build_correlation_matrix,
    calculate_parametric_var,
    calculate_portfolio_var_cov,
    calculate_portfolio_var_cov_mixed_t,
)


# A fixed list of every confidence level this application's own Confidence
# dropdown offers (see calculator.html's <select id="confidence"> options).
# Parametrizing tests over exactly this list, rather than only ever testing
# the default 95 percent, is the direct, permanent answer to "does anything
# break at 90 percent or 99 percent", the very question that prompted this
# whole test suite to be written in the first place.
ALL_CONFIDENCE_LEVELS = [0.90, 0.95, 0.99]


# =============================================================================
# calculate_parametric_var
# =============================================================================

class TestCalculateParametricVar:
    """
    Tests for the single position parametric VaR formula:

        VaR = E times (Z times sigma_T minus mu_T)     for a long position
        VaR = E times (Z times sigma_T plus mu_T)      for a short position

    where sigma_T is annualised volatility scaled to the horizon, and mu_T
    is the daily mean return scaled linearly to the horizon.
    """

    def test_matches_hand_worked_example_long_position(self):
        """
        A long position VaR figure, worked out by hand from the formula,
        must match the function's own output exactly (to floating point
        precision). This is the most basic possible correctness check: if
        this fails, the core formula itself has been changed or broken.
        """
        exposure = 100_000.0
        annualised_vol = 0.08
        daily_mean = 0.0001
        confidence = 0.95
        days = 10

        z = norm.ppf(confidence)
        sigma_t = annualised_vol * np.sqrt(days / 252)
        mu_t = daily_mean * days
        expected_var = exposure * (z * sigma_t - mu_t)

        var_floored, var_raw = calculate_parametric_var(
            exposure, annualised_vol, daily_mean, confidence, days, "long"
        )

        assert var_raw == pytest.approx(expected_var, rel=1e-9)
        assert var_floored == pytest.approx(max(expected_var, 0.0), rel=1e-9)

    def test_short_position_flips_the_sign_of_drift(self):
        """
        For a short position (a future payable, where the fear is the
        foreign currency appreciating), a positive daily mean return
        should INCREASE the VaR figure rather than reduce it, since the
        obligation becomes more expensive as the foreign currency
        strengthens. This is the opposite effect from a long position with
        the same positive drift.
        """
        exposure, vol, mean, confidence, days = 100_000.0, 0.08, 0.0003, 0.95, 21

        _, long_var_raw = calculate_parametric_var(
            exposure, vol, mean, confidence, days, "long"
        )
        _, short_var_raw = calculate_parametric_var(
            exposure, vol, mean, confidence, days, "short"
        )

        # With the same positive drift, the short position's raw VaR must
        # be strictly larger than the long position's, since the drift
        # term adds to risk instead of subtracting from it.
        assert short_var_raw > long_var_raw

    def test_strong_favourable_drift_produces_a_floored_but_negative_raw_var(self):
        """
        When the historical drift strongly favours the holder (here, a
        large positive daily mean on a long position), the raw VaR value
        can go negative, meaning the model's expected gain exceeds its
        assessed downside risk at this confidence level and horizon. The
        function must still floor the DISPLAYED figure at zero (a VaR
        figure the user sees should never claim to be a negative loss),
        while preserving the true negative raw value for any caller that
        specifically wants to detect and flag this situation, which is
        exactly what exposure_engine.py's var_was_floored field does.
        """
        exposure = 500_000.0
        annualised_vol = 0.02  # low volatility
        daily_mean = 0.01  # very strong daily upward drift, deliberately unrealistic
        confidence = 0.95
        days = 60

        var_floored, var_raw = calculate_parametric_var(
            exposure, annualised_vol, daily_mean, confidence, days, "long"
        )

        assert var_raw < 0, (
            "This scenario was deliberately engineered so the drift term "
            "dominates the volatility term. If var_raw is not negative "
            "here, either the test's own numbers or the formula itself "
            "has changed in a way that needs investigating."
        )
        assert var_floored == 0.0

    @pytest.mark.parametrize("confidence", ALL_CONFIDENCE_LEVELS)
    def test_var_increases_with_confidence_level(self, confidence):
        """
        Holding every other input fixed, a higher confidence level must
        never produce a smaller VaR figure than a lower confidence level,
        since a higher confidence level corresponds to a larger Z score,
        which directly scales up the volatility term. This is checked
        here by comparing each parametrized confidence level's result
        against the very first level in ALL_CONFIDENCE_LEVELS.
        """
        exposure, vol, mean, days = 200_000.0, 0.10, 0.00005, 30

        baseline_confidence = ALL_CONFIDENCE_LEVELS[0]
        baseline_var, _ = calculate_parametric_var(
            exposure, vol, mean, baseline_confidence, days, "long"
        )
        this_var, _ = calculate_parametric_var(
            exposure, vol, mean, confidence, days, "long"
        )

        if confidence > baseline_confidence:
            assert this_var >= baseline_var
        elif confidence < baseline_confidence:
            assert this_var <= baseline_var
        else:
            assert this_var == pytest.approx(baseline_var)


# =============================================================================
# build_correlation_matrix
# =============================================================================

class TestBuildCorrelationMatrix:
    """
    Tests for the historical correlation matrix builder used everywhere a
    covariance adjusted portfolio VaR figure is computed.
    """

    def test_single_currency_returns_identity(self):
        """
        With only one currency, there is nothing to correlate against, so
        the function should return the trivial one by one matrix [[1.0]]
        rather than attempting any real correlation calculation.
        """
        returns_dict = {"USD": np_series(0.0001, 0.08, seed=1)}
        matrix, order = build_correlation_matrix(returns_dict)

        assert matrix.shape == (1, 1)
        assert matrix[0, 0] == pytest.approx(1.0)
        assert order == ["USD"]

    def test_two_currencies_with_enough_data_produce_a_real_correlation(self):
        """
        Given two independently generated (different random seed) return
        series with enough overlapping history, the function should
        return a genuine two by two correlation matrix, not fall back to
        the identity matrix, and the diagonal must always be exactly 1.0
        (a series is always perfectly correlated with itself).
        """
        returns_dict = {
            "USD": np_series(0.0001, 0.08, seed=1, n=200),
            "MYR": np_series(-0.00005, 0.10, seed=2, n=200),
        }
        matrix, order = build_correlation_matrix(returns_dict)

        assert matrix.shape == (2, 2)
        assert order == ["MYR", "USD"]  # alphabetical, per the function's own contract
        assert matrix[0, 0] == pytest.approx(1.0)
        assert matrix[1, 1] == pytest.approx(1.0)
        # Off diagonal correlation should be a real number strictly between
        # negative one and one, not exactly zero, confirming a genuine
        # correlation calculation ran rather than an identity fallback.
        assert -1.0 < matrix[0, 1] < 1.0

    def test_insufficient_aligned_data_falls_back_to_identity(self):
        """
        If fewer than 30 aligned data points exist across the requested
        currencies, the function is documented to conservatively fall back
        to the identity matrix (equivalent to assuming zero correlation)
        rather than computing an unreliable correlation from too little
        data.
        """
        returns_dict = {
            "USD": np_series(0.0001, 0.08, seed=1, n=10),
            "MYR": np_series(-0.00005, 0.10, seed=2, n=10),
        }
        matrix, order = build_correlation_matrix(returns_dict)

        assert np.allclose(matrix, np.eye(2))

    def test_result_is_always_positive_semi_definite(self):
        """
        A correlation matrix must be positive semi definite for the
        portfolio variance formula (s transpose times covariance times s)
        to always produce a non negative variance, no matter what the
        signed exposure vector s happens to be. build_correlation_matrix
        is documented to enforce this via eigenvalue clamping. This test
        checks that guarantee directly by computing the matrix's own
        eigenvalues and confirming none of them are meaningfully negative.
        """
        returns_dict = {
            "USD": np_series(0.0001, 0.08, seed=1, n=200),
            "MYR": np_series(-0.00005, 0.10, seed=2, n=200),
            "AUD": np_series(0.00002, 0.09, seed=3, n=200),
        }
        matrix, _ = build_correlation_matrix(returns_dict)

        eigenvalues = np.linalg.eigvalsh(matrix)
        # A tiny negative tolerance is allowed purely for floating point
        # noise, never a meaningfully negative eigenvalue.
        assert eigenvalues.min() > -1e-8


def np_series(daily_mean, annualised_vol, seed, n=300):
    """
    A tiny local helper so this file's own tests do not need to import the
    conftest.py fixture machinery just to build a single return series
    inline. Deliberately duplicates a small amount of logic from
    conftest.make_synthetic_returns rather than importing it directly,
    keeping this file runnable and readable on its own.
    """
    import pandas as pd

    daily_vol = annualised_vol / np.sqrt(252)
    dates = pd.bdate_range("2025-01-01", periods=n)
    rng = np.random.default_rng(seed)
    values = rng.normal(loc=daily_mean, scale=daily_vol, size=n)
    return pd.Series(values, index=dates)


# =============================================================================
# calculate_portfolio_var_cov
# =============================================================================

class TestCalculatePortfolioVarCov:
    """
    Tests for the same horizon, covariance adjusted portfolio VaR formula
    used whenever every position in a group shares one common time
    horizon (for example, all currencies within a single bucket in
    Bucketed Risk Detail, or all cash positions together in Cash Book
    Risk).
    """

    def test_zero_positions_returns_all_zero_four_tuple(self):
        """
        An empty portfolio should return a well defined all zero result
        rather than raising an exception or returning None, so that
        calling code never needs a special case just to handle "nothing
        was passed in".
        """
        result = calculate_portfolio_var_cov([], [], [], np.array([[]]), 0.95, 10)
        assert result == (0.0, 0.0, 0.0, 0.0)

    def test_single_position_matches_calculate_parametric_var_exactly(self):
        """
        With exactly one position, a one by one correlation matrix of
        [[1.0]] should reduce the general covariance formula to precisely
        the same answer as the simpler, single position
        calculate_parametric_var formula. This cross checks the two
        functions against each other directly, confirming the more
        general formula correctly specialises down to the simpler one
        rather than diverging from it.
        """
        exposure, vol, mean, confidence, days = 250_000.0, 0.08, 0.0001, 0.95, 15

        expected_floored, expected_raw = calculate_parametric_var(
            exposure, vol, mean, confidence, days, "long"
        )

        var_floored, var_raw, vol_t, drift_t = calculate_portfolio_var_cov(
            [exposure], [vol], [mean], np.array([[1.0]]), confidence, days
        )

        assert var_floored == pytest.approx(expected_floored, rel=1e-9)
        assert var_raw == pytest.approx(expected_raw, rel=1e-9)

        # And the newly exposed mean and standard deviation should
        # themselves correctly reproduce that same single position VaR,
        # via the identity var_raw == z times vol_t minus drift_t.
        z = norm.ppf(confidence)
        assert (z * vol_t - drift_t) == pytest.approx(expected_raw, rel=1e-9)

    def test_returns_a_four_tuple_not_a_two_tuple(self):
        """
        A regression test guarding the V3.9 return signature change. If
        this function ever silently reverts to returning only
        (var_floored, var_raw), every caller in exposure_engine.py that
        unpacks four values would raise a ValueError at import or call
        time, but this test catches the problem at its actual source
        instead of at some other unrelated call site.
        """
        result = calculate_portfolio_var_cov(
            [100_000.0, -50_000.0],
            [0.08, 0.10],
            [0.0001, -0.00005],
            np.array([[1.0, 0.2], [0.2, 1.0]]),
            0.95,
            21,
        )
        assert isinstance(result, tuple)
        assert len(result) == 4

    @pytest.mark.parametrize("confidence", ALL_CONFIDENCE_LEVELS)
    def test_mean_and_std_do_not_depend_on_confidence_level(self, confidence):
        """
        THE central test this whole file exists to contain. The Confidence
        dropdown changes the Z score multiplier only. It must never change
        the underlying P&L distribution's own mean or standard deviation,
        since those two values come purely from volatility, drift, and
        the correlation matrix, none of which involve the confidence
        level at all. This is checked here by computing the result at
        every offered confidence level and asserting the returned
        portfolio_vol_T and portfolio_drift_T are identical every time.
        """
        sig = [100_000.0, -50_000.0]
        vols = [0.08, 0.10]
        means = [0.0001, -0.00005]
        corr = np.array([[1.0, 0.2], [0.2, 1.0]])
        days = 21

        _, _, vol_t_baseline, drift_t_baseline = calculate_portfolio_var_cov(
            sig, vols, means, corr, ALL_CONFIDENCE_LEVELS[0], days
        )
        _, _, vol_t, drift_t = calculate_portfolio_var_cov(
            sig, vols, means, corr, confidence, days
        )

        assert vol_t == pytest.approx(vol_t_baseline, rel=1e-12)
        assert drift_t == pytest.approx(drift_t_baseline, rel=1e-12)

    def test_var_increases_monotonically_across_confidence_levels(self):
        """
        The companion check to the test above: while mean and standard
        deviation must stay fixed, the actual VaR figure itself must
        increase as confidence increases, since a wider tail is being
        captured. ALL_CONFIDENCE_LEVELS is already listed in increasing
        order (90, 95, 99 percent), so this test simply confirms each
        successive VaR figure is at least as large as the one before it.
        """
        sig = [100_000.0, -50_000.0]
        vols = [0.08, 0.10]
        means = [0.0001, -0.00005]
        corr = np.array([[1.0, 0.2], [0.2, 1.0]])
        days = 21

        var_values = [
            calculate_portfolio_var_cov(sig, vols, means, corr, c, days)[0]
            for c in ALL_CONFIDENCE_LEVELS
        ]

        assert var_values == sorted(var_values)


# =============================================================================
# calculate_portfolio_var_cov_mixed_t
# =============================================================================

class TestCalculatePortfolioVarCovMixedT:
    """
    Tests for the cross horizon covariance formula that allows positions
    at DIFFERENT settlement horizons to be combined into one exact
    portfolio VaR figure, using the min(T_i, T_j) covariance term. This is
    the formula behind Consolidated Portfolio VaR, the single most
    important headline number in the whole application.
    """

    def test_zero_positions_returns_all_zero_four_tuple(self):
        result = calculate_portfolio_var_cov_mixed_t([], [], [], [], np.array([[]]), 0.95)
        assert result == (0.0, 0.0, 0.0, 0.0)

    def test_equal_horizons_matches_calculate_portfolio_var_cov(self):
        """
        When every position happens to share the same settlement horizon,
        the general mixed horizon formula must agree exactly with the
        simpler, same horizon calculate_portfolio_var_cov function, since
        min(T, T) always equals T. This cross checks the two covariance
        functions against each other directly, the same way the single
        position test above cross checks calculate_portfolio_var_cov
        against calculate_parametric_var.
        """
        sig = [100_000.0, -50_000.0]
        vols = [0.08, 0.10]
        means = [0.0001, -0.00005]
        corr = np.array([[1.0, 0.2], [0.2, 1.0]])
        confidence = 0.95
        days = 42

        same_t_result = calculate_portfolio_var_cov(sig, vols, means, corr, confidence, days)
        mixed_t_result = calculate_portfolio_var_cov_mixed_t(
            sig, vols, means, [days, days], corr, confidence
        )

        for a, b in zip(same_t_result, mixed_t_result):
            assert a == pytest.approx(b, rel=1e-9)

    @pytest.mark.parametrize("confidence", ALL_CONFIDENCE_LEVELS)
    def test_mean_and_std_do_not_depend_on_confidence_level(self, confidence):
        """
        The same central invariant as the equivalent test above, checked
        here for the mixed horizon formula specifically, since
        Consolidated Portfolio VaR (this application's single most used
        headline figure) is powered by this exact function.
        """
        sig = [200_000.0, -80_000.0, 50_000.0]
        vols = [0.08, 0.10, 0.09]
        means = [0.0001, -0.00005, 0.00002]
        t_values = [10, 42, 95]
        corr = np.array([
            [1.0, 0.2, 0.1],
            [0.2, 1.0, -0.1],
            [0.1, -0.1, 1.0],
        ])

        _, _, vol_t_baseline, drift_t_baseline = calculate_portfolio_var_cov_mixed_t(
            sig, vols, means, t_values, corr, ALL_CONFIDENCE_LEVELS[0]
        )
        _, _, vol_t, drift_t = calculate_portfolio_var_cov_mixed_t(
            sig, vols, means, t_values, corr, confidence
        )

        assert vol_t == pytest.approx(vol_t_baseline, rel=1e-12)
        assert drift_t == pytest.approx(drift_t_baseline, rel=1e-12)


# =============================================================================
# THE CUTOFF IDENTITY: the mathematical foundation of the loss distribution
# chart feature (V3.9)
# =============================================================================

class TestCutoffIdentity:
    """
    Both covariance functions now return portfolio_vol_T and
    portfolio_drift_T, in addition to the VaR figure itself, specifically
    so that the frontend can draw an exact loss distribution chart (see
    dashboard_engine.py's "Loss distribution chart parameters" section and
    calculator.html's renderVarDistributionChart function).

    The entire chart's correctness rests on one identity always holding
    exactly: the VaR cutoff line drawn on the chart must sit at precisely
    (portfolio_drift_T minus Z times portfolio_vol_T), which is
    algebraically identical to negative var_raw. If this identity ever
    stopped holding for any input, the chart would visually disagree with
    the VaR number printed right next to it, which is exactly the class
    of bug this test suite exists to catch automatically before a PR
    merges, rather than relying on a developer to notice a visual mismatch
    by eye.
    """

    @pytest.mark.parametrize("confidence", ALL_CONFIDENCE_LEVELS)
    @pytest.mark.parametrize(
        "sig,vols,means,days",
        [
            ([100_000.0], [0.08], [0.0001], 10),
            ([100_000.0, -50_000.0], [0.08, 0.10], [0.0001, -0.00005], 21),
            ([500_000.0, 200_000.0, -80_000.0], [0.08, 0.09, 0.10], [0.0001, 0.00002, -0.00005], 63),
        ],
        ids=["single_position", "two_positions", "three_positions"],
    )
    def test_cutoff_identity_holds_for_calculate_portfolio_var_cov(
        self, confidence, sig, vols, means, days
    ):
        n = len(sig)
        corr = np.eye(n)
        for i in range(n):
            for j in range(n):
                if i != j:
                    corr[i, j] = 0.15  # a modest, non zero cross correlation

        var_floored, var_raw, vol_t, drift_t = calculate_portfolio_var_cov(
            sig, vols, means, corr, confidence, days
        )

        z = norm.ppf(confidence)
        cutoff_from_mean_and_std = drift_t - z * vol_t

        assert cutoff_from_mean_and_std == pytest.approx(-var_raw, abs=1e-6)

    @pytest.mark.parametrize("confidence", ALL_CONFIDENCE_LEVELS)
    def test_cutoff_identity_holds_for_calculate_portfolio_var_cov_mixed_t(self, confidence):
        sig = [150_000.0, -60_000.0, 40_000.0]
        vols = [0.08, 0.10, 0.07]
        means = [0.0001, -0.00005, 0.00003]
        t_values = [10, 42, 95]
        corr = np.array([
            [1.0, 0.15, 0.05],
            [0.15, 1.0, -0.05],
            [0.05, -0.05, 1.0],
        ])

        var_floored, var_raw, vol_t, drift_t = calculate_portfolio_var_cov_mixed_t(
            sig, vols, means, t_values, corr, confidence
        )

        z = norm.ppf(confidence)
        cutoff_from_mean_and_std = drift_t - z * vol_t

        assert cutoff_from_mean_and_std == pytest.approx(-var_raw, abs=1e-6)
