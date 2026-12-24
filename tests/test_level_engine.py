"""支撐壓力引擎：不能偷看未來、結果格式固定、模型不對就停用。"""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from backend.app import level_engine as e


def bars(n=600, seed=3):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.015, n)))
    high, low = close * (1 + rng.uniform(0, 0.012, n)), close * (1 - rng.uniform(0, 0.012, n))
    return high, low, close, rng.uniform(1e6, 3e6, n)


def model():
    shape = (len(e.DISTANCE), len(e.NAMES))
    weights = [0.0] * len(e.NAMES)
    weights[e.NAMES.index("low_high_60")] = 1.0
    return {"version": e.VERSION, "names": list(e.NAMES), "weights": weights, "cuts": [0.5, 0.9, 2.0],
            "mean": {"1": np.zeros(shape).tolist(), "-1": np.zeros(shape).tolist()}}


class LevelEngineTests(unittest.TestCase):
    def test_features_never_see_the_future(self):
        full, t = bars(), 450
        cut = [x[:t + 1] for x in full]
        for side in (1, -1):
            a, b = e.features(e.prepare(*full), t, side), e.features(e.prepare(*cut), t, side)
            np.testing.assert_allclose(a[0], b[0])
            np.testing.assert_allclose(a[1], b[1])

    def test_finds_the_recent_extreme_on_each_side(self):
        high, low, close, volume = bars()
        got = e.find(high, low, close, volume, model())
        for side, sign in (("support", -1), ("resistance", 1)):
            zones = got[side]
            self.assertTrue(1 <= len(zones) <= e.PER_SIDE)
            gaps = [sign * (z["price"] - close[-1]) for z in zones]
            self.assertTrue(all(g > 0 for g in gaps))
            self.assertEqual(gaps, sorted(gaps))                 # 由近到遠，跟舊格式一樣
            self.assertTrue(all(z["low"] < z["price"] < z["high"] and 1 <= z["strength"] <= 4 for z in zones))
        json.dumps(got)

    def test_zones_do_not_overlap(self):
        picked = e.pick(np.ones(len(e.DISTANCE)), [0.1, 0.2, 0.3])
        places = sorted(e.DISTANCE[i] for i, _ in picked)
        self.assertTrue((np.diff(places) >= e.SPACING).all())

    def test_short_history_or_wrong_model_gives_nothing(self):
        self.assertIsNone(e.find(*[x[:200] for x in bars()], model()))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"
            self.assertIsNone(e.load_model(path))
            path.write_text(json.dumps({**model(), "version": -1}))
            self.assertIsNone(e.load_model(path))


if __name__ == "__main__":
    unittest.main()
