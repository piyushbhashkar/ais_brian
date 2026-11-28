"""Style kits: reference images plus vision-extracted descriptors that steer background generation.

A kit is {kit_id, name, descriptors: {palette, lighting, composition, subject_styling, mood}, image_paths}.
Images live in the assets volume under style_kits/<kit_id>/. The kit record is saved in Lakebase through
POST /api/style-kits; style_kits/<kit_id>/kit.json in the volume is the fallback copy, written on analyze.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any

log = logging.getLogger(__name__)

DESCRIPTOR_KEYS = ("palette", "lighting", "composition", "subject_styling", "mood")
MAX_IMAGES = 6

_QUESTION = (
    "You are an art director. These reference images define a visual style for mobile-operator adverts. Describe the "
    "shared style so an image model can reproduce it on a new scene. Ignore any text, logos and brand marks in the "
    "images and never mention brand names. Answer only JSON with these string keys: "
    '{"palette": "<main colours and saturation>", "lighting": "<light quality, direction, contrast>", '
    '"composition": "<framing, camera distance, subject placement>", '
    '"subject_styling": "<people: age, styling, wardrobe; or objects>", "mood": "<overall feel>"}'
)


def new_kit_id() -> str:
    return f"kit-{uuid.uuid4().hex[:8]}"


def image_dir(kit_id: str) -> str:
    from .storage import volume_path

    return volume_path("style_kits", kit_id)


def parse_descriptors(text: str) -> dict[str, str]:
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError(f"style analysis returned no JSON: {text[:200]!r}")
    raw = json.loads(match.group(0))
    return {k: " ".join(str(raw.get(k) or "").split()) for k in DESCRIPTOR_KEYS}


def analyze(images: list[bytes]) -> dict[str, str]:
    """One vision call over all reference images."""
    from . import image_gen

    content: list[dict] = [{"type": "text", "text": _QUESTION}]
    content += [{"type": "image_url", "image_url": {"url": image_gen._data_url(img)}} for img in images[:MAX_IMAGES]]
    resp = image_gen._chat(image_gen.vision_model(), content)
    text = "".join(p.get("text", "") for p in image_gen._parts(resp.choices[0].message))
    return parse_descriptors(text)


def style_notes(descriptors: dict[str, Any]) -> str:
    """Descriptors as one prompt paragraph, in a fixed key order."""
    label = {"subject_styling": "Subject styling"}
    return " ".join(f"{label.get(k, k.capitalize())}: {descriptors[k]}." for k in DESCRIPTOR_KEYS if descriptors.get(k))


def save_fallback(kit: dict[str, Any]) -> None:
    from .storage import get_store

    get_store().write_file(f"{image_dir(kit['kit_id'])}/kit.json", json.dumps(kit, ensure_ascii=False).encode())


def load(kit_id: str) -> dict[str, Any] | None:
    """Lakebase first (the saved kit), then the volume copy written on analyze."""
    try:
        from . import lakebase

        kit = lakebase.get_style_kit(kit_id)
        if kit:
            return {"kit_id": kit.get("id", kit_id), "name": kit.get("name", ""), "descriptors": kit.get("descriptors") or {},
                    "image_paths": kit.get("image_paths") or []}
    except Exception as exc:
        log.info("lakebase style kit %s unavailable: %s", kit_id, exc)
    from .storage import get_store

    try:
        return json.loads(get_store().read_file(f"{image_dir(kit_id)}/kit.json"))
    except FileNotFoundError:
        return None


def reference_images(kit: dict[str, Any], limit: int = 2) -> list[bytes]:
    from .storage import get_store

    store, out = get_store(), []
    for path in kit.get("image_paths", [])[:limit]:
        try:
            out.append(store.read_file(path))
        except FileNotFoundError:
            log.warning("style kit image missing: %s", path)
    return out
