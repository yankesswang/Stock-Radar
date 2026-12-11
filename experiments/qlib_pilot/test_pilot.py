"""Checks for temporal leakage and execution accounting in the pilot."""
import numpy as np
import pandas as pd
import pytest

from pilot import forward_labels, split_masks, evaluate, dump_provider


def test_labels_use_next_open_and_reject_missing_sessions():
    dates = pd.bdate_range("2020-01-01", periods=12)
    frame = pd.DataFrame({"Open": np.arange(10., 22.)}, index=dates)
    labels = forward_labels(frame, dates, 5)
    assert labels.iloc[0].label == pytest.approx(16 / 11 - 1)
    assert labels.iloc[0].exit_date == dates[6]
    frame.loc[dates[3], "Open"] = np.nan
    assert np.isnan(forward_labels(frame, dates, 5).iloc[0].label)


def test_purge_uses_outcome_date_not_just_signal_date():
    dates = pd.to_datetime(["2021-06-20", "2021-06-30", "2021-12-20", "2021-12-31", "2022-01-03"])
    panel = pd.DataFrame({"exit_date": pd.to_datetime([
        "2021-06-28", "2021-07-08", "2021-12-28", "2022-01-10", "2022-01-11"
    ])}, index=pd.MultiIndex.from_arrays([dates, ["A"] * 5], names=["date", "ticker"]))
    train, valid, test = split_masks(panel, 2022)
    assert list(train) == [True, False, False, False, False]
    assert list(valid) == [False, False, True, False, False]
    assert list(test) == [False, False, False, False, True]


def test_nonoverlapping_returns_costs_and_initial_drawdown():
    dates = pd.bdate_range("2022-01-03", periods=22)
    spy = pd.DataFrame({"Open": np.ones(len(dates)) * 100}, index=dates)
    labels = forward_labels(spy, dates, 5).iloc[:16]
    panel = labels.assign(momentum=1., qlib_lgbm=1., label=-.01, ticker="A")
    panel = panel.reset_index(names="date").set_index(["date", "ticker"])
    returns, _, metrics, comparison, _ = evaluate(panel, spy, dates, 5, 1, 10)
    selected = returns.loc[returns.strategy == "momentum"]
    assert len(selected) == 4
    assert list(selected.exit_date.iloc[:-1]) == list(selected.entry_date.iloc[1:])
    expected = .99 * .999 / 1.001 - 1
    assert selected.net_return.iloc[0] == pytest.approx(expected)
    assert metrics["momentum"]["rebalance_max_drawdown"] == pytest.approx((1 + expected)**4 - 1)
    assert comparison["mean_period_net_advantage"] == 0


def test_binary_provider_preserves_missing_and_calendar_offset(tmp_path):
    dates = pd.bdate_range("2020-01-01", periods=3)
    frame = pd.DataFrame({c: [10., 11., 12.] for c in ["Open", "High", "Low", "Close", "Volume"]}, index=dates)
    dump_provider({"SPY": frame, "A": frame.iloc[1:]}, tmp_path)
    values = np.fromfile(tmp_path / "features/a/close.day.bin", dtype="<f4")
    assert values[0] == 0
    assert np.isnan(values[1])
    np.testing.assert_equal(values[2:], [11, 12])


def test_buy_hold_benchmark_only_pays_entry_and_exit_cost():
    dates = pd.bdate_range("2022-01-03", periods=22)
    spy = pd.DataFrame({"Open": np.arange(100., 122.)}, index=dates)
    panel = forward_labels(spy, dates, 5).iloc[:16].assign(momentum=1., qlib_lgbm=1., ticker="A")
    panel = panel.reset_index(names="date").set_index(["date", "ticker"])
    returns, _, metrics, _, _ = evaluate(panel, spy, dates, 5, 1, 10)
    expected = 121 / 101 * .999 / 1.001 - 1
    assert metrics["SPY_buy_hold"]["net_total_return"] == pytest.approx(expected)
    assert metrics["SPY_buy_hold"]["net_total_return"] > metrics["SPY_5d_roll"]["net_total_return"]


def test_official_qlib_engine_reads_provider_correctly(tmp_path):
    qlib = pytest.importorskip("qlib")
    from qlib.data import D
    dates = pd.bdate_range("2020-01-01", periods=12)
    frame = pd.DataFrame({c: np.arange(10., 22.) for c in ["Open", "High", "Low", "Close", "Volume"]}, index=dates)
    dump_provider({"SPY": frame, "A": frame}, tmp_path)
    qlib.init(provider_uri=str(tmp_path), region="us", kernels=1, logging_level="ERROR")
    features = D.features(["A"], ["$open/$close", "Ref($close, 5)/$close"],
                          start_time="2020-01-01", end_time="2020-01-16")
    assert features.iloc[-1, 0] == pytest.approx(1.)
    assert features.iloc[-1, 1] == pytest.approx(16 / 21)
