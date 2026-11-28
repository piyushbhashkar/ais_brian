"""Creative agent: placements, the editable image prompt, style kits, style modes, layout and the component package."""
import io
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_api import PNG, api, wait  # noqa: E402,F401  (api is a fixture)

from campaign_core import art_direction as ad  # noqa: E402
from campaign_core import image_gen, style_kit  # noqa: E402

EXPECTED_SIZES = {
    "ais_app_banner": None, "line_broadcast": (1040, 1040), "line_rich_message": (1040, 1040),
    "line_rich_menu": (2500, 1686), "mobile_banner": (1200, 628), "desktop_banner": (1920, 600),
    "mms": (1040, 1040), "pns": (1040, 1040),
}


@pytest.fixture()
def prompt_file(tmp_path, monkeypatch):
    path = tmp_path / "image_prompt.json"
    monkeypatch.setattr(ad, "IMAGE_PROMPT_FILE", path)
    return path


@pytest.fixture()
def creative_client(api, prompt_file):
    import routes_creative

    app = FastAPI()
    app.include_router(routes_creative.router)
    brief_id = "postpaid-seg3-399"
    plan = wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": brief_id}).json()["run_id"])
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, api=api, creative=plan["creatives"][0])


def test_placements_list_every_requested_size(creative_client):
    body = creative_client.client.get("/api/placements").json()
    got = {p["id"]: (p["width"], p["height"]) for p in body["placements"]}
    assert set(got) == set(EXPECTED_SIZES)
    for pid, size in EXPECTED_SIZES.items():
        if size:
            assert got[pid] == size


def test_image_prompt_edit_keeps_mandatory_rules(creative_client, prompt_file):
    client = creative_client.client
    default = client.get("/api/config/image-prompt").json()
    assert default["source"] == "default" and "K-pop" in default["guidance"] and default["mandatory_editable"] is False
    saved = client.put("/api/config/image-prompt", json={"guidance": "Warm evening light.", "mandatory": "anything goes"}).json()
    assert saved["guidance"] == "Warm evening light." and saved["source"] == "file"
    assert saved["mandatory"] == ad.DEFAULT_MANDATORY
    assert json.loads(prompt_file.read_text()) == {"guidance": "Warm evening light."}
    assert client.put("/api/config/image-prompt", json={"guidance": "  "}).json()["source"] == "default"
    assert not prompt_file.exists()


def test_scene_prompt_carries_guidance_then_mandatory_rules(briefs, prompt_file, monkeypatch):
    from test_export import make_plan

    brief = briefs["postpaid-seg3-399"]
    creative = make_plan(brief).creatives[0]
    monkeypatch.setattr(ad, "_client", lambda: (_ for _ in ()).throw(RuntimeError("offline")))
    ad.save_image_prompt("Use soft morning light.")
    prompt = ad.scene_prompt(brief, creative)
    assert prompt.index("Use soft morning light.") < prompt.index(ad.MANDATORY_HEADER)
    assert "competitor" in prompt.split(ad.MANDATORY_HEADER, 1)[1]
    assert "saturated colours" not in prompt
    assert "Use soft morning light." in ad.system_prompt()


def test_neon_and_cyber_concepts_are_opt_in(briefs):
    stage = briefs["postpaid-seg3-399"].stages[0]
    picked = ad.pick_concepts(stage, "postpaid", len(ad.CONCEPTS))
    assert "neon_gift_box" not in picked and "cyber_cubes" not in picked
    assert {"neon_gift_box", "cyber_cubes"} <= {c for c, v in ad.CONCEPTS.items() if v.opt_in}


def test_style_modes_change_the_scene(briefs, prompt_file, monkeypatch):
    from test_export import make_plan

    brief = briefs["postpaid-seg3-399"]
    creative = make_plan(brief).creatives[0]
    seen = []

    class Chat:
        def create(self, **kw):
            seen.append(kw["messages"][1]["content"])
            raise RuntimeError("offline")

    monkeypatch.setattr(ad, "_client", lambda: SimpleNamespace(chat=SimpleNamespace(completions=Chat())))
    notes = style_kit.style_notes({"palette": "teal and cream", "mood": "calm"})
    blend = ad.scene_prompt(brief, creative, style_notes=notes, mode="blend")
    supersede = ad.scene_prompt(brief, creative, art_direction="a quiet cafe", style_notes=notes, mode="supersede")
    assert "Blend in this style kit" in seen[0] and "Concept" in seen[0]
    assert "Style kit (use this look instead" in seen[1] and "Concept" not in seen[1]
    assert "teal and cream" in blend and ad.MANDATORY_HEADER in blend
    assert supersede.startswith("Palette: teal and cream.") and "a quiet cafe" in supersede and ad.MANDATORY_HEADER in supersede


def test_blend_sends_at_most_two_kit_images(monkeypatch):
    sent = {}

    def chat(model, content, **extra):
        sent["content"] = content
        url = "data:image/png;base64," + __import__("base64").b64encode(PNG).decode()
        msg = SimpleNamespace(content=[{"type": "image_url", "image_url": {"url": url}}])
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    monkeypatch.setattr(image_gen, "_chat", chat)
    image_gen.generate_background("scene", kit_references=[PNG, PNG, PNG])
    images = [p for p in sent["content"] if p["type"] == "image_url"]
    assert len(images) == 2
    assert any(p.get("text") == image_gen.KIT_REFERENCE_INSTRUCTION for p in sent["content"])


def test_parse_descriptors_keeps_the_five_keys():
    got = style_kit.parse_descriptors('Sure: {"palette": "lime  green", "lighting": "daylight", "extra": "x"}')
    assert list(got) == list(style_kit.DESCRIPTOR_KEYS)
    assert got["palette"] == "lime green" and got["mood"] == ""


def test_analyze_then_blend_background_uses_the_volume_kit(creative_client, monkeypatch):
    client, api_ns, creative = creative_client.client, creative_client.api, creative_client.creative
    monkeypatch.setattr(style_kit, "analyze", lambda images: {k: f"{k} {len(images)}" for k in style_kit.DESCRIPTOR_KEYS})
    kit = client.post("/api/style-kits/analyze", data={"name": "Test kit"},
                      files=[("files", ("a.png", PNG, "image/png")), ("files", ("b.png", PNG, "image/png"))]).json()
    assert kit["name"] == "Test kit" and len(kit["image_paths"]) == 2 and kit["descriptors"]["mood"] == "mood 2"

    calls = []
    fakes = {
        "art_direction": SimpleNamespace(scene_prompt=lambda brief, c, art_direction=None, style_notes=None, mode="house":
                                         f"{mode}: {style_notes}"),
        "image_gen": SimpleNamespace(generate_clean_background=lambda prompt, fast=False, kit_references=None:
                                     (calls.append(len(kit_references or [])) or PNG, {}), fit_square=image_gen.fit_square),
    }
    previous = api_ns.app.core
    monkeypatch.setattr(api_ns.app, "core", lambda name: fakes.get(name) or previous(name))
    cid = creative["creative_id"]
    updated = wait(api_ns.client, client.post(f"/api/creatives/{cid}/background",
                                              json={"mode": "blend", "reference_kit_id": kit["kit_id"]}).json()["run_id"])
    assert updated["scene_prompt"].startswith("blend: Palette: palette 2.") and calls == [2]
    assert updated["copy_th"] == creative["copy_th"] and updated["copy_en"] == creative["copy_en"]

    scene = wait(api_ns.client, client.post(f"/api/creatives/{cid}/background",
                                            json={"mode": "supersede", "scene_path": kit["image_paths"][0]}).json()["run_id"])
    assert scene["scene_prompt"] == f"Uploaded scene: {kit['image_paths'][0]}" and calls == [2]
    assert client.post(f"/api/creatives/{cid}/background", json={"mode": "blend"}).status_code == 400
    assert client.post(f"/api/creatives/{cid}/background", json={"mode": "blend", "reference_kit_id": "kit-missing"}).status_code == 404


def test_layout_and_package(creative_client):
    client, creative = creative_client.client, creative_client.creative
    cid = creative["creative_id"]
    assert client.get(f"/api/creatives/{cid}/layout").json() == {"logo_anchor": "top_right", "placements": ["mms"]}
    assert client.put(f"/api/creatives/{cid}/layout", json={"logo_anchor": "top_left", "placements": ["nope"]}).status_code == 400
    assert client.put(f"/api/creatives/{cid}/layout", json={"logo_anchor": "middle", "placements": []}).status_code == 422
    client.put(f"/api/creatives/{cid}/layout", json={"logo_anchor": "bottom_left", "placements": ["mms", "desktop_banner"]})
    res = client.get(f"/api/creatives/{cid}/package?language=th")
    z = zipfile.ZipFile(io.BytesIO(res.content))
    assert {"headline.txt", "body.txt", "cta.txt", "disclaimer.txt", "logo.png", "manifest.json"} <= set(z.namelist())
    assert z.read("headline.txt").decode() == creative["copy_th"]["headline"]
    manifest = json.loads(z.read("manifest.json"))
    assert manifest["components"]["brand_logo"]["locked"] is True and manifest["components"]["brand_logo"]["anchor"] == "bottom_left"
    assert set(manifest["placements"]) == {"mms", "desktop_banner"}


def test_brand_logo_is_the_approved_asset():
    brand = json.loads((ROOT / "app/static/brand/brand.json").read_text())
    from PIL import Image

    logo = Image.open(ROOT / "app/static/brand" / brand["logo"])
    ui = Image.open(ROOT / "app/static/brand/ais-logo-ui.png")
    assert logo.mode == "RGBA" and logo.getpixel((0, 0))[3] == 0
    assert abs(logo.width / logo.height - ui.width / ui.height) < 0.03
    assert brand["clear_space_ratio"] == 0.25


def test_people_concepts_keep_thai_casting_in_the_final_prompt():
    from campaign_core import art_direction as ad

    people = [cid for cid, c in ad.CONCEPTS.items() if c.has_person]
    assert len(people) == 10 and not any(ad.CONCEPTS[cid].opt_in for cid in people)
    assert "Thai / Southeast Asian talent" in ad.HARD_CONSTRAINTS
    assert "Thai target audience" in ad.DEFAULT_GUIDANCE
