"""Official RD-Agent APIBackend interface backed by loopback-only Ollama.

No cloud fallback, API key, CLI agent or external inference service is used.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
from urllib.parse import urlparse

import numpy as np
import requests
import tiktoken
from rdagent.oai.backend.base import APIBackend


def local_base_url():
    url = os.environ.get("RD_OLLAMA_URL", "http://127.0.0.1:11434")
    parsed = urlparse(url)
    if (parsed.scheme != "http" or parsed.hostname not in ("localhost", "127.0.0.1", "::1")
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("Local research backend requires an explicit loopback endpoint")
    return url.rstrip("/")


class OllamaBackend(APIBackend):
    def supports_response_schema(self):
        return True

    def _calculate_token_from_messages(self, messages):
        # Conservative budget estimate; actual Qwen token counts are recorded
        # from Ollama responses. No test data is used in prompt budgeting.
        encoder = tiktoken.get_encoding("cl100k_base")
        return int(1.2 * sum(len(encoder.encode(str(m.get("content", "")), disallowed_special=())) + 8 for m in messages))

    def _record(self, event):
        path = Path(os.environ.get("RD_BACKEND_LOG", "/run/backend_calls.jsonl"))
        event["timestamp"] = datetime.now(timezone.utc).isoformat()
        with path.open("a") as stream:
            stream.write(json.dumps(event, allow_nan=False) + "\n")

    def _create_chat_completion_inner_function(self, messages, response_format=None, *args, **kwargs):
        log = Path(os.environ.get("RD_BACKEND_LOG", "/run/backend_calls.jsonl"))
        calls = sum(1 for line in log.read_text().splitlines() if json.loads(line).get("kind") in ("chat", "chat_error")) if log.exists() else 0
        if calls >= int(os.environ.get("RD_MAX_CHAT_CALLS", "60")):
            raise RuntimeError("Bounded experiment chat-call limit reached")
        messages = [dict(message) for message in messages]
        if response_format is not None:
            messages.insert(0, {"role": "system", "content":
                "Return only the requested JSON fields, concisely. Keep each prose field, including notes, "
                "below 100 words. Never enumerate possible input feature counts or repeat examples. "
                "Code strings may be longer. Python dataframes must preserve their index; use pandas "
                "HDF output when the interface requests a dataframe, not raw h5py datasets. "
                "For panel price data, sort by date and perform time-series operations separately "
                "within each instrument, never across adjacent rows from different instruments."})
        payload = {"model": os.environ.get("RD_CHAT_MODEL", "qwen2.5-coder:3b"),
                   "messages": messages, "stream": False, "keep_alive": "30s",
                   "options": {"temperature": 0.2, "seed": 42 + calls, "repeat_penalty": 1.15,
                               "repeat_last_n": 256, "num_ctx": 16384, "num_predict": 4096}}
        estimate = self._calculate_token_from_messages(messages)
        if estimate > 12000:
            raise ValueError(f"Prompt exceeds bounded local context budget: {estimate}")
        if response_format is not None:
            if hasattr(response_format, "model_json_schema"):
                payload["format"] = response_format.model_json_schema()
            elif isinstance(response_format, dict) and response_format.get("type") == "json_schema":
                payload["format"] = response_format["json_schema"]["schema"]
            else:
                payload["format"] = "json"
        start = time.monotonic()
        try:
            response = requests.post(local_base_url() + "/api/chat", json=payload, timeout=300)
            response.raise_for_status()
        except requests.RequestException as exc:
            failed_response = getattr(exc, "response", None)
            self._record({"kind": "chat_error", "model": payload["model"], "seconds": time.monotonic() - start,
                          "error_type": type(exc).__name__, "error": str(exc),
                          "http_status": getattr(failed_response, "status_code", None),
                          "response_body": failed_response.text[:4096] if failed_response is not None else None,
                          "options": payload["options"],
                          "messages": messages})
            raise
        result = response.json()
        content = result.get("message", {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Ollama returned no text")
        self._record({"kind": "chat", "model": payload["model"], "seconds": time.monotonic() - start,
                      "prompt_eval_count": result.get("prompt_eval_count"), "eval_count": result.get("eval_count"),
                      "estimated_input_tokens": estimate,
                      "options": payload["options"],
                      "done_reason": result.get("done_reason"), "messages": messages, "response": content})
        return content, "length" if result.get("done_reason") == "length" else "stop"

    def _create_embedding_inner_function(self, input_content_list):
        if not input_content_list:
            return []
        response = requests.post(local_base_url() + "/api/embed", timeout=120, json={
            "model": os.environ.get("RD_EMBED_MODEL", "nomic-embed-text"),
            "input": input_content_list, "truncate": True, "keep_alive": 0,
        })
        response.raise_for_status()
        embeddings = response.json()["embeddings"]
        array = np.asarray(embeddings, dtype=float)
        if len(embeddings) != len(input_content_list) or array.ndim != 2 or not np.isfinite(array).all():
            raise ValueError("Invalid local embeddings")
        self._record({"kind": "embedding", "items": len(embeddings), "dimensions": array.shape[1]})
        return embeddings
