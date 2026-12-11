import json
from unittest.mock import Mock

import numpy as np
import pytest
import requests

from local_backend import OllamaBackend, local_base_url
from run_workflow import adapt_template, has_valid_backtest, write_json


@pytest.mark.parametrize("url", ["https://api.openai.com", "http://192.168.1.1:11434", "http://user:secret@127.0.0.1:11434"])
def test_local_backend_never_falls_back_to_a_cloud_or_lan_endpoint(monkeypatch, url):
    monkeypatch.setenv("RD_OLLAMA_URL", url)
    with pytest.raises(ValueError):
        local_base_url()


def backend(monkeypatch, tmp_path):
    monkeypatch.setenv("RD_BACKEND_LOG", str(tmp_path / "calls.jsonl"))
    obj = OllamaBackend(use_chat_cache=False, dump_chat_cache=False,
                        use_embedding_cache=False, dump_embedding_cache=False)
    monkeypatch.setattr(obj, "_calculate_token_from_messages", lambda messages: 40)
    return obj


def test_json_response_and_actual_usage_are_recorded(monkeypatch, tmp_path):
    obj = backend(monkeypatch, tmp_path)
    response = Mock()
    response.json.return_value = {"message": {"content": '{"ready":true}'},
                                  "prompt_eval_count": 15, "eval_count": 6, "done_reason": "stop"}
    post = Mock(return_value=response)
    monkeypatch.setattr("local_backend.requests.post", post)
    content, reason = obj._create_chat_completion_inner_function(
        [{"role": "user", "content": "Ready?"}], response_format={"type": "json_object"})
    assert json.loads(content)["ready"] and reason == "stop"
    assert post.call_args.args[0] == "http://127.0.0.1:11434/api/chat"
    assert post.call_args.kwargs["json"]["format"] == "json"
    assert json.loads((tmp_path / "calls.jsonl").read_text())["prompt_eval_count"] == 15


def test_call_limit_stops_before_another_request(monkeypatch, tmp_path):
    obj = backend(monkeypatch, tmp_path)
    monkeypatch.setenv("RD_MAX_CHAT_CALLS", "1")
    (tmp_path / "calls.jsonl").write_text('{"kind":"chat"}\n')
    post = Mock()
    monkeypatch.setattr("local_backend.requests.post", post)
    with pytest.raises(RuntimeError, match="limit"):
        obj._create_chat_completion_inner_function([])
    post.assert_not_called()


def test_failed_inference_body_is_preserved_and_counts_toward_limit(monkeypatch, tmp_path):
    obj = backend(monkeypatch, tmp_path)
    monkeypatch.setenv("RD_MAX_CHAT_CALLS", "1")
    response = requests.Response()
    response.status_code = 500
    response._content = b'{"error":"invalid structured output"}'
    error = requests.HTTPError("server rejected output", response=response)
    post = Mock(side_effect=error)
    monkeypatch.setattr("local_backend.requests.post", post)
    with pytest.raises(requests.HTTPError):
        obj._create_chat_completion_inner_function([])
    recorded = json.loads((tmp_path / "calls.jsonl").read_text())
    assert recorded["http_status"] == 500 and "invalid structured output" in recorded["response_body"]
    with pytest.raises(RuntimeError, match="limit"):
        obj._create_chat_completion_inner_function([])
    assert post.call_count == 1


def test_nonfinite_or_mismatched_embeddings_rejected(monkeypatch, tmp_path):
    obj = backend(monkeypatch, tmp_path)
    response = Mock()
    post = Mock(return_value=response)
    monkeypatch.setattr("local_backend.requests.post", post)
    for value in [[[np.nan, 1.]], [[1., 2.], [2., 3.]]]:
        response.json.return_value = {"embeddings": value}
        with pytest.raises(ValueError):
            obj._create_embedding_inner_function(["one"])


def test_us_market_and_resource_adaptation_keeps_causal_label():
    template = '''provider_uri: "~/.qlib/qlib_data/cn_data"
region: cn
market: &market csi300
benchmark: &benchmark SH000300
label: Ref($close, -2)/Ref($close, -1) - 1
limit_threshold: 0.095
deal_price: close
topk: 50
n_drop: 5
GPU: 0
num_threads: 20
'''
    result = adapt_template(template)
    assert 'region: us' in result and '&benchmark SPY' in result
    assert 'Ref($open, -6)/Ref($open, -1) - 1' in result
    assert 'limit_threshold: null' in result and 'deal_price: open' in result
    assert 'GPU: -1' in result and 'num_threads: 2' in result
    assert 'csi300' not in result and 'SH000300' not in result


def test_result_json_is_strict_and_preserves_failed_metrics(tmp_path):
    target = tmp_path / "status.json"
    write_json(target, {"metrics": {"IC": float("nan"), "IR": float("inf"), "ret": np.float32(-.1)}})
    value = json.loads(target.read_text())
    assert value["metrics"]["IC"] is None and value["metrics"]["IR"] is None
    assert value["metrics"]["ret"] == pytest.approx(-.1)


def test_training_loss_or_nonfinite_results_do_not_count_as_a_backtest():
    assert not has_valid_backtest({"train.loss": .01})
    assert not has_valid_backtest({"IC": float("nan"), "1day.excess_return_with_cost.annualized_return": .2})
    assert has_valid_backtest({"IC": -.02, "1day.excess_return_with_cost.annualized_return": -.3})
