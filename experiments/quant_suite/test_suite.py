import numpy as np
import pandas as pd
import pytest

from run import masks, simulate, paired_intervals, labels_for


def fixture_scores():
    calendar = pd.bdate_range("2022-01-03", periods=22)
    index = pd.MultiIndex.from_product([calendar[:16], ["A", "B"]], names=["date", "ticker"])
    scores = pd.DataFrame({"momentum_63": [1., 0.] * 16}, index=index)
    opens = pd.DataFrame({"A": np.arange(100., 122.), "B": 100., "SPY": np.arange(100., 122.)}, index=calendar)
    closes = opens.copy()
    return scores, calendar, opens, closes


def test_daily_wealth_has_correct_fees_and_no_overlapping_holding_periods():
    scores, calendar, opens, closes = fixture_scores()
    returns, wealth, metrics, _, picks = simulate(scores, calendar, opens, closes, 5, 1, 10)
    r = returns.loc[returns.method == "momentum_63"]
    assert len(r) == 4
    assert list(r.exit_date.iloc[:-1]) == list(r.entry_date.iloc[1:])
    expected = 121 / 101 * (.999 / 1.001)**4 - 1
    assert metrics["momentum_63"]["net_total_return"] == pytest.approx(expected)
    assert metrics["SPY_buy_hold"]["net_total_return"] == pytest.approx(121 / 101 * .999 / 1.001 - 1)
    assert all(p["tickers"] == ["A"] for p in picks)
    assert not wealth.duplicated(["date", "method"]).any()


def test_missing_selected_future_price_cannot_reselect_a_different_stock():
    scores, calendar, opens, closes = fixture_scores()
    opens.loc[calendar[6], "A"] = np.nan
    with pytest.raises(ValueError, match="Missing selected"):
        simulate(scores, calendar, opens, closes, 5, 1, 10)


def test_daily_drawdown_includes_between_rebalance_losses():
    scores, calendar, opens, closes = fixture_scores()
    closes.loc[calendar[3], "A"] = 50.
    _, _, metrics, _, _ = simulate(scores, calendar, opens, closes, 5, 1, 0)
    assert metrics["momentum_63"]["daily_max_drawdown"] < -.5


def test_outcome_date_purged_at_validation_and_test_boundaries():
    dates = pd.to_datetime(["2021-06-20", "2021-06-30", "2021-12-20", "2021-12-31", "2022-01-03"])
    exits = pd.to_datetime(["2021-06-28", "2021-07-08", "2021-12-28", "2022-01-10", "2022-01-11"]).to_numpy()
    train, valid, test = masks(dates, exits, 2022, np.ones(5))
    assert list(train) == [True, False, False, False, False]
    assert list(valid) == [False, False, True, False, False]
    assert list(test) == [False, False, False, False, True]


def test_label_computation_does_not_drop_missing_future_rows():
    scores, calendar, opens, _ = fixture_scores()
    opens.loc[calendar[3], "A"] = np.nan
    y, _, _ = labels_for(scores, opens, calendar, 5)
    assert len(y) == len(scores)
    assert np.isnan(y[0])


def test_simultaneous_bootstrap_is_deterministic_and_zero_difference_stays_zero():
    deltas = pd.DataFrame({"zero": np.zeros(40), "gain": np.ones(40) * .01})
    result = paired_intervals(deltas, 72, samples=1000)
    assert result["zero"]["familywise_interval"] == [0., 0.]
    assert result["gain"]["familywise_interval"][0] == pytest.approx(.01)
    assert result == paired_intervals(deltas, 72, samples=1000)
