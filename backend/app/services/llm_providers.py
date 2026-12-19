from __future__ import annotations

import hashlib
import json
import threading
import uuid
from typing import Any, Iterator, Sequence

import httpx
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.messages.tool import tool_call_chunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field

from app.core.config import settings
from app.services.llm_registry import ModelEntry


def _messages_to_openai_dicts(messages: list[BaseMessage]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for msg in messages:
        if isinstance(msg, SystemMessage):
            converted.append({"role": "system", "content": str(msg.content)})
        elif isinstance(msg, HumanMessage):
            converted.append({"role": "user", "content": str(msg.content)})
        elif isinstance(msg, ToolMessage):
            converted.append(
                {
                    "role": "tool",
                    "tool_call_id": msg.tool_call_id,
                    "content": str(msg.content),
                }
            )
        elif isinstance(msg, AIMessage):
            payload: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
            if msg.tool_calls:
                payload["tool_calls"] = [
                    {
                        "id": tc.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": json.dumps(tc.get("args") or {}),
                        },
                    }
                    for tc in msg.tool_calls
                ]
            converted.append(payload)
        else:
            converted.append({"role": "user", "content": str(msg.content)})
    return converted


def _parse_tool_args(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str) and raw_args.strip():
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {"raw": raw_args}
    return {}


class _HTTPStatusError(RuntimeError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class OpenAICompatibleChatModel(BaseChatModel):
    """Lightweight OpenAI-compatible HTTP/SSE adapter for Cloudflare Workers AI & OpenRouter."""

    provider_name: str
    model_name: str
    endpoint_url: str
    api_key: str
    temperature: float = 0.2
    timeout_seconds: float = 30.0
    extra_headers: dict[str, str] = Field(default_factory=dict)
    bound_tools: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return f"{self.provider_name}_openai_compatible"

    def bind_tools(
        self,
        tools: Sequence[Any],
        **kwargs: Any,
    ) -> "OpenAICompatibleChatModel":
        openai_tools = [convert_to_openai_tool(tool) for tool in tools]
        return self.model_copy(update={"bound_tools": openai_tools})

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        headers.update(self.extra_headers)
        return headers

    def _build_payload(self, messages: list[BaseMessage], *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": _messages_to_openai_dicts(messages),
            "temperature": self.temperature,
            "stream": stream,
        }
        if self.bound_tools:
            payload["tools"] = self.bound_tools
            payload["tool_choice"] = "auto"
        return payload

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        payload = self._build_payload(messages, stream=False)
        if stop:
            payload["stop"] = stop

        with httpx.Client(timeout=self.timeout_seconds) as client:
            response = client.post(self.endpoint_url, headers=self._build_headers(), json=payload)

        if response.status_code >= 400:
            raise _HTTPStatusError(
                response.status_code,
                f"{self.provider_name} returned HTTP {response.status_code}: {response.text[:300]}",
            )

        data = response.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"{self.provider_name} returned no choices.")
        message_data = choices[0].get("message") or {}
        content = message_data.get("content") or ""
        raw_tool_calls = message_data.get("tool_calls") or []
        parsed_tool_calls = [
            {
                "id": tc.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                "name": (tc.get("function") or {}).get("name", ""),
                "args": _parse_tool_args((tc.get("function") or {}).get("arguments")),
                "type": "tool_call",
            }
            for tc in raw_tool_calls
            if (tc.get("function") or {}).get("name")
        ]
        ai_message = AIMessage(
            content=content,
            tool_calls=parsed_tool_calls,
            response_metadata={
                "provider": self.provider_name,
                "model_name": data.get("model") or self.model_name,
            },
        )
        return ChatResult(generations=[ChatGeneration(message=ai_message)])

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        payload = self._build_payload(messages, stream=True)
        if stop:
            payload["stop"] = stop

        with httpx.Client(timeout=self.timeout_seconds) as client:
            with client.stream(
                "POST",
                self.endpoint_url,
                headers=self._build_headers(),
                json=payload,
            ) as response:
                if response.status_code >= 400:
                    body = response.read().decode("utf-8", errors="ignore")[:300]
                    raise _HTTPStatusError(
                        response.status_code,
                        f"{self.provider_name} returned HTTP {response.status_code}: {body}",
                    )
                for line in response.iter_lines():
                    if not line:
                        continue
                    if isinstance(line, bytes):
                        line = line.decode("utf-8", errors="ignore")
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        break
                    try:
                        event = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    if "error" in event and isinstance(event["error"], dict):
                        err = event["error"]
                        code = err.get("code") if isinstance(err.get("code"), int) else 502
                        raise _HTTPStatusError(code, str(err.get("message") or "Stream error"))
                    choices = event.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    text_delta = delta.get("content") or ""
                    raw_tool_chunks = delta.get("tool_calls") or []
                    tc_chunks = [
                        tool_call_chunk(
                            name=(tc.get("function") or {}).get("name"),
                            args=(tc.get("function") or {}).get("arguments"),
                            id=tc.get("id"),
                            index=tc.get("index", 0),
                        )
                        for tc in raw_tool_chunks
                    ]
                    if text_delta or tc_chunks:
                        chunk = AIMessageChunk(
                            content=text_delta,
                            tool_call_chunks=tc_chunks,
                            response_metadata={
                                "provider": self.provider_name,
                                "model_name": event.get("model") or self.model_name,
                            },
                        )
                        if run_manager and text_delta:
                            run_manager.on_llm_new_token(text_delta)
                        yield ChatGenerationChunk(message=chunk)


_PROVIDER_MODEL_LOCK = threading.Lock()
_PROVIDER_MODEL_CACHE: dict[tuple[Any, ...], BaseChatModel] = {}
_PROVIDER_MODEL_INIT_COUNT = 0


def get_gemini_afc_disable_config():
    """Return a Google GenAI config object that disables SDK-level AFC."""
    try:
        from google.genai import types

        return types.AutomaticFunctionCallingConfig(disable=True)
    except Exception:
        return None


def _key_fingerprint(value: str | None) -> str:
    if not value:
        return ""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def get_provider_model_cache_stats() -> dict[str, int]:
    return {
        "cached_models": len(_PROVIDER_MODEL_CACHE),
        "init_count": _PROVIDER_MODEL_INIT_COUNT,
    }


def clear_provider_model_cache() -> None:
    global _PROVIDER_MODEL_INIT_COUNT
    with _PROVIDER_MODEL_LOCK:
        _PROVIDER_MODEL_CACHE.clear()
        _PROVIDER_MODEL_INIT_COUNT = 0


def _build_provider_chat_model(
    entry: ModelEntry,
    *,
    temperature: float,
    timeout: float,
) -> BaseChatModel:
    if entry.provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=entry.model_id,
            google_api_key=settings.GEMINI_API_KEY,
            temperature=temperature,
            timeout=timeout,
            max_retries=0,
        )

    if entry.provider == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(
            model=entry.model_id,
            api_key=settings.GROQ_API_KEY,
            temperature=temperature,
            timeout=timeout,
            max_retries=0,
        )

    if entry.provider == "cloudflare":
        base = settings.CLOUDFLARE_AI_BASE_URL.rstrip("/")
        account_id = (settings.CLOUDFLARE_ACCOUNT_ID or "").strip()
        return OpenAICompatibleChatModel(
            provider_name="cloudflare",
            model_name=entry.model_id,
            endpoint_url=f"{base}/accounts/{account_id}/ai/v1/chat/completions",
            api_key=settings.CLOUDFLARE_API_TOKEN or "",
            temperature=temperature,
            timeout_seconds=timeout,
        )

    if entry.provider == "openrouter":
        base = settings.OPENROUTER_BASE_URL.rstrip("/")
        return OpenAICompatibleChatModel(
            provider_name="openrouter",
            model_name=entry.model_id,
            endpoint_url=f"{base}/chat/completions",
            api_key=settings.OPENROUTER_API_KEY or "",
            temperature=temperature,
            timeout_seconds=timeout,
            extra_headers={"X-Title": "Pagetrail"},
        )

    raise ValueError(f"Unsupported LLM provider: {entry.provider}")


def create_provider_chat_model(
    entry: ModelEntry,
    *,
    temperature: float = 0.2,
    timeout_seconds: float | None = None,
) -> BaseChatModel:
    """Return a cached thread-safe LangChain chat model for a verified ModelEntry."""
    global _PROVIDER_MODEL_INIT_COUNT
    timeout = timeout_seconds or settings.LLM_REQUEST_TIMEOUT_SECONDS
    key_map = {
        "gemini": settings.GEMINI_API_KEY,
        "groq": settings.GROQ_API_KEY,
        "cloudflare": f"{settings.CLOUDFLARE_ACCOUNT_ID}:{settings.CLOUDFLARE_API_TOKEN}",
        "openrouter": settings.OPENROUTER_API_KEY,
    }
    cache_key = (
        entry.provider,
        entry.model_id,
        round(float(temperature), 4),
        round(float(timeout), 3),
        _key_fingerprint(key_map.get(entry.provider)),
    )
    cached = _PROVIDER_MODEL_CACHE.get(cache_key)
    if cached is not None:
        return cached
    with _PROVIDER_MODEL_LOCK:
        cached = _PROVIDER_MODEL_CACHE.get(cache_key)
        if cached is not None:
            return cached
        model = _build_provider_chat_model(
            entry,
            temperature=temperature,
            timeout=timeout,
        )
        _PROVIDER_MODEL_CACHE[cache_key] = model
        _PROVIDER_MODEL_INIT_COUNT += 1
        return model

