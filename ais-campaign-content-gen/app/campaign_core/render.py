"""The server renderer entry point: render(spec) -> PNG bytes for one creative in one language.

The campaign_run job's render task calls only this function. The implementation comes from the `renderer` package
(branch prod-renderer) when it is importable and exports `render`; until then every call raises NotImplementedError.
The browser renderer stays the preview path either way.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .models import Creative, CreativeLanguage

# Creative fields a rendered PNG depends on. Changing any of them makes the PNG and its Brand QA verdict stale.
RENDER_INPUT_FIELDS = ("background_path", "copy_th", "copy_en", "template", "theme")


@dataclass(frozen=True)
class RenderSpec:
    brief_id: str
    creative: Creative
    language: CreativeLanguage


def _missing(spec: RenderSpec) -> bytes:
    raise NotImplementedError(
        f"no server renderer: cannot render {spec.creative.creative_id} ({spec.language}). The render task needs "
        "renderer.render(spec) -> png from branch prod-renderer; until it merges, render creatives in the browser "
        "(POST /api/creatives/{id}/render) or run with RUNNER unset.")


def _load() -> Callable[[RenderSpec], bytes]:
    try:
        from renderer import render as impl
    except ImportError:
        return _missing

    def render_spec(spec: RenderSpec) -> bytes:
        return impl({"brief_id": spec.brief_id, "creative": spec.creative.model_dump(mode="json"), "language": spec.language})

    return render_spec


render: Callable[[RenderSpec], bytes] = _load()
