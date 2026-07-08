"""
tests/conftest.py

Shared pytest fixtures for the FX VaR engine automated test suite.

=== WHY THIS FILE EXISTS ===

pytest automatically discovers a file named exactly "conftest.py" and makes
every fixture defined in it available to every test file in this folder,
without any import needed. This is the standard place to put test setup
that more than one test file needs, so it only has to be written once.

=== WHY THESE TESTS USE FAKE, MADE UP MARKET DATA INSTEAD OF REAL DATA ===

This project's live market data comes from Yahoo Finance via the yfinance
package (see var_engine.py's fetch_pair_returns function). That is exactly
right for the actual running application, since a treasurer needs today's
real volatility and drift figures. It is exactly wrong for an automated
test suite, for three separate reasons:

  1. Real market data changes every single day. A test that asserts
     "the answer should be 12,345.67" would start failing the very next
     day once the underlying volatility shifts, even though nothing in
     the code actually broke. A good automated test should only ever
     fail because of a real code change, never because a market moved.
  2. Automated tests need to run fast and without any external
     dependency, so they can execute in a few seconds inside a GitHub
     Actions runner with no network access guaranteed. A live network
     call to Yahoo Finance is slow, and would make the whole test suite
     fail if Yahoo Finance ever had an outage, rate limited us, or
     changed its response format, none of which has anything to do with
     whether this codebase's own math is correct.
  3. Fixed, known input numbers let a test assert an EXACT expected
     output, which is what actually proves the formula is right. Live
     data only lets you check that a number looks roughly sensible.

The fixtures below solve this by generating a synthetic, completely fixed
set of daily currency returns using a fixed random seed. A fixed seed means
numpy's "random" number generator produces the exact same sequence of
numbers every single time it runs, on any machine, forever. So these tests
are deterministic (always give the same answer) while still looking and
behaving like a real daily return series (mean, volatility, and general
shape all resemble genuine FX data).

engine_runner.py, this project's other verification tool, deliberately
keeps using REAL live market data instead. That is intentional and correct
for its own different purpose, since it is a tool a developer runs by hand
to sanity check today's actual numbers before trusting the web page. See
this repository's README, section "Testing and Continuous Integration",
for the full explanation of how these two tools divide that responsibility.
"""

import datetime as dt

import numpy as np
import pandas as pd
import pytest


# =============================================================================
# FIXED "TODAY" FOR REPRODUCIBLE DATE MATH
# =============================================================================
#
# exposure_engine.py works out how many trading days remain until a future
# settlement date by comparing that date against date.today(). If a test
# used the real, live today's date, the number of trading days between
# "today" and a fixed settlement date such as "2026 12 01" would be a
# different number every single day the test suite happened to run, which
# would silently change which time bucket a test exposure lands in and
# therefore change the expected answer. Freezing "today" to one fixed
# calendar date removes this entire category of flaky, date dependent
# failures.

FIXED_TODAY = dt.date(2026, 7, 6)


class _FrozenDate(dt.date):
    """
    A tiny stand in for Python's built in datetime.date class, whose only
    difference is that calling FrozenDate.today() always returns the same
    fixed calendar date (FIXED_TODAY above) instead of the real, changing
    date the computer's clock reports.

    Subclassing the real date class (rather than replacing it with a
    generic mock object) means every other date related feature keeps
    working normally wherever this stand in is used, for example creating
    a specific date with FrozenDate(2026, 8, 15), comparing two dates with
    <, >, or ==, and so on. Only the meaning of "today" changes.
    """

    @classmethod
    def today(cls):
        return FIXED_TODAY


@pytest.fixture
def fixed_today(monkeypatch):
    """
    Freezes exposure_engine.py's idea of "today" to FIXED_TODAY for the
    duration of one test.

    Any test that calls a function relying on count_trading_days,
    assign_to_bucket, or trading_days_to_date (directly or indirectly,
    for example by calling calculate_fx_var) should request this fixture
    as an argument, so that which time bucket a given settlement date
    lands in never depends on which real world day the test happened to
    run on.

    monkeypatch is a built in pytest fixture that automatically undoes
    this substitution the instant the test finishes, whether the test
    passed, failed, or raised an unexpected error, so one test can never
    accidentally leak a frozen date into a different, later test.

    Returns:
        The fixed date itself (FIXED_TODAY), in case a test wants to
        build settlement dates relative to it, for example
        "fixed_today plus 30 calendar days".
    """
    monkeypatch.setattr("exposure_engine.date", _FrozenDate)
    return FIXED_TODAY


# =============================================================================
# SYNTHETIC CURRENCY RETURN SERIES
# =============================================================================

def make_synthetic_returns(
    daily_mean: float,
    annualised_vol: float,
    n_days: int = 300,
    seed: int = 0,
) -> pd.Series:
    """
    Builds one fully reproducible, synthetic daily percentage return series
    for a single currency pair.

    This is the building block every fixture below uses to fake what
    var_engine.fetch_pair_returns would normally return after a real call
    to Yahoo Finance, without ever touching the network.

    Args:
        daily_mean:     The desired average daily return (for example
                        0.0001 for a currency drifting slightly upward
                        against the base currency).
        annualised_vol: The desired annualised volatility (for example 0.08
                        for an 8 percent per year typical G10 pair). This
                        is converted internally to a daily volatility the
                        same way var_engine.py itself does, dividing by
                        the square root of 252 trading days per year, so
                        that a caller can specify the same annualised
                        figure they would see printed anywhere else in
                        this codebase.
        n_days:         How many trading days of history to generate.
                        300 comfortably exceeds every minimum data length
                        check in this codebase (var_engine.py requires at
                        least 30 points, build_correlation_matrix requires
                        at least 30 aligned points).
        seed:           The random seed. Two calls with the SAME seed
                        always produce the exact same series. Two calls
                        with DIFFERENT seeds produce different, independent
                        series, which matters when a test needs two
                        currencies that are not perfectly correlated with
                        each other.

    Returns:
        A pandas Series of daily percentage returns, indexed by business
        day date, in exactly the shape var_engine.py's own functions
        already expect (see fetch_pair_returns's own return value).
    """
    daily_vol = annualised_vol / np.sqrt(252)
    dates = pd.bdate_range("2025-01-01", periods=n_days)
    rng = np.random.default_rng(seed)
    values = rng.normal(loc=daily_mean, scale=daily_vol, size=n_days)
    return pd.Series(values, index=dates)


@pytest.fixture
def synthetic_market_data() -> dict:
    """
    A fixed, hand picked dict of market data for two currencies (USD and
    MYR, both quoted against an SGD base currency), matching the exact
    shape that exposure_engine.fetch_market_data_batch() returns after a
    real batch fetch from Yahoo Finance.

    USD is given a small positive drift (a currency slightly appreciating
    against SGD on average) and MYR a small negative drift (slightly
    depreciating), so that tests exercising both a long and a short
    position, or both directions of drift, have realistic material to
    work with, without needing a live network call.

    Any test needing more currencies than these two can either extend
    this fixture or build a smaller ad hoc dict inline. This fixture is
    meant to cover the common case, not every possible scenario.
    """
    usd_returns = make_synthetic_returns(daily_mean=0.0001, annualised_vol=0.08, seed=1)
    myr_returns = make_synthetic_returns(daily_mean=-0.00005, annualised_vol=0.10, seed=2)

    return {
        "USD": {
            "ann_vol": 0.08,
            "daily_mean": 0.0001,
            "returns": usd_returns,
            "spot_rate": 1.35,
            "used_cross_rate": False,
            "error": None,
        },
        "MYR": {
            "ann_vol": 0.10,
            "daily_mean": -0.00005,
            "returns": myr_returns,
            "spot_rate": 0.29,
            "used_cross_rate": False,
            "error": None,
        },
    }


@pytest.fixture
def mock_market_fetch(monkeypatch, synthetic_market_data):
    """
    Replaces every network dependent market data function this codebase
    uses with a version that returns the fixed synthetic_market_data
    fixture above instead of making a real call to Yahoo Finance.

    Two separate functions need replacing, not just one, because
    exposure_engine.py fetches market data through two different paths
    for historical reasons documented in exposure_engine.py's own module
    docstring:

      1. exposure_engine.fetch_market_data_batch: used by the newer, V2
         and later code (bucketed risk, consolidated VaR, cumulative
         period VaR, hedge recommendations).
      2. var_engine.fetch_pair_returns: called directly, per position,
         by the older V1 calculate_portfolio_var function that still
         powers the standalone Cash Book Risk card (Section 1). This
         path does not go through the batch cache at all.

    A test that only exercises the newer code paths technically only
    needs the first patch, but patching both unconditionally here is
    simpler and safer than asking every single test to remember which
    of the two paths it happens to touch.

    Any currency requested that is not one of the two currencies defined
    in synthetic_market_data (USD, MYR) will raise a clear KeyError
    naming the missing currency, rather than silently returning nothing,
    so a test with a typo in a currency code fails loudly and
    immediately instead of producing a confusing downstream failure.
    """

    def fake_fetch_market_data_batch(currencies, base_ccy, period="1y"):
        # Only return entries for currencies actually asked for, mirroring
        # the real function's own deduplication and base currency exclusion
        # behaviour closely enough for test purposes.
        wanted = {c.upper().strip() for c in currencies if c.upper().strip() != base_ccy.upper()}
        result = {}
        for ccy in wanted:
            if ccy not in synthetic_market_data:
                raise KeyError(
                    f"No synthetic market data defined for '{ccy}'. "
                    f"Add it to the synthetic_market_data fixture in "
                    f"tests/conftest.py, or use only USD/MYR in this test."
                )
            result[ccy] = synthetic_market_data[ccy]
        return result

    def fake_fetch_pair_returns(foreign_ccy, base_ccy, period="1y"):
        if foreign_ccy not in synthetic_market_data:
            raise KeyError(
                f"No synthetic market data defined for '{foreign_ccy}'. "
                f"Add it to the synthetic_market_data fixture in "
                f"tests/conftest.py, or use only USD/MYR in this test."
            )
        md = synthetic_market_data[foreign_ccy]
        return (
            md["ann_vol"],
            md["daily_mean"],
            md["returns"],
            md["spot_rate"],
            md["used_cross_rate"],
        )

    monkeypatch.setattr(
        "exposure_engine.fetch_market_data_batch", fake_fetch_market_data_batch
    )
    monkeypatch.setattr("var_engine.fetch_pair_returns", fake_fetch_pair_returns)
