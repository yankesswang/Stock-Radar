"""支撐壓力區：從日線算出「價格真的比較可能在這裡轉折」的價位帶。

哪些特徵有用、各佔多少分不是寫死的，而是 digital_KOL 每週用一百多檔十年日線回測出來的
（dkol/yt_studio/level_train.py），結果放在 data/level-model.json。訓練和畫圖都用這支檔案的
features()，兩邊算法才會一致；所以這裡只能依賴 numpy。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

MODEL_PATH = Path(__file__).resolve().parents[2] / "data" / "level-model.json"

VERSION = 1                                    # features() 的定義一改就要加一，舊模型會自動停用
DISTANCE = np.arange(0.5, 5.01, 0.25)          # 候選價位離現價幾個 ATR
HALF = 0.5                                     # 一區的半寬，單位 ATR
MIN_BARS, LOOKBACK = 300, 500
SPACING = 1.25                                 # 同側兩區中心至少差幾個 ATR
PER_SIDE = 4
NAMES = ("vol60", "vol250", "swing5", "swing20", "swing_recent", "rejected", "low_high_20", "low_high_60",
         "low_high_250", "ma50", "ma200", "gap", "round", "beyond_year")


def prepare(high, low, close, volume) -> dict:
    """整段日線只需要算一次的東西。"""
    high, low, close, volume = (np.asarray(x, float) for x in (high, low, close, volume))
    before = np.r_[close[0], close[:-1]]
    true_range = np.maximum(high, before) - np.minimum(low, before)
    total = np.cumsum(np.r_[0.0, true_range])
    n = np.arange(1, len(close) + 1)
    start = np.maximum(n - 20, 0)
    pivots = {}
    for w in (5, 20):
        if len(close) <= 2 * w:
            pivots[w] = (np.array([], int), np.array([]))
            continue
        i = np.arange(w, len(close) - w)
        top = np.lib.stride_tricks.sliding_window_view(high, 2 * w + 1).max(1)
        bottom = np.lib.stride_tricks.sliding_window_view(low, 2 * w + 1).min(1)
        at_high, at_low = i[high[i] == top], i[low[i] == bottom]
        pivots[w] = (np.r_[at_high, at_low], np.r_[high[at_high], low[at_low]])
    up = np.flatnonzero(low[1:] > high[:-1] * 1.007) + 1
    down = np.flatnonzero(high[1:] < low[:-1] * 0.993) + 1
    return {
        "high": high, "low": low, "close": close, "volume": volume, "atr": (total[n] - total[start]) / (n - start),
        "pivots": pivots, "gap_day": np.r_[up, up, down, down],
        "gap_price": np.r_[high[up - 1], low[up], low[down - 1], high[down]],
    }


def round_step(price: float) -> float:
    """整數關卡的間距：134 看 20、700 看 200、45 看 5……約是現價的一到三成。"""
    base = 10.0 ** np.floor(np.log10(price))
    return base / 2 if price / base >= 5 else base / 5


def features(d: dict, t: int, side: int) -> tuple[np.ndarray, np.ndarray]:
    """第 t 天收盤後，現價一側（1＝下方支撐、-1＝上方壓力）每個候選價位的特徵。只看得到 t 以前的資料。"""
    high, low, close, volume = (d[k] for k in ("high", "low", "close", "volume"))
    atr = d["atr"][t]
    price = close[t] - side * DISTANCE * atr
    half = HALF * atr
    lo, hi = price[:, None] - half, price[:, None] + half
    since = lambda n: slice(max(0, t - n + 1), t + 1)  # noqa: E731
    near = lambda values: np.abs(values[None, :] - price[:, None]) <= half  # noqa: E731
    out = []
    for n in (60, 250):                         # 成交密集度：1＝和其他價位一樣多
        s = since(n)
        overlap = np.clip(np.minimum(high[s], hi) - np.maximum(low[s], lo), 0, None) / np.maximum(high[s] - low[s], 1e-9)
        share = (overlap * volume[s]).sum(1) / max(volume[s].sum(), 1)
        out.append(np.log1p(share * (high[s].max() - low[s].min()) / (2 * half)))
    for w in (5, 20):
        day, value = d["pivots"][w]
        seen = (day <= t - w) & (day > t - LOOKBACK)      # 轉折點要 w 天後才確認得了
        out.append(np.log1p(near(value[seen]).sum(1)))
        if w == 5:
            recent = (near(value[seen]) * np.exp(-(t - day[seen]) / 60)).sum(1)
    out.append(recent)
    s = since(120)
    if side == 1:
        turned = (low[s] <= hi) & (low[s] > lo) & (close[s] > hi)
    else:
        turned = (high[s] >= lo) & (high[s] < hi) & (close[s] < lo)
    out.append(np.log1p(turned.sum(1)))
    for n in (20, 60, 250):
        extreme = low[since(n)].min() if side == 1 else high[since(n)].max()
        out.append(np.abs(extreme - price) <= half)
    for n in (50, 200):
        out.append(np.abs(close[since(n)].mean() - price) <= half)
    seen = (d["gap_day"] <= t) & (d["gap_day"] > t - 250)
    out.append(near(d["gap_price"][seen]).any(1))
    step = round_step(close[t])
    out.append(np.abs(price - np.round(price / step) * step) <= half / 2)
    out.append(low[since(250)].min() > price + half if side == 1 else high[since(250)].max() < price - half)
    return price, np.stack([np.asarray(x, float) for x in out], 1)


def score(x: np.ndarray, side: int, model: dict) -> np.ndarray:
    """比「同樣距離的一般價位」好多少；離現價遠近本身不加分。"""
    return (x - np.asarray(model["mean"][str(side)])) @ np.asarray(model["weights"])


def pick(scores: np.ndarray, cuts: list[float]) -> list[tuple[int, int]]:
    """[(候選編號, 強度 1–4)]：分數高的先挑，靠太近的不重複挑。整側都不突出時留最好的一個，標成 1（小）。"""
    chosen: list[tuple[int, int]] = []
    for i in np.argsort(-scores, kind="stable"):
        grade = 1 + int(np.searchsorted(cuts, scores[i], side="right"))
        if len(chosen) == PER_SIDE or (grade == 1 and chosen):
            break
        if all(abs(DISTANCE[i] - DISTANCE[j]) >= SPACING for j, _ in chosen):
            chosen.append((int(i), grade))
    return chosen


def reasons(d: dict, t: int, side: int, x: np.ndarray) -> list[str]:
    f = dict(zip(NAMES, x))
    extreme = "低" if side == 1 else "高"
    out = [f"近{label}{extreme}點" for key, label in (("low_high_250", "一年"), ("low_high_60", " 60 日"), ("low_high_20", " 20 日")) if f[key]][:1]
    if f["beyond_year"]:
        out.append(f"在一年{extreme}點之外")
    if f["swing5"]:
        out.append(f"{round(np.expm1(f['swing5']))} 個波段高低點")
    if f["gap"]:
        out.append("跳空缺口")
    if f["round"]:
        out.append("整數關卡")
    return out + [f"{n} 日均線" for n in (50, 200) if f[f"ma{n}"]]


def load_model(path: Path = MODEL_PATH) -> dict | None:
    try:
        model = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return model if model.get("version") == VERSION and model.get("names") == list(NAMES) else None


def find(high, low, close, volume, model: dict | None = None) -> dict | None:
    """{'support': [...], 'resistance': [...]}（由近到遠）；沒有模型或日線不夠長時回 None。"""
    model = model or load_model()
    if not model or len(close) < MIN_BARS:
        return None
    d, t = prepare(high, low, close, volume), len(close) - 1
    if not (d["close"][t] > 0 and d["atr"][t] > 0):
        return None
    half, out = HALF * d["atr"][t], {}
    for name, side in (("support", 1), ("resistance", -1)):
        price, x = features(d, t, side)
        s = score(x, side, model)
        out[name] = [{
            "price": round(float(price[i]), 2), "low": round(float(price[i] - half), 2), "high": round(float(price[i] + half), 2),
            "strength": grade, "touches": round(float(np.expm1(x[i, NAMES.index("swing5")]))), "why": reasons(d, t, side, x[i]),
        } for i, grade in sorted(pick(s, model["cuts"])) if price[i] - half > 0]
    return out
