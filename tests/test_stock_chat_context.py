import json
from types import SimpleNamespace

from backend.app.routers import stock_chat


def test_page_context_is_descriptive_not_raw_prompt_input():
    ctx = stock_chat._page_context("/stock/NVDA/financials?tab=cashflow", "NVDA")

    assert ctx["label"] == "NVDA · 三大財報"
    assert ctx["path"] == "/stock/NVDA/financials"
    assert "現金流量表" in ctx["hint"]


def test_ai_planner_can_cross_stock_and_market_sources(monkeypatch):
    monkeypatch.setattr(stock_chat._guard, "blocked_until", lambda: None)
    result = {
        "stock": ["financials", "valuation", "my_notes"],
        "market": ["macro", "market_news"],
        "reason": "交叉驗證財報、估值與外部環境",
    }
    monkeypatch.setattr(
        stock_chat.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"result": json.dumps(result, ensure_ascii=False)}),
        ),
    )

    stock, market, routing = stock_chat.plan_sections(
        "NVDA 成長還能不能支撐估值？我的論點有沒有失效？",
        has_ticker=True,
        intent="stock",
        page_context=stock_chat._page_context("/stock/NVDA/dcf", "NVDA"),
    )

    assert routing == "ai"
    assert stock == ["quote", "financials", "valuation", "my_notes"]
    assert market == ["market_quote", "macro", "market_news"]


def test_planner_failure_falls_back_to_rule_router(monkeypatch):
    monkeypatch.setattr(stock_chat._guard, "blocked_until", lambda: None)
    monkeypatch.setattr(
        stock_chat.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout=""),
    )

    stock, market, routing = stock_chat.plan_sections(
        "支撐和停損在哪？",
        has_ticker=True,
        intent="stock",
        page_context=stock_chat._page_context("/stock/NVDA", "NVDA"),
    )

    assert routing == "fallback"
    assert "quote" in stock
    assert "technical" in stock
    assert market == []


def test_portfolio_action_fallback_selects_decision_context(monkeypatch):
    monkeypatch.setattr(stock_chat._guard, "blocked_until", lambda: None)
    monkeypatch.setattr(
        stock_chat.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout=""),
    )

    stock, market, routing = stock_chat.plan_sections(
        "分析我的部位，根據技術點位、大盤與估值給加減碼操作",
        has_ticker=False,
        intent="market",
        page_context=stock_chat._page_context("/portfolios", None),
    )

    assert routing == "fallback"
    assert stock == []
    assert "portfolio_decisions" in market
    assert {"market_quote", "macro", "market_news"}.issubset(market)


def test_portfolio_decision_context_contains_actionable_cross_stock_data(monkeypatch):
    from backend.app.routers import ai_analysis, earnings_notes, portfolio
    from src import quotes

    monkeypatch.setattr(
        earnings_notes,
        "_positions",
        lambda: {
            "AAA": {"shares": 10.0, "avg_cost": 90.0, "accounts": ["main"]},
            "BBB": {"shares": 5.0, "avg_cost": 210.0, "accounts": ["main"]},
        },
    )
    technicals = {
        "AAA": {"price": 100.0, "rsi_14": 55.0, "ma20": 97.0, "ma50": 92.0,
                "near_support": [{"price": 96.0}], "near_resistance": [{"price": 108.0}]},
        "BBB": {"price": 180.0, "rsi_14": 35.0, "ma20": 190.0, "ma50": 205.0,
                "near_support": [{"price": 175.0}], "near_resistance": [{"price": 195.0}]},
    }
    monkeypatch.setattr(portfolio, "_fetch_technicals", lambda ticker: technicals[ticker])
    monkeypatch.setattr(
        ai_analysis,
        "_valuation_context",
        lambda ticker, db: (ticker, {
            "snapshot_date": "2026-11-10",
            "pe_median_price": 110.0 if ticker == "AAA" else 170.0,
            "next_year_fair_price": 120.0 if ticker == "AAA" else 185.0,
            "valuation_status": "合理" if ticker == "AAA" else "偏高",
            "valuation_diff_pct": -5.0 if ticker == "AAA" else 8.0,
        }),
    )

    class DummySession:
        def close(self):
            pass

    monkeypatch.setattr(stock_chat, "SessionLocal", DummySession)
    monkeypatch.setattr(stock_chat, "_last_two_closes_dated",
                        lambda symbol: (600.0, 595.0, "2026-11-10"))
    monkeypatch.setattr(
        quotes,
        "_chart_one",
        lambda symbol: {
            "price": 100.0 if symbol == "AAA" else (180.0 if symbol == "BBB" else 600.0),
            "previous_close": 99.0,
            "currency": "USD",
            "last_date": "2026-11-10",
            "as_of": "2026-11-10T10:15:00-05:00",
            "market_state": "REGULAR",
            "source": "chart",
        },
    )
    monkeypatch.setattr(stock_chat, "_portfolio_decision_cache", None)

    block = stock_chat._sec_portfolio_decisions()

    assert "技術面 2/2｜估值 2/2" in block
    assert "AAA:" in block and "BBB:" in block
    assert "支撐 $96.00｜壓力 $108.00" in block
    assert "估值日 2026-11-10" in block
    assert "5Y PE合理價 $110.00" in block
    assert "盤況 REGULAR｜報價時間 2026-11-10T10:15:00-05:00" in block


def test_fair_value_sanity_filter_rejects_broken_scale():
    assert stock_chat._sane_fair_value(110, 100) == 110
    assert stock_chat._sane_fair_value(5000, 100) is None
    assert stock_chat._sane_fair_value(-20, 100) is None


def test_quote_context_uses_live_regular_market_price(monkeypatch):
    from src import quotes

    monkeypatch.setattr(
        quotes,
        "get_quotes",
        lambda symbols, use_cache=False: {
            symbol: {
                "price": 123.45,
                "previous_close": 120.0,
                "change_percent": 2.88,
                "currency": "USD",
                "market_state": "REGULAR",
                "as_of": "2026-11-11T10:31:00-05:00",
                "last_date": "2026-11-11",
                "source": "chart",
            }
            for symbol in symbols
        },
    )

    block = stock_chat._sec_quote("AAA")

    assert "盤中行情" in block
    assert "AAA: 123.45 USD（+2.88%）" in block
    assert "市場 REGULAR" in block
    assert "報價時間 2026-11-11T10:31:00-05:00" in block


def test_references_are_derived_from_actual_context_blocks():
    refs = stock_chat._reference_records({
        "*:market_quote": (
            "## 指數盤中快照\n"
            "- S&P 500: 600.00 USD（+1.00%）｜市場 REGULAR｜"
            "報價時間 2026-11-11T10:31:00-05:00｜來源 Yahoo chart"
        )
    })

    assert refs == [{
        "id": "R1",
        "scoped_key": "*:market_quote",
        "label": "指數快照",
        "owner": "大盤 / 共用",
        "source": "Yahoo Finance chart",
        "freshness": "每次提問重抓盤中快照",
        "as_of": "2026-11-11T10:31:00-05:00",
        "excerpt": (
            "## 指數盤中快照\n"
            "- S&P 500: 600.00 USD（+1.00%）｜市場 REGULAR｜"
            "報價時間 2026-11-11T10:31:00-05:00｜來源 Yahoo chart"
        ),
    }]


def test_market_state_is_inferred_from_yahoo_trading_periods():
    from src.quotes import _infer_market_state

    meta = {"currentTradingPeriod": {
        "pre": {"start": 100, "end": 200},
        "regular": {"start": 200, "end": 300},
        "post": {"start": 300, "end": 400},
    }}

    assert _infer_market_state(meta, now=250) == "REGULAR"
    assert _infer_market_state(meta, now=350) == "POST"
    assert _infer_market_state(meta, now=500) == "CLOSED"
