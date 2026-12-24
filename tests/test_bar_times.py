"""K 線時間必須是 epoch 秒，不管 pandas 的索引是秒、微秒還是奈秒（pandas 3 不再固定用奈秒）。"""
import unittest

import numpy as np
import pandas as pd

from backend.app.routers.chart import _compute_indicators
from backend.app.trendlines import compute_trend_structure


def frame(unit: str) -> pd.DataFrame:
    index = pd.date_range("2026-01-01", periods=120, freq="D", tz="America/New_York").as_unit(unit)
    close = 100 + 10 * np.sin(np.arange(120) / 6)
    return pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 1000}, index=index)


class BarTimeTests(unittest.TestCase):
    def test_every_index_unit_gives_epoch_seconds(self):
        for unit in ("s", "us", "ns"):
            with self.subTest(unit=unit):
                times = [r["time"] for r in _compute_indicators(frame(unit))]
                self.assertEqual(times[0], 1767243600)          # 2026-01-01 00:00 紐約
                self.assertEqual(times[1] - times[0], 86400)
                self.assertEqual(compute_trend_structure(frame(unit))["bar_seconds"], 86400)


if __name__ == "__main__":
    unittest.main()
