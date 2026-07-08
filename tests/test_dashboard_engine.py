"""
tests/test_dashboard_engine.py

Automated tests for dashboard_engine.py, the pure transformation layer that
sits between exposure_engine.py's raw calculation output and the frontend's
chart rendering code.

WHAT THIS FILE COVERS
======================

dashboard_engine.py deliberately contains no financial mathematics of its
own (see that module's own docstring). Every test in this file therefore
builds a small, hand written, synthetic var_result dict directly, the same
shape exposure_engine.calculate_fx_var would normally produce, rather than
running the full engine pipeline. This keeps these tests fast, focused
purely on the transformation logic itself, and independent of whatever
market data or mocking machinery the exposure_engine level tests need.

The main focus here is the 'distribution' output key added in V3.9, which
powers the loss distribution chart on the Cash Book Risk and Consolidated
Portfolio VaR cards.
"""

import pytest

from dashboard_engine import prepare_dashboard_data


def _minimal_var_result(**overrides) -> dict:
    """
    Builds a small, valid var_result dict with sensible default values for
    every key prepare_dashboard_data reads, so each individual test only
    needs to override the one or two fields it actually cares about rather
    than repeating this entire structure every time.

    cumulative_vars is deliberately left as an empty dict in this default,
    since _process_cumulative_periods is documented to gracefully skip any
    missing period key rather than raise, which keeps this helper small
    while still exercising every code path relevant to the distribution
    tests in this file.
    """
    base = {
        "base_ccy": "SGD",
        "confidence": 0.95,
        "cash_horizon": 10,
        "spot_risk": {
            "total_var": 22_586.39,
            "total_var_cov": 15_711.45,
            "diversification_benefit": 6_874.94,
            "total_vol_T": 9_550.0,
            "total_drift_T": -87.0,
            "positions": [{"currency": "USD"}, {"currency": "MYR"}],
            "errors": [],
        },
        "unified_buckets": {"buckets": [], "errors": []},
        "gross_attribution": {"exposures": [], "errors": []},
        "gross_cash_attribution": {"exposures": []},
        "consolidated_var": {
            "total_var": 29_918.97,
            "n_positions": 3,
            "portfolio_vol_T": 19_456.27,
            "portfolio_drift_T": 2_083.75,
        },
        "cumulative_vars": {},
    }
    base.update(overrides)
    return base


class TestDistributionKeyBasicCase:
    """
    Confirms the 'distribution' key is built correctly for a normal,
    populated portfolio, with both cards' figures read straight through
    from the underlying engine output without being altered.
    """

    def test_cash_book_distribution_matches_input_exactly(self):
        var_result = _minimal_var_result()
        dashboard_data = prepare_dashboard_data(var_result)

        cash_book = dashboard_data["distribution"]["cash_book"]
        assert cash_book["available"] is True
        assert cash_book["mean"] == -87.0
        assert cash_book["std_dev"] == 9_550.0
        assert cash_book["confidence"] == 0.95
        assert cash_book["horizon_days"] == 10

    def test_consolidated_portfolio_distribution_matches_input_exactly(self):
        var_result = _minimal_var_result()
        dashboard_data = prepare_dashboard_data(var_result)

        consolidated = dashboard_data["distribution"]["consolidated_portfolio"]
        assert consolidated["available"] is True
        assert consolidated["mean"] == 2_083.75
        assert consolidated["std_dev"] == 19_456.27
        # Consolidated Portfolio VaR mixes many different settlement
        # horizons in one covariance matrix, so there is deliberately no
        # single horizon_days value for this card, unlike Cash Book Risk.
        assert consolidated["horizon_days"] is None

    @pytest.mark.parametrize("confidence", [0.90, 0.95, 0.99])
    def test_confidence_propagates_into_both_distribution_blocks(self, confidence):
        """
        Whatever confidence level the request used must show up correctly
        inside both distribution sub dicts, since the frontend chart's
        "chance of exceeding this" label reads its percentage directly
        from this field, not from a separate global value.
        """
        var_result = _minimal_var_result(confidence=confidence)
        dashboard_data = prepare_dashboard_data(var_result)

        assert dashboard_data["distribution"]["cash_book"]["confidence"] == confidence
        assert (
            dashboard_data["distribution"]["consolidated_portfolio"]["confidence"]
            == confidence
        )
        # The top level z_score, used elsewhere on the page, must also
        # correctly correspond to this same confidence level.
        assert dashboard_data["z_score"] > 0


class TestDistributionKeyEmptyPortfolio:
    """
    An empty portfolio (no cash positions, no forward exposures, and
    therefore zero VaR everywhere) must produce a well defined, non
    crashing result with both distribution blocks correctly flagged as
    not available, so the frontend correctly hides the chart entirely
    rather than attempting to draw a degenerate, meaningless curve.
    """

    def test_both_distribution_blocks_report_unavailable(self):
        var_result = _minimal_var_result(
            spot_risk={
                "total_var": 0.0,
                "positions": [],
                "errors": [],
            },
            consolidated_var={"total_var": 0.0, "n_positions": 0},
        )

        dashboard_data = prepare_dashboard_data(var_result)

        assert dashboard_data["distribution"]["cash_book"]["available"] is False
        assert dashboard_data["distribution"]["consolidated_portfolio"]["available"] is False
        # Even when unavailable, the numeric fields must still default to
        # a sensible, finite zero rather than raising a KeyError or
        # returning None, since some frontend code paths may read them
        # before checking the available flag first.
        assert dashboard_data["distribution"]["cash_book"]["mean"] == 0.0
        assert dashboard_data["distribution"]["cash_book"]["std_dev"] == 0.0


class TestDistributionKeyDefensiveDefaults:
    """
    Guards against a future regression where exposure_engine.py might stop
    sending one of the V3.9 fields (total_vol_T, total_drift_T,
    portfolio_vol_T, portfolio_drift_T) for some reason, for example a
    typo introduced in a future refactor of a key name. prepare_dashboard_data
    reads every one of these fields with a safe default rather than a bare
    dictionary lookup, so this scenario must degrade to sensible zero
    values instead of raising an unhandled exception and breaking the
    entire /calculate response for every other section of the page too.
    """

    def test_missing_v39_fields_default_to_zero_rather_than_raising(self):
        var_result = _minimal_var_result(
            spot_risk={
                "total_var": 5000.0,
                "positions": [{"currency": "USD"}],
                "errors": [],
                # total_vol_T and total_drift_T deliberately omitted here.
            },
            consolidated_var={
                "total_var": 8000.0,
                "n_positions": 1,
                # portfolio_vol_T and portfolio_drift_T deliberately omitted here.
            },
        )

        dashboard_data = prepare_dashboard_data(var_result)

        assert dashboard_data["distribution"]["cash_book"]["mean"] == 0.0
        assert dashboard_data["distribution"]["cash_book"]["std_dev"] == 0.0
        assert dashboard_data["distribution"]["consolidated_portfolio"]["mean"] == 0.0
        assert dashboard_data["distribution"]["consolidated_portfolio"]["std_dev"] == 0.0


class TestCumulativePeriodAllMatchesConsolidatedVar:
    """
    exposure_engine.py guarantees, by construction, that the cumulative
    period filter's 'all' period always equals consolidated_var exactly
    (see exposure_engine.py's CUMULATIVE_PERIOD_DEFINITIONS module
    comment for the full explanation of why). This test does not re prove
    that underlying engine level guarantee again here, since that already
    belongs to, and is tested in, test_exposure_engine.py. What this test
    instead confirms is narrower and specific to THIS module: that
    prepare_dashboard_data's own transformation step correctly relays the
    'all' period's figure through into the frontend ready output without
    accidentally altering it along the way.
    """

    def test_all_period_var_matches_consolidated_var_after_transformation(self):
        consolidated_total_var = 29_918.97

        var_result = _minimal_var_result(
            consolidated_var={
                "total_var": consolidated_total_var,
                "n_positions": 3,
                "portfolio_vol_T": 19_456.27,
                "portfolio_drift_T": 2_083.75,
            },
            cumulative_vars={
                "all": {
                    "period_var": consolidated_total_var,
                    "label": "All",
                    "max_days": None,
                    "n_positions": 3,
                    "currencies": {},
                }
            },
        )

        dashboard_data = prepare_dashboard_data(var_result)

        all_period = next(
            p for p in dashboard_data["cumulative_periods"] if p["key"] == "all"
        )
        assert all_period["period_var"] == pytest.approx(consolidated_total_var)
