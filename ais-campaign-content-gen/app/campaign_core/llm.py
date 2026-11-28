from __future__ import annotations

import contextvars
import json
import logging
import os
import time
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable, Iterable, TypeVar

from openai import BadRequestError
from pydantic import BaseModel, ValidationError

from .models import Usage

log = logging.getLogger(__name__)
COPY_MODEL = os.environ.get("COPY_MODEL", "databricks-claude-opus-5-5")
JUDGE_MODEL = os.environ.get("JUDGE_MODEL", "databricks-gemini-3-8-flash")
MAX_CONCURRENT_CALLS = int(os.environ.get("LLM_MAX_CONCURRENCY", "16"))
# Claude endpoints think adaptively and bill hidden thinking as completion tokens; "low" cut a journey call from
# 26 s / 3004 tokens to 9 s / 1075 tokens. Empty string leaves the endpoint default.
CLAUDE_EFFORT = os.environ.get("LLM_EFFORT", "low")
MAX_TOKENS = 16000
MAX_TOKENS_ON_LENGTH = 32000

M = TypeVar("M", bound=BaseModel)
T = TypeVar("T")
R = TypeVar("R")

try:
    import mlflow

    from . import tracing_health

    tracing_health.install()
except ImportError:
    mlflow = None
    log.warning("mlflow is not importable; LLM calls will not be traced")


def _traced(fn):
    return mlflow.trace(span_type="LLM")(fn) if mlflow else fn


@contextmanager
def trace_run(name: str, **tags: str):
    """Root span for one unit of work, so every LLM call inside it, on any ContextPool thread, joins one trace."""
    if mlflow is None:
        yield
        return
    tags = {k: v for k, v in tags.items() if v}
    with mlflow.start_span(name=name, span_type="CHAIN", attributes=tags):
        mlflow.update_current_trace(tags=tags)
        yield


class ContextPool(ThreadPoolExecutor):
    """Runs each task in a copy of the submitter's contextvars, which carry the active trace span."""

    def submit(self, fn, /, *args, **kwargs):
        return super().submit(contextvars.copy_context().run, fn, *args, **kwargs)


@lru_cache(maxsize=1)
def get_client():
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient().serving_endpoints.get_open_ai_client()


@dataclass
class _Capabilities:
    structured_output: bool = True
    temperature: bool = True


_capabilities: dict[str, _Capabilities] = {}
_capabilities_lock = threading.Lock()
_call_slots = threading.BoundedSemaphore(MAX_CONCURRENT_CALLS)


@dataclass
class UsageTally:
    """Token and call counts for one unit of work (a plan), summed across threads."""

    calls: int = 0
    prompt: int = 0
    completion: int = 0
    reasoning: int = 0
    cache_read: int = 0
    cache_write: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, usage) -> None:
        u = usage.model_dump() if usage is not None else {}
        with self._lock:
            self.calls += 1
            self.prompt += u.get("prompt_tokens") or 0
            self.completion += u.get("completion_tokens") or 0
            self.reasoning += (u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
            self.cache_read += u.get("cache_read_input_tokens") or 0
            self.cache_write += u.get("cache_creation_input_tokens") or 0

    def usage(self) -> Usage:
        with self._lock:
            return Usage(calls=self.calls, prompt_tokens=self.prompt, completion_tokens=self.completion)

    def __str__(self) -> str:
        return (f"{self.calls} calls, {self.prompt} prompt + {self.completion} completion tokens "
                f"({self.reasoning} reasoning; prompt cache {self.cache_read} read, {self.cache_write} written)")


def _capabilities_for(model: str) -> _Capabilities:
    with _capabilities_lock:
        return _capabilities.setdefault(model, _Capabilities())


class LLMOutputError(RuntimeError):
    pass


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def _extract_json(text: str) -> str:
    text = _FENCE.sub("", text.strip())
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise LLMOutputError(f"no JSON object in model output: {text[:200]!r}")
    return text[start : end + 1]


def _json_instructions(schema: type[BaseModel]) -> str:
    return (
        "\n\nRespond with ONE JSON object and nothing else: no prose, no markdown fences. "
        "It must validate against this JSON Schema:\n" + json.dumps(schema.model_json_schema(), ensure_ascii=False)
    )


def _strict_schema(schema: type[BaseModel]) -> dict:
    s = schema.model_json_schema()
    for obj in [s, *s.get("$defs", {}).values()]:
        if obj.get("type") == "object":
            obj["additionalProperties"] = False
    return s


def _system_content(model: str, system: str) -> str | list[dict]:
    """Claude endpoints cache a prefix only when it is marked; byte-identical systems then read from the cache."""
    if "claude" in model:
        return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    return system


def _complete(model: str, system: str, convo: list[dict], schema: type[BaseModel], temperature: float | None,
              tally: UsageTally | None = None) -> str:
    caps = _capabilities_for(model)
    max_tokens = MAX_TOKENS
    while True:
        structured, send_temperature = caps.structured_output, temperature is not None and caps.temperature
        sys_prompt = system if structured else system + _json_instructions(schema)
        kwargs: dict = {
            "model": model,
            "messages": [{"role": "system", "content": _system_content(model, sys_prompt)}, *convo],
            "max_tokens": max_tokens,
        }
        if send_temperature:
            kwargs["temperature"] = temperature
        if CLAUDE_EFFORT and "claude" in model:
            kwargs["extra_body"] = {"output_config": {"effort": CLAUDE_EFFORT}}
        if structured:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": _strict_schema(schema), "strict": True},
            }
        try:
            with _call_slots:
                started = time.monotonic()
                resp = get_client().chat.completions.create(**kwargs)
        except BadRequestError as e:
            msg = str(e)
            if structured and "Structured output is not supported" in msg:
                caps.structured_output = False
                continue
            if send_temperature and "temperature" in msg:
                caps.temperature = False
                continue
            raise
        if tally is not None:
            tally.add(resp.usage)
        choice = resp.choices[0]
        log.info("%s %s %.1fs %s tokens out, %s", model, schema.__name__, time.monotonic() - started,
                 getattr(resp.usage, "completion_tokens", "?"), choice.finish_reason)
        if choice.finish_reason == "length":
            if max_tokens < MAX_TOKENS_ON_LENGTH:
                max_tokens = MAX_TOKENS_ON_LENGTH
                continue
            raise LLMOutputError(f"{model} hit max_tokens={max_tokens} before finishing its answer")
        return _text_of(choice.message.content)


@_traced
def chat_json(model: str, system: str, user: str, schema: type[M], temperature: float | None = None,
              tally: UsageTally | None = None) -> M:
    """One JSON-object completion parsed into `schema`.

    Uses response_format json_schema where the endpoint supports it; otherwise appends the schema to the
    system prompt. A reply that fails to parse gets one retry with the parse error shown to the model.
    """
    convo = [{"role": "user", "content": user}]
    text = _complete(model, system, convo, schema, temperature, tally)
    try:
        return schema.model_validate_json(_extract_json(text))
    except (ValidationError, LLMOutputError) as first_error:
        convo += [
            {"role": "assistant", "content": text or "(empty)"},
            {
                "role": "user",
                "content": f"That reply did not parse: {str(first_error)[:1500]}\nReturn the corrected JSON object only.",
            },
        ]
        text = _complete(model, system, convo, schema, temperature, tally)
        try:
            return schema.model_validate_json(_extract_json(text))
        except (ValidationError, LLMOutputError) as e:
            raise LLMOutputError(f"{model} returned unparseable output twice: {e}") from e


def fan_out(fn: Callable[[T], R], items: Iterable[T], max_workers: int = MAX_CONCURRENT_CALLS) -> list[R]:
    """Run fn over items on a thread pool and return results in input order. The first exception propagates."""
    items = list(items)
    if len(items) <= 1:
        return [fn(i) for i in items]
    with ContextPool(max_workers=min(max_workers, len(items))) as pool:
        return list(pool.map(fn, items))
