"""Creative routes (docs/CONTRACT_V2.md): placements, the editable image prompt, style kits, backgrounds with a style
mode, per-creative layout (logo anchor, selected placements) and the named-component package.

POST /api/creatives/{id}/background here supersedes the v1 handler in app.py, which must be removed (or this router
included first) because FastAPI serves the first matching route.
"""
from __future__ import annotations

import io
import json
import os
import uuid
import zipfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

router = APIRouter()

APP_DIR = Path(__file__).resolve().parent
PLACEMENTS_DEFAULT = APP_DIR / "static" / "brand" / "placements.json"
BRAND_FILE = APP_DIR / "static" / "brand" / "brand.json"
PLACEMENTS_OVERRIDE = Path(os.getenv("PLACEMENTS_FILE", APP_DIR.parent / "data" / "placements.json"))

LogoAnchor = Literal["top_right", "top_left", "bottom_right", "bottom_left"]
# Named components (Deloitte row 8) and the creative copy field each one reads.
COMPONENT_FIELDS = {"headline": "headline", "body_copy": "subheadline", "cta": "cta", "disclaimer": "footer"}


def _brand() -> dict:
    return json.loads(BRAND_FILE.read_text())


@router.get("/api/placements")
def get_placements():
    cfg = json.loads(PLACEMENTS_DEFAULT.read_text())
    if PLACEMENTS_OVERRIDE.exists():
        cfg.update(json.loads(PLACEMENTS_OVERRIDE.read_text()))
    return cfg


# ---------- image prompt template ----------

class ImagePromptIn(BaseModel):
    guidance: str


@router.get("/api/config/image-prompt")
def get_image_prompt():
    from campaign_core import art_direction

    return {**art_direction.current_image_prompt(), "mandatory_editable": False}


@router.put("/api/config/image-prompt")
def put_image_prompt(req: ImagePromptIn):
    """Saves the editable guidance only. The mandatory brand-safety rules are fixed in code."""
    from campaign_core import art_direction

    return {**art_direction.save_image_prompt(req.guidance), "mandatory_editable": False}


# ---------- style kits ----------

@router.post("/api/style-kits/analyze")
def analyze_style_kit(name: str = Form(""), files: list[UploadFile] = File(...)):
    from campaign_core import style_kit
    from campaign_core.storage import get_store

    images = [f.file.read() for f in files][: style_kit.MAX_IMAGES]
    if not images:
        raise HTTPException(400, "upload at least one reference image")
    kit_id = style_kit.new_kit_id()
    store, paths = get_store(), []
    for i, (f, data) in enumerate(zip(files, images)):
        ext = Path(f.filename or "").suffix.lower() if Path(f.filename or "").suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else ".png"
        path = f"{style_kit.image_dir(kit_id)}/ref_{i + 1}{ext}"
        store.write_file(path, data)
        paths.append(path)
    try:
        descriptors = style_kit.analyze(images)
    except Exception as exc:
        raise HTTPException(502, f"style analysis failed: {exc}")
    kit = {"kit_id": kit_id, "name": name.strip() or kit_id, "descriptors": descriptors, "image_paths": paths}
    style_kit.save_fallback(kit)
    return kit


# ---------- backgrounds ----------

class BackgroundRequest(BaseModel):
    fast: bool = False
    art_direction: str | None = None
    mode: Literal["house", "blend", "supersede"] = "house"
    reference_kit_id: str | None = None
    scene_path: str | None = None  # supersede with an uploaded image used as the scene, no generation


@router.post("/api/creatives/{creative_id}/background")
def generate_background(creative_id: str, req: BackgroundRequest):
    import app as main
    from campaign_core import style_kit
    from campaign_core.runs import registry
    from campaign_core.storage import get_store, is_volume_path, volume_path

    creative = main._find_creative(creative_id)
    brief = main._brief(creative.brief_id)
    kit = None
    if req.mode != "house" and not (req.mode == "supersede" and req.scene_path):
        if not req.reference_kit_id:
            raise HTTPException(400, f"mode {req.mode} needs reference_kit_id")
        kit = style_kit.load(req.reference_kit_id)
        if kit is None:
            raise HTTPException(404, f"style kit {req.reference_kit_id} not found")
    if req.scene_path and not is_volume_path(req.scene_path):
        raise HTTPException(400, "scene_path must be inside the assets volume")

    def work(progress):
        store = get_store()
        if req.mode == "supersede" and req.scene_path:
            progress("using the uploaded scene")
            png = main.core("image_gen").fit_square(store.read_file(req.scene_path))
            prompt = f"Uploaded scene: {req.scene_path}"
        else:
            progress("writing scene prompt")
            notes = style_kit.style_notes(kit["descriptors"]) if kit else None
            prompt = main.core("art_direction").scene_prompt(brief, creative, art_direction=req.art_direction,
                                                             style_notes=notes, mode=req.mode)
            refs = style_kit.reference_images(kit) if kit and req.mode == "blend" else None
            progress("painting background")
            png, _meta = main.core("image_gen").generate_clean_background(prompt, fast=req.fast, kit_references=refs)
        path = volume_path("backgrounds", brief.brief_id, f"{creative_id}_{uuid.uuid4().hex[:6]}.png")
        progress("saving background")
        store.write_file(path, png)
        updated = creative.model_copy(update={"background_path": path, "scene_prompt": prompt})
        main._put_creative(updated)
        return updated

    return main._started(registry.submit("background", brief.brief_id, work, target=creative_id))


# ---------- per-creative layout ----------

class Layout(BaseModel):
    logo_anchor: LogoAnchor = "top_right"
    placements: list[str] = ["mms"]


def _layout_path(creative_id: str) -> str:
    from campaign_core.storage import volume_path

    return volume_path("layouts", f"{creative_id}.json")


def read_layout(creative_id: str) -> Layout:
    from campaign_core.storage import get_store

    try:
        return Layout.model_validate_json(get_store().read_file(_layout_path(creative_id)))
    except FileNotFoundError:
        return Layout()


@router.get("/api/creatives/{creative_id}/layout", response_model=Layout)
def get_layout(creative_id: str):
    return read_layout(creative_id)


@router.put("/api/creatives/{creative_id}/layout", response_model=Layout)
def put_layout(creative_id: str, layout: Layout):
    from campaign_core.storage import get_store

    known = {p["id"] for p in get_placements()["placements"]}
    unknown = sorted(set(layout.placements) - known)
    if unknown:
        raise HTTPException(400, f"unknown placements: {', '.join(unknown)}")
    get_store().write_file(_layout_path(creative_id), layout.model_dump_json().encode())
    return layout


# ---------- package ----------

def component_texts(creative, language: str) -> dict[str, str]:
    copy = getattr(creative, f"copy_{language}") or getattr(creative, "copy_th") or getattr(creative, "copy_en")
    data = copy.model_dump() if copy else {}
    return {name: str(data.get(field) or "") for name, field in COMPONENT_FIELDS.items()}


def manifest(creative, language: str, layout: Layout, placement_files: dict[str, str]) -> dict:
    brand = _brand()
    return {
        "creative_id": creative.creative_id,
        "language": language,
        "components": {
            "background_image": {"file": "background.png", "editable": True, "source": creative.background_path},
            "headline": {"file": "headline.txt", "editable": True},
            "body_copy": {"file": "body.txt", "editable": True},
            "cta": {"file": "cta.txt", "editable": True},
            "brand_logo": {"file": "logo.png", "editable": False, "locked": True, "anchor": layout.logo_anchor,
                           "clear_space_ratio": brand.get("clear_space_ratio", 0.25)},
            "disclaimer": {"file": "disclaimer.txt", "editable": True},
        },
        "placements": placement_files,
    }


@router.get("/api/creatives/{creative_id}/package")
def get_package(creative_id: str, language: Literal["th", "en"] = "th"):
    """Named components and manifest. Placement PNGs need the browser's Thai text shaping, so the Creatives page
    builds the full package (with one PNG per selected placement) client-side; this server zip carries the rest."""
    import app as main
    from campaign_core.storage import get_store

    creative = main._find_creative(creative_id)
    layout = read_layout(creative_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        texts = component_texts(creative, language)
        z.writestr("headline.txt", texts["headline"])
        z.writestr("body.txt", texts["body_copy"])
        z.writestr("cta.txt", texts["cta"])
        z.writestr("disclaimer.txt", texts["disclaimer"])
        z.writestr("logo.png", (APP_DIR / "static" / "brand" / _brand()["logo"]).read_bytes())
        if creative.background_path:
            try:
                z.writestr("background.png", get_store().read_file(creative.background_path))
            except FileNotFoundError:
                pass
        doc = manifest(creative, language, layout, {p: f"placements/{p}.png (rendered in the browser)" for p in layout.placements})
        z.writestr("manifest.json", json.dumps(doc, ensure_ascii=False, indent=2))
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{creative.file_stem}_{language}_package.zip"'})
