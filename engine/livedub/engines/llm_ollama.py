"""Ollama による翻訳。"""

from __future__ import annotations

import json
import time
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

import httpx

from .base import EngineError, EngineUnavailable, LlmResult

NOT_RUNNING = "Ollama につながりません。Ollama を起動してください"


@dataclass(frozen=True)
class ModelInfo:
    name: str
    size_gb: float


def is_remote(tag: dict[str, Any]) -> bool:
    """Ollama のクラウドのモデル。Ollama を通して、文が外のサーバーに送られる。"""
    return bool(tag.get("remote_host") or tag.get("remote_model"))


def choose_think(setting: str, values: list[Any]) -> str | bool | None:
    """設定とモデルが受け付ける値から、実際に送る think を決める。None なら送らない。

    muse-glimmer-1.5 は送らないと既定の xhigh になり、考えるだけで num_predict を使い切る。
    """
    if setting == "none":
        return None
    if setting == "false":
        return False
    if setting != "auto":
        return setting
    if "low" in values:
        return "low"
    if False in values or "false" in values:
        return False
    return None


class OllamaLlm:
    def __init__(self, llm: dict[str, Any], think: str | bool | None = "auto",
                 transport: httpx.BaseTransport | None = None):
        """think が "auto" なら、最初に使うときに設定とモデルから決める（起動時に Ollama が落ちていてもよい）。"""
        self._cfg = dict(llm)  # 動いている間に設定が変わっても、作ったときのモデルを使い続ける
        self._is_local = False
        self._think = think
        # read の制限は「次のかたまりが届くまで」なので、最初のトークン待ちの打ち切りになる
        self._client = httpx.Client(base_url=llm["base_url"], transport=transport, trust_env=False,
                                    timeout=llm["first_token_timeout_sec"])

    def _request(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        try:
            r = self._client.request(method, path, **kw)
            r.raise_for_status()
            return r.json()
        except httpx.HTTPStatusError as e:
            raise EngineError(f"Ollama がエラーを返しました（{e.response.status_code}）: {e.response.text[:200]}") from e
        except httpx.TransportError as e:
            raise EngineUnavailable(NOT_RUNNING) from e

    def version(self) -> str:
        return self._request("GET", "/api/version")["version"]

    def models(self) -> list[ModelInfo]:
        """翻訳に使えるモデル。この PC の外で動くものと、文章を作れないもの（埋め込み用など）は除く。"""
        return [ModelInfo(m["name"], round(m["size"] / 1e9, 1)) for m in self._tags()
                if not is_remote(m) and "completion" in m.get("capabilities", ["completion"])]

    def _tags(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/tags")["models"]

    def require_local(self) -> None:
        """モデルがこの PC の外で動くものなら、文を送る前にやめる。"""
        if not self._is_local:
            if any(m["name"] == self._cfg["model"] and is_remote(m) for m in self._tags()):
                raise EngineError(f"{self._cfg['model']} はこの PC の外で動くモデルなので使えません。別のモデルを選んでください")
            self._is_local = True

    def _loaded(self) -> set[str]:
        return {m["name"] for m in self._request("GET", "/api/ps")["models"]}

    def is_loaded(self) -> bool:
        return self._cfg["model"] in self._loaded()

    def thinking(self) -> dict[str, Any]:
        """モデルが受け付ける think の値と既定値。考えないモデルなら空。"""
        return self._request("POST", "/api/show", json={"model": self._cfg["model"]}).get("thinking") or {}

    def warm_up(self, timeout_sec: float) -> None:
        """モデルを載せ、1トークンだけ作らせる。載せるだけだと、最初の1回が遅いときに本番の訳が時間切れになる。"""
        self.require_local()
        body = self._body([{"role": "user", "content": "Hello."}])
        body["options"]["num_predict"] = 1
        self._request("POST", "/api/chat", timeout=timeout_sec, json=body | {"stream": False})

    def _body(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        c = self._cfg
        if self._think == "auto":
            self._think = choose_think(c["think"], self.thinking().get("values", []))
        body: dict[str, Any] = {
            "model": c["model"], "messages": messages, "stream": True, "keep_alive": c["keep_alive"],
            "options": {k: c[k] for k in ("temperature", "num_ctx", "num_predict")},
        }
        if self._think is not None:
            body["think"] = self._think
        return body

    def unload(self, timeout_sec: float) -> None:
        self._unload(self._cfg["model"], timeout_sec)

    def drop(self, models: Collection[str], timeout_sec: float) -> None:
        # 載っていないモデルに keep_alive = 0 を送ると、わざわざ載せてから降ろすので、先に確かめる
        for name in self._loaded() & set(models) if models else ():
            self._unload(name, timeout_sec)

    def _unload(self, model: str, timeout_sec: float) -> None:
        self._request("POST", "/api/chat", timeout=timeout_sec, json={
            "model": model, "messages": [], "stream": False, "keep_alive": 0})

    def generate(self, messages: list[dict[str, str]]) -> LlmResult:
        c = self._cfg
        self.require_local()
        body = self._body(messages)
        start = time.perf_counter()
        first_token = first_text = None
        text, thinking_chars, last = [], 0, {}
        try:
            with self._client.stream("POST", "/api/chat", json=body) as r:
                if r.is_error:
                    r.read()
                    raise EngineError(f"Ollama がエラーを返しました（{r.status_code}）: {r.text[:200]}")
                for line in r.iter_lines():
                    if not line:
                        continue
                    last = json.loads(line)
                    if "error" in last:
                        raise EngineError(f"Ollama がエラーを返しました: {last['error']}")
                    msg = last.get("message", {})
                    now = time.perf_counter() - start
                    if first_token is None and (msg.get("thinking") or msg.get("content")):
                        first_token = now
                    thinking_chars += len(msg.get("thinking") or "")
                    if msg.get("content"):
                        first_text = now if first_text is None else first_text
                        text.append(msg["content"])
        except httpx.TimeoutException as e:
            raise EngineError(f"翻訳が {c['first_token_timeout_sec']} 秒たっても始まりません") from e
        except httpx.TransportError as e:
            raise EngineUnavailable(NOT_RUNNING) from e
        tokens, dur = last.get("eval_count", 0), last.get("eval_duration", 0)
        return LlmResult("".join(text), first_token, first_text, time.perf_counter() - start, tokens,
                         tokens / dur * 1e9 if dur else 0.0, thinking_chars, last.get("done_reason") == "length")

    def close(self) -> None:
        self._client.close()
