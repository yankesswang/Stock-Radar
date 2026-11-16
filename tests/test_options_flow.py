"""src/options_flow.py 的純函式（不打網路）。"""
from src import options_flow as of


def _raw(sym, vol, oi, bid, ask, last, hi=None, lo=None, delta=0.5):
    return {"option": sym, "volume": vol, "open_interest": oi, "bid": bid, "ask": ask,
            "last_trade_price": last, "high": hi or last, "low": lo or last,
            "delta": delta, "iv": 0.5}


DATA = {
    "last_trade_time": "2026-11-11T15:59:59",
    "options": [
        # 買 call、新倉：量 > OI、成交靠 ask
        _raw("NVDA270115C00200000", 20000, 5000, 5.0, 5.2, 5.2, delta=0.3),
        # 賣 put：成交靠 bid
        _raw("NVDA270115P00150000", 10000, 2000, 6.0, 6.3, 6.0, delta=-0.3),
        # 深價內 put：權利金灌水，應被排除
        _raw("NVDA281215P00400000", 500, 0, 225.0, 230.0, 226.0, delta=-0.97),
        # 週內到期：不計
        _raw("NVDA261113C00175000", 90000, 10000, 2.0, 2.1, 2.1, delta=0.5),
        # 調整後合約 root：不算
        _raw("B1VDA270115C00200000", 9999, 0, 5.0, 5.2, 5.2),
    ],
}


def test_parse_filters_root_and_computes_fields():
    rows = of.parse_contracts("NVDA", DATA, spot=175.0)
    assert {r["symbol"][:4] for r in rows} == {"NVDA"}
    call = next(r for r in rows if r["symbol"] == "NVDA270115C00200000")
    assert call["dte"] == (of.date(2027, 1, 15) - of.date(2026, 11, 11)).days
    assert call["side"] == "buy" and call["direction"] == "bull"
    assert call["moneyness"] == "OTM"
    assert call["premium"] == round(20000 * 5.2 * 100)


def test_summarize_excludes_short_dated_and_deep_itm():
    rows = of.parse_contracts("NVDA", DATA, spot=175.0)
    s = of.summarize("NVDA", rows, 175.0)
    syms = {c["symbol"] for c in s["flags"]}
    assert "NVDA281215P00400000" not in syms        # 深價內
    assert "NVDA261113C00175000" not in syms        # 週內到期
    assert s["deep_itm_premium"] > 0
    assert s["short_dated_premium"] > 0
    # 買 call + 賣 put 都是多方
    assert s["stance"] == "bullish"
    ins = of.build_insight(s)
    assert ins["headline"].startswith("偏多")


def test_side_clamps_last_outside_quote():
    side, pos = of._side({"bid": 1.0, "ask": 1.2, "last_trade_price": 0.9})
    assert side == "sell" and pos == 0.0


def test_confirm_previous_verdicts():
    prev = [
        {"symbol": "A", "type": "CALL", "strike": 1, "expiry": "2027-01-15", "volume": 1000, "open_interest": 500, "premium": 1},
        {"symbol": "B", "type": "PUT", "strike": 1, "expiry": "2027-01-15", "volume": 1000, "open_interest": 5000, "premium": 1},
        {"symbol": "C", "type": "PUT", "strike": 1, "expiry": "2027-01-15", "volume": 1000, "open_interest": 100, "premium": 1},
    ]
    out = {r["symbol"]: r["verdict"] for r in of.confirm_previous(prev, {"A": 1400, "B": 4000, "C": 200})}
    assert out == {"A": "opened", "B": "closed", "C": "unclear"}
