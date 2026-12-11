import unittest
from unittest.mock import Mock, patch

from backend.app.routers.chart import _fetch_yahoo_chart_df
from src.analysis import opportunity_scanner, opportunity_tracker
from backend.app.routers.opportunities import quant_context
from fastapi import HTTPException


class QuantIntegrationTests(unittest.TestCase):
    def test_context_endpoint_validates_ticker_and_preserves_source_fields(self):
        snapshot = {"status": "ok", "role": "descriptive_only", "as_of": "2026-12-04", "factors": {"momentum_63": .1}}
        with patch("backend.app.routers.portfolio._fetch_technicals", return_value={"quant_context": snapshot}) as fetch:
            self.assertEqual(quant_context("aapl"), {"ticker": "AAPL", **snapshot})
            fetch.assert_called_once_with("AAPL")
            with self.assertRaises(HTTPException) as error:
                quant_context("../../bad")
            self.assertEqual(error.exception.status_code, 422)

    def payload(self):
        return {"chart": {"result": [{"timestamp": [1704205800, 1704292200], "indicators": {
            "quote": [{"open": [10., 12.], "high": [12., 14.], "low": [9., 11.],
                       "close": [11., 13.], "volume": [100, 200]}],
            "adjclose": [{"adjclose": [5.5, 13.]}]
        }}]}}

    def test_adjusted_collector_adjusts_all_prices_and_preserves_volume(self):
        response = Mock()
        response.json.return_value = self.payload()
        with patch("backend.app.routers.chart.requests.get", return_value=response):
            raw = _fetch_yahoo_chart_df("AAPL", "1y", "1d")
            adjusted = _fetch_yahoo_chart_df("AAPL", "1y", "1d", adjusted=True)
        self.assertEqual(raw.iloc[0].Open, 10.)
        self.assertEqual(adjusted.iloc[0].Open, 5.)
        self.assertEqual(adjusted.iloc[0].High, 6.)
        self.assertEqual(adjusted.iloc[0].Low, 4.5)
        self.assertEqual(adjusted.iloc[0].Close, 5.5)
        self.assertEqual(adjusted.iloc[0].Volume, 100)
        self.assertEqual(adjusted.attrs["price_adjustment"], "adjclose_ratio")

    def test_collector_does_not_claim_adjustment_without_factors(self):
        payload = self.payload()
        del payload["chart"]["result"][0]["indicators"]["adjclose"]
        response = Mock()
        response.json.return_value = payload
        with patch("backend.app.routers.chart.requests.get", return_value=response):
            with self.assertRaises(ValueError):
                _fetch_yahoo_chart_df("AAPL", "1y", "1d", adjusted=True)

    def test_null_source_bars_are_dropped_without_losing_valid_adjusted_history(self):
        payload = self.payload()
        quote = payload["chart"]["result"][0]["indicators"]["quote"][0]
        for name in ("open", "high", "low", "close"):
            quote[name][0] = None
        payload["chart"]["result"][0]["indicators"]["adjclose"][0]["adjclose"][0] = None
        response = Mock()
        response.json.return_value = payload
        with patch("backend.app.routers.chart.requests.get", return_value=response):
            result = _fetch_yahoo_chart_df("AAPL", "1y", "1d", adjusted=True)
        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0].Close, 13.)

    def test_quant_context_preserved_without_changing_signal_score(self):
        context = {"status": "ok", "role": "descriptive_only", "as_of": "2026-12-04"}
        tech = {"price": 100., "quant_context": context}
        with patch.object(opportunity_scanner, "_SCORERS", {"oversold_bounce": lambda *args: (.7, "test")}), patch.object(opportunity_scanner, "_discovery_name", return_value="Example"):
            result = opportunity_scanner._evaluate_ticker("AAPL", tech, {}, None, None, None)
            without = opportunity_scanner._evaluate_ticker("AAPL", {"price": 100.}, {}, None, None, None)
        self.assertEqual(result["quant_context"], context)
        self.assertEqual(result["signal_score"], without["signal_score"])
        with patch.object(opportunity_tracker, "_load", return_value={}), patch.object(opportunity_tracker, "_save") as save:
            opportunity_tracker.upsert("2026-12-06", [result])
        saved = save.call_args.args[0]
        self.assertEqual(saved["entries"]["AAPL"]["latest"]["quant_context"], context)
