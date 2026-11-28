"""Text-free 1040x1040 background images from Databricks-hosted Gemini image endpoints."""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import time
from functools import cache

from PIL import Image

log = logging.getLogger(__name__)

SIZE = 1040
TIMEOUT_S = 120
RETRY_DELAYS_S = (2, 5, 12)

LEAK_RETRY_SUFFIX = (
    "\n\nThe previous attempt contained visible text or symbols. This time the image must contain zero characters of "
    "any script, zero digits, zero logos, and every screen and surface must be blank."
)

REFERENCE_INSTRUCTION = (
    "The attached image is a finished AIS advert, given only as a STYLE reference for colour palette, lighting, "
    "casting and photographic mood. Do not copy its layout, text, numbers, logos, boxes or buttons. Paint a new "
    "scene from the description below."
)

KIT_REFERENCE_INSTRUCTION = (
    "The attached images are style-kit references chosen by the user. Match their colour palette, lighting, "
    "composition feel, subject styling and mood. Do not copy any text, logos, brand marks or UI from them, and do "
    "not reproduce the exact people or layout. Paint a new scene from the description below."
)
MAX_KIT_REFERENCES = 2


def image_model(fast: bool) -> str:
    if fast:
        return os.getenv("IMAGE_MODEL_FAST", "databricks-gemini-3-1-flash-image")
    return os.getenv("IMAGE_MODEL", "databricks-gemini-3-pro-image")


def vision_model() -> str:
    return os.getenv("VISION_MODEL", os.getenv("JUDGE_MODEL", "databricks-gemini-3-8-flash"))


@cache
def _client():
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient().serving_endpoints.get_open_ai_client(timeout=TIMEOUT_S, max_retries=0)


def _retryable(exc: Exception) -> bool:
    import openai

    if isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError)):
        return True
    return isinstance(exc, openai.APIStatusError) and (exc.status_code == 429 or exc.status_code >= 500)


def _chat(model: str, content: list[dict], **extra):
    for attempt, delay in enumerate((*RETRY_DELAYS_S, None)):
        try:
            return _client().chat.completions.create(
                model=model, messages=[{"role": "user", "content": content}], timeout=TIMEOUT_S, **extra
            )
        except Exception as exc:
            if delay is None or not _retryable(exc):
                raise
            log.warning("%s attempt %d failed (%s), retrying in %ss", model, attempt + 1, exc, delay)
            time.sleep(delay)


def _parts(message) -> list[dict]:
    content = message.content
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [p if isinstance(p, dict) else p.model_dump() for p in content or []]


def _data_url(img: bytes) -> str:
    mime = "image/jpeg" if img[:2] == b"\xff\xd8" else "image/png"
    return f"data:{mime};base64,{base64.b64encode(img).decode()}"


def fit_square(img_bytes: bytes, size: int = SIZE) -> bytes:
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    side = min(img.size)
    left, top = (img.width - side) // 2, (img.height - side) // 2
    img = img.crop((left, top, left + side, top + side)).resize((size, size), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def generate_background(prompt: str, *, fast: bool = False, reference_png: bytes | None = None,
                        kit_references: list[bytes] | None = None) -> bytes:
    """One image call; returns a 1040x1040 PNG. kit_references: up to 2 style-kit images (blend mode)."""
    model = image_model(fast)
    content: list[dict] = []
    if reference_png is not None:
        content += [
            {"type": "text", "text": REFERENCE_INSTRUCTION},
            {"type": "image_url", "image_url": {"url": _data_url(reference_png)}},
        ]
    if kit_references:
        content.append({"type": "text", "text": KIT_REFERENCE_INSTRUCTION})
        content += [{"type": "image_url", "image_url": {"url": _data_url(img)}} for img in kit_references[:MAX_KIT_REFERENCES]]
    content.append({"type": "text", "text": prompt})
    resp = _chat(model, content, extra_body={"image_config": {"aspect_ratio": "1:1"}})
    for part in _parts(resp.choices[0].message):
        if part.get("type") == "image_url":
            return fit_square(base64.b64decode(part["image_url"]["url"].split(",", 1)[1]))
    texts = " ".join(p.get("text", "") for p in _parts(resp.choices[0].message))
    raise RuntimeError(f"{model} returned no image: {texts[:300]!r}")


_LEAK_QUESTION = (
    "You are checking a background photo for an advert. Text will be added later, so the photo itself must have none. "
    "Look carefully, including phone screens, clothing, signs, buildings and floating objects. Does the image contain "
    "ANY legible or pseudo text, letters, digits, logos, brand marks, app icons or watermarks? Plain glossy spheres, "
    "blank screens and abstract light streaks do not count. Answer only JSON: "
    '{"has_text": true|false, "where": "<short description or empty>"}'
)


def check_text_leak(png: bytes) -> dict:
    """Vision check; returns {"has_text": bool, "where": str}."""
    resp = _chat(
        vision_model(),
        [{"type": "text", "text": _LEAK_QUESTION}, {"type": "image_url", "image_url": {"url": _data_url(png)}}],
    )
    text = "".join(p.get("text", "") for p in _parts(resp.choices[0].message))
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError(f"leak check returned no JSON: {text[:200]!r}")
    verdict = json.loads(match.group(0))
    return {"has_text": bool(verdict.get("has_text")), "where": str(verdict.get("where") or "")}


def detect_text_leak(png: bytes) -> bool:
    return check_text_leak(png)["has_text"]


def generate_clean_background(prompt: str, *, fast: bool = False,
                              kit_references: list[bytes] | None = None) -> tuple[bytes, dict]:
    """Generate, vision-check for text, regenerate once on a leak.

    Returns the last image plus metadata. A failed leak check is recorded as None and does not block.
    """
    started = time.monotonic()
    meta: dict = {"model": image_model(fast), "kit_references": len(kit_references or []), "attempts": 0, "leaks": [], "leak_where": [], "attempt_seconds": []}
    png = b""
    for current in (prompt, prompt + LEAK_RETRY_SUFFIX):
        t0 = time.monotonic()
        png = generate_background(current, fast=fast, kit_references=kit_references)
        meta["attempts"] += 1
        meta["attempt_seconds"].append(round(time.monotonic() - t0, 1))
        try:
            verdict = check_text_leak(png)
        except Exception as exc:
            log.warning("leak check failed: %s", exc)
            verdict = {"has_text": None, "where": f"check failed: {exc}"}
        meta["leaks"].append(verdict["has_text"])
        meta["leak_where"].append(verdict["where"])
        if not verdict["has_text"]:
            break
    meta["seconds"] = round(time.monotonic() - started, 1)
    return png, meta
