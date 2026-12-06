"""Secure, modular FambisAi integration layer.

All calls are server-side. The API key never leaves the Flask process. Every
response is logged from real gateway data; failures are logged rather than hidden.
Documentation: https://api.caimex.ai/
"""
from __future__ import annotations

import json
import time
from typing import Any

import requests

from ..extensions import db
from ..models import utcnow
from ..services.audit import log_ai_usage

RETRYABLE = {408, 429, 500, 502, 503, 504}


class CaimexError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


class CaimexClient:
    """Thin OpenAI-compatible client for the FambisAi gateway."""

    def __init__(self, app=None):
        cfg = app.config if app else None
        self.api_key = (cfg.get("CAIMEX_API_KEY", "") if cfg else "").strip()
        self.base_url = (cfg.get("CAIMEX_BASE_URL", "https://api.caimex.ai/v1") if cfg else "https://api.caimex.ai/v1").rstrip("/")
        self.chat_model = cfg.get("CAIMEX_CHAT_MODEL", "caimex/auto") if cfg else "caimex/auto"
        self.embedding_model = cfg.get("CAIMEX_EMBEDDING_MODEL", "bge-m3") if cfg else "bge-m3"
        self.rerank_model = cfg.get("CAIMEX_RERANK_MODEL", "bge-reranker-v2-m3") if cfg else "bge-reranker-v2-m3"
        self.timeout = int(cfg.get("CAIMEX_TIMEOUT", 30)) if cfg else 30
        self.max_retries = int(cfg.get("CAIMEX_MAX_RETRIES", 2)) if cfg else 2
        self._catalog_cache: tuple[float, list[dict]] | None = None
        self.session = requests.Session()

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Vouch/1.0 (FambisAi integration)",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _request(
        self,
        endpoint: str,
        payload: dict | None,
        *,
        operation: str,
        user_id: int | None = None,
        business_id: int | None = None,
        allow_unauthenticated: bool = False,
        method: str = "POST",
    ) -> dict:
        url = f"{self.base_url}{endpoint}"
        if not self.configured and not allow_unauthenticated:
            msg = "FambisAi is not configured. Set CAIMEX_API_KEY on the server to enable AI features."
            log_ai_usage(endpoint=endpoint, operation=operation, model="", status="unconfigured",
                         error=msg, user_id=user_id, business_id=business_id)
            raise CaimexError(msg)

        headers = self._headers() if self.configured else {"Content-Type": "application/json"}
        started = time.monotonic()
        last_error = "unknown error"
        last_status: int | None = None

        for attempt in range(self.max_retries + 1):
            try:
                response = self.session.request(
                    method, url, headers=headers, json=payload, timeout=self.timeout
                )
                last_status = response.status_code
                if response.ok:
                    data = response.json()
                    usage = data.get("usage") or {}
                    routing = data.get("caimex_routing") or {}
                    served = (
                        routing.get("served_model")
                        or routing.get("served")
                        or data.get("model")
                        or (payload or {}).get("model", "")
                    )
                    latency = int((time.monotonic() - started) * 1000)
                    log_ai_usage(
                        endpoint=endpoint,
                        operation=operation,
                        model=str((payload or {}).get("model", "")),
                        served_model=str(served),
                        prompt_tokens=int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0),
                        completion_tokens=int(usage.get("completion_tokens") or usage.get("output_tokens") or 0),
                        cost=float(usage.get("cost") or 0.0),
                        latency_ms=latency,
                        request_id=response.headers.get("x-request-id", ""),
                        user_id=user_id,
                        business_id=business_id,
                    )
                    return data

                try:
                    body = response.json()
                    err = body.get("error", body)
                    message = err.get("message") if isinstance(err, dict) else str(err)
                    code = err.get("code", "") if isinstance(err, dict) else ""
                except ValueError:
                    message, code = response.text[:300], ""
                last_error = f"{message or response.reason} ({code or response.status_code})"

                if response.status_code not in RETRYABLE or attempt == self.max_retries:
                    log_ai_usage(endpoint=endpoint, operation=operation,
                                 model=str((payload or {}).get("model", "")), status="error",
                                 error=last_error, latency_ms=int((time.monotonic() - started) * 1000),
                                 user_id=user_id, business_id=business_id)
                    raise CaimexError(last_error, response.status_code, code)

                delay = min(2 ** attempt * 0.5, 4.0)
                try:
                    retry_after = float(response.headers.get("Retry-After", 0) or 0)
                    delay = max(delay, min(retry_after, 10.0))
                except ValueError:
                    pass
                time.sleep(delay)
            except requests.RequestException as exc:
                last_error = f"Network error: {exc}"
                if attempt == self.max_retries:
                    log_ai_usage(endpoint=endpoint, operation=operation,
                                 model=str((payload or {}).get("model", "")), status="error",
                                 error=last_error, latency_ms=int((time.monotonic() - started) * 1000),
                                 user_id=user_id, business_id=business_id)
                    raise CaimexError(last_error) from exc
                time.sleep(min(2 ** attempt * 0.5, 4.0))

        raise CaimexError(last_error, last_status)

    # ---------------- model discovery ----------------
    def list_models(self, kind: str | None = None, refresh: bool = False) -> list[dict]:
        if refresh or self._catalog_cache is None or time.time() - self._catalog_cache[0] > 3600:
            data = self._request(
                "/models",
                None,
                operation="models.list",
                allow_unauthenticated=True,
                method="GET",
            )
            self._catalog_cache = (time.time(), data.get("data", []))
        models = self._catalog_cache[1]
        if kind:
            wanted = {k.strip() for k in kind.split(",") if k.strip()}
            models = [
                m for m in models
                if wanted.intersection({m.get("kind"), *(m.get("also_kinds") or [])})
            ]
        return models

    def model_exists(self, model_id: str) -> bool:
        try:
            return any(m.get("id") == model_id for m in self.list_models())
        except CaimexError:
            return False

    def resolve_model(self, preferred: str, kind: str | None = None) -> str:
        """Use the configured model when the catalog supports it; otherwise pick a
        documented model with the required capability."""
        if not preferred:
            preferred = "caimex/auto"
        if preferred == "caimex/auto":
            return preferred
        try:
            models = self.list_models(kind) if kind else self.list_models()
        except CaimexError:
            return preferred
        for m in models:
            if m.get("id") == preferred:
                return preferred
        if kind:
            for m in models:
                if kind == "embedding" and "embeddings" in (m.get("capabilities") or []):
                    return m["id"]
                if kind == "rerank" and "rerank" in (m.get("capabilities") or []):
                    return m["id"]
                if kind == "chat" and "chat" in (m.get("capabilities") or []) and not m.get("kind") in {"embedding", "rerank"}:
                    return m["id"]
        return preferred

    # ---------------- chat ----------------
    def chat(
        self,
        messages: list[dict],
        *,
        operation: str,
        model: str | None = None,
        response_format: dict | None = None,
        temperature: float = 0.1,
        max_tokens: int | None = None,
        user_id: int | None = None,
        business_id: int | None = None,
    ) -> dict:
        payload: dict[str, Any] = {
            "model": model or self.resolve_model(self.chat_model, "chat"),
            "messages": messages,
            "temperature": temperature,
            "retry": {"max_attempts": 1, "backoff_ms": 500, "on": [429, 500, 502, 503, 504]},
        }
        if response_format:
            payload["response_format"] = response_format
        if max_tokens:
            payload["max_tokens"] = max_tokens
        data = self._request("/chat/completions", payload, operation=operation,
                             user_id=user_id, business_id=business_id)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise CaimexError("FambisAi returned a response without message content") from exc
        routing = data.get("caimex_routing") or {}
        return {
            "content": content or "",
            "raw": data,
            "model": payload["model"],
            "served_model": routing.get("served_model") or data.get("model") or payload["model"],
            "usage": data.get("usage") or {},
        }

    def chat_json_result(
        self,
        system: str,
        user: str,
        *,
        operation: str,
        model: str | None = None,
        user_id: int | None = None,
        business_id: int | None = None,
        max_tokens: int | None = None,
    ) -> dict:
        """Request JSON mode, then retry once with a corrective prompt if parsing fails.

        Returns the parsed object together with real gateway metadata.
        """
        payload_messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        kwargs = dict(operation=operation, model=model, user_id=user_id, business_id=business_id,
                      response_format={"type": "json_object"}, max_tokens=max_tokens)
        try:
            result = self.chat(payload_messages, **kwargs)
        except CaimexError as exc:
            # Some models advertise chat but not JSON mode. Retry without the
            # response_format hint and rely on the prompt + validator instead.
            if exc.status == 400 and kwargs.get("response_format"):
                kwargs["response_format"] = None
                result = self.chat(payload_messages, **kwargs)
            else:
                raise
        try:
            data = _parse_json_object(result["content"])
        except ValueError:
            corrected = payload_messages + [
                {"role": "user", "content": "Your previous reply was not valid JSON. "
                 "Reply with a single valid JSON object only, no prose and no markdown fences."}
            ]
            result = self.chat(corrected, **kwargs)
            data = _parse_json_object(result["content"])
        return {
            "data": data,
            "model": result["model"],
            "served_model": result["served_model"],
            "raw": result["raw"],
        }

    def chat_json(self, system: str, user: str, **kwargs) -> dict:
        return self.chat_json_result(system, user, **kwargs)["data"]

    # ---------------- embeddings & rerank ----------------
    def embeddings(self, texts: list[str], *, user_id=None, business_id=None) -> list[list[float]]:
        if not texts:
            return []
        model = self.resolve_model(self.embedding_model, "embedding")
        data = self._request("/embeddings", {"model": model, "input": texts},
                             operation="embeddings", user_id=user_id, business_id=business_id)
        try:
            rows = sorted(data["data"], key=lambda r: r.get("index", 0))
            return [list(r["embedding"]) for r in rows]
        except (KeyError, TypeError) as exc:
            raise CaimexError("FambisAi returned malformed embeddings") from exc

    def rerank(self, query: str, documents: list[str], top_n: int | None = None,
               *, user_id=None, business_id=None) -> list[dict]:
        if not documents:
            return []
        model = self.resolve_model(self.rerank_model, "rerank")
        payload: dict[str, Any] = {"model": model, "query": query, "documents": documents}
        if top_n:
            payload["top_n"] = top_n
        data = self._request("/rerank", payload, operation="rerank",
                             user_id=user_id, business_id=business_id)
        try:
            return data.get("results", [])
        except (KeyError, TypeError) as exc:
            raise CaimexError("FambisAi returned malformed rerank results") from exc

    def decisions(self, state: str | dict, questions: dict, *, model: str | None = None,
                  user_id=None, business_id=None) -> dict:
        payload = {"state": state, "questions": questions}
        # The gateway's decisions default model may not be enabled on this key.
        payload["model"] = model or self.chat_model or "caimex/auto"
        data = self._request("/decisions", payload, operation="decisions",
                             user_id=user_id, business_id=business_id)
        return data.get("answers", {})

    def status(self) -> dict:
        if not self.configured:
            return {"configured": False, "reachable": False, "detail": "API key not configured"}
        try:
            models = self.list_models(refresh=True)
            chat_ok = self.model_exists(self.chat_model)
            return {
                "configured": True,
                "reachable": True,
                "model_count": len(models),
                "chat_model_configured": self.chat_model,
                "chat_model_available": chat_ok,
                "embedding_model": self.embedding_model,
                "rerank_model": self.rerank_model,
            }
        except CaimexError as exc:
            return {"configured": True, "reachable": False, "detail": str(exc)}


def _parse_json_object(content: str) -> dict:
    text = (content or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("Not valid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("JSON response must be an object")
    return value


_client: CaimexClient | None = None


def get_client() -> CaimexClient:
    global _client
    from flask import current_app

    cfg = current_app.config
    api_key = (cfg.get("CAIMEX_API_KEY", "") or "").strip()
    if _client is None:
        _client = CaimexClient(current_app)
    elif not _client.api_key and api_key:
        # A keyless client was cached before the key was available — rebuild it
        # so requests carry the Authorization header. (Leaves injected test
        # doubles and explicit clients untouched.)
        _client = CaimexClient(current_app)
    return _client
