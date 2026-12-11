import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from src.analysis.quant_factors import factor_history, cross_sectional_scores, daily_snapshot, FACTOR_COLUMNS


class QuantFactorTests(unittest.TestCase):
    def frame(self):
        dates = pd.bdate_range("2020-01-01", periods=350)
        return pd.DataFrame({"Close": np.exp(np.arange(350) / 500), "Volume": 1e7}, index=dates)

    def test_factors_are_causal(self):
        original = self.frame()
        changed = original.copy()
        changed.iloc[300:, changed.columns.get_loc("Close")] *= 10
        pd.testing.assert_frame_equal(factor_history(original).iloc[:300], factor_history(changed).iloc[:300])

    def test_missing_prices_are_not_forward_filled(self):
        frame = self.frame()
        frame.iloc[280, 0] = np.nan
        result = factor_history(frame)
        self.assertTrue(np.isnan(result.iloc[280].momentum_21))
        self.assertTrue(np.isnan(result.iloc[281].annualized_volatility_63))
        self.assertEqual(result.iloc[300].observations_253, 252)

    def test_rank_semantics_and_ties(self):
        values = pd.DataFrame({name: [1., 1., 3.] for name in FACTOR_COLUMNS})
        ranks = cross_sectional_scores(values)
        self.assertAlmostEqual(ranks.iloc[0].momentum_63, .5)
        self.assertAlmostEqual(ranks.iloc[2].trend_low_vol_blend, 1.)

    def test_zero_volatility_is_not_infinite_score(self):
        frame = self.frame()
        frame.Close = 10.
        result = factor_history(frame)
        self.assertTrue(np.isnan(result.iloc[-1].risk_adjusted_momentum))
        self.assertFalse(np.isinf(result.to_numpy()).any())

    def test_unsorted_dates_rejected(self):
        with self.assertRaises(ValueError):
            factor_history(self.frame().iloc[::-1])

    def test_snapshot_excludes_incomplete_session_and_is_strict_json(self):
        import json
        frame = self.frame()
        frame.attrs["price_adjustment"] = "adjclose_ratio"
        last = frame.index[-1]
        clock = datetime(last.year, last.month, last.day, 15, 0, tzinfo=ZoneInfo("America/New_York"))
        snapshot = daily_snapshot(frame, source="test", now=clock)
        self.assertEqual(snapshot["status"], "ok")
        self.assertEqual(snapshot["as_of"], frame.index[-2].date().isoformat())
        self.assertEqual(snapshot["role"], "descriptive_only")
        json.dumps(snapshot, allow_nan=False)

    def test_snapshot_rejects_unadjusted_and_stale_data(self):
        frame = self.frame()
        self.assertEqual(daily_snapshot(frame, source="test")["status"], "unverified_data")
        frame.attrs["price_adjustment"] = "adjclose_ratio"
        clock = datetime(2026, 12, 6, tzinfo=ZoneInfo("America/New_York"))
        self.assertEqual(daily_snapshot(frame, source="test", now=clock)["status"], "stale")
