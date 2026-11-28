"""Scene prompts for text-free AIS background images.

The image model paints only the scene. Every prompt ends with the same layout block for the
template and the same hard constraints, so the browser composer always finds calm space for copy.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Literal

from .models import CampaignBrief, Creative, ProductLine, Stage, Template, Theme

log = logging.getLogger(__name__)

ToneTag = Literal["gift", "playful", "device", "streaming", "value", "urgency", "final", "speed"]


@dataclass(frozen=True)
class Concept:
    id: str
    tones: tuple[ToneTag, ...]
    templates: tuple[Template, ...]
    themes: tuple[Theme, ...]
    has_person: bool
    scene: str
    composition: str
    opt_in: bool = False  # neon/cyber looks conflict with the default guidance; used only when a brief asks


CONCEPTS: dict[str, Concept] = {
    c.id: c
    for c in (
        Concept(
            "neon_gift_box",
            ("gift",),
            ("gift_card", "hero_stat"),
            ("neon", "cyber"),
            False,
            "A single large gift box made of dark glass with glowing lime-green neon edges and a neon ribbon, "
            "floating above a glossy dark-green tech stage, green light beams and a tunnel of glowing lines behind it, "
            "a few small out-of-focus glowing cubes, haze and lens bloom.",
            "Gift box is the only hero object, compact, fully inside the left half; no people. The right half is plain dark stage wall.",
            opt_in=True,
        ),
        Concept(
            "cloud_lounger",
            ("gift",),
            ("hero_stat", "lifestyle"),
            ("sky",),
            True,
            "A cheerful young Thai woman with long dark hair and a pastel ribbon lies on her stomach on a bed of soft "
            "white clouds, smiling at her smartphone, legs kicked up behind her, turquoise sky with fluffy clouds and a "
            "soft hint of a city skyline far below.",
            "Woman lies across the frame, phone held in both hands.",
        ),
        Concept(
            "studio_reach",
            ("playful", "urgency"),
            ("hero_stat", "lifestyle"),
            ("studio", "lush"),
            True,
            "A playful young Thai woman in a lime-green crop top and grey skirt leans toward the camera holding a "
            "smartphone in one hand and reaching her open other hand toward the lens, wide-angle perspective, bright white "
            "photo studio with soft green light and a clean floor.",
            "Framed from the hips up, sitting slightly back; the outstretched hand stays in the right half of the frame, palm toward camera.",
        ),
        Concept(
            "urban_fisheye_dancer",
            ("device", "speed"),
            ("hero_stat", "phone_hero"),
            ("urban",),
            True,
            "A joyful young Thai man with braids, over-ear headphones and a green plaid shirt dances mid-move, arms "
            "thrown wide, shot from low angle with a fisheye lens between tall city buildings bending toward a bright sky.",
            "Framed from the knees up; the fisheye curve bends buildings only along the right and top edges, the left side is open sky.",
        ),
        Concept(
            "bts_commuter_series",
            ("streaming", "playful"),
            ("lifestyle", "phone_hero"),
            ("urban",),
            True,
            "A relaxed young Thai man in a striped shirt and green jacket with headphones sits on a Bangkok skytrain, "
            "smiling at a vertical smartphone, large train window behind him with a sunny city skyline, warm daylight.",
            "Commuter seated, phone held upright as if watching a vertical series.",
        ),
        Concept(
            "pastel_glam_rollers",
            ("streaming", "playful", "value"),
            ("lifestyle", "phone_hero"),
            ("pastel",),
            True,
            "A young Thai woman in a casual white blouse holds a light pink smartphone and smiles at it, relaxed at "
            "home on a sofa, soft daylight from a window, a few plain pastel cushions around her.",
            "Natural window light; cushions sit loosely around her.",
        ),
        Concept(
            "lush_set_selfie",
            ("value", "streaming"),
            ("lifestyle", "hero_stat"),
            ("lush",),
            True,
            "A happy young Thai woman with hair clips takes a selfie with a phone held high, making a peace sign, inside "
            "a lush green set-design room with grass flooring, a picnic blanket with fruit, green balloons and potted "
            "plants, shot from above.",
            "High-angle view; props cluster around her.",
        ),
        Concept(
            "bluesky_bubbles_selfie",
            ("urgency", "playful"),
            ("lifestyle", "hero_stat"),
            ("sky",),
            True,
            "A joyful young Thai woman with flowing hair takes a selfie with a white smartphone held toward the camera, "
            "bright blue sky with soft clouds behind her, several generic glossy colourful spheres floating around her.",
            "Hair in motion; spheres scattered in the sky.",
        ),
        Concept(
            "final_day_magnifier",
            ("final", "urgency"),
            ("hero_stat", "phone_hero"),
            ("pastel", "studio"),
            True,
            "A surprised young Thai woman with playful hair buns and a striped top peers through a large magnifying "
            "glass that enlarges one eye, holding up a smartphone whose blank screen faces the viewer, soft lime-to-white "
            "gradient studio backdrop.",
            "Magnifying glass near her face; phone raised beside it.",
        ),
        Concept(
            "balloon_release",
            ("final", "urgency"),
            ("lifestyle",),
            ("sky",),
            True,
            "A happy young Thai woman in a light green outfit jumps lightly holding a smartphone up, a big bunch of "
            "mint-green and white balloons rising behind her into a bright blue sky with soft clouds.",
            "Balloons fill the upper frame behind her.",
        ),
        Concept(
            "scooter_rider_giant_phone",
            ("speed", "device"),
            ("phone_hero",),
            ("urban",),
            True,
            "A cheerful young Thai rider in a green helmet and green jacket on a green scooter speeds through a sunny "
            "city street, motion blur behind, holding out an oversized smartphone toward the viewer.",
            "Rider on the right of the frame, phone huge in the foreground; the left side is open sky above a plain blurred road.",
        ),
        Concept(
            "cyber_cubes",
            ("gift", "device", "speed"),
            ("hero_stat", "gift_card"),
            ("cyber", "neon"),
            False,
            "Several translucent purple and magenta 3D cubes with glowing cyan edges float and tumble above a dark navy "
            "tech floor, swirling light trails and a faint digital city in deep blue haze.",
            "A compact cluster of cubes sits entirely in the left half; no people. The right half is plain dark space with faint haze.",
            opt_in=True,
        ),
    )
}

LAYOUTS: dict[Template, str] = {
    "hero_stat": (
        "Composition: wide framing with the subject placed in the right half of the frame. The subject and every prop "
        "stay inside the right 55% of the width and mostly inside the top 65% of the height; nothing, not even a hand, "
        "crosses into the left 45%. A person's lower body may run into the bottom 35% only as plain, low-detail "
        "clothing or legs, with no hands, faces, phones or props there. The left 45% and bottom 35% otherwise show only "
        "the natural setting continuing (open sky, plain wall, floor, soft clouds). Keep the top-right corner simple."
    ),
    "lifestyle": (
        "Composition: medium-wide framing with the subject centred in the upper-middle of the frame, head in the top "
        "third. Faces, hands, phones and props stay inside the top 75% of the height. The bottom 25% shows only the "
        "natural setting continuing (plain floor, plain grass, open sky) or plain low-detail clothing. Keep the "
        "top-right corner simple."
    ),
    "gift_card": (
        "Composition: the hero object sits in the left half of the frame, centred vertically. The object, its glow and "
        "every prop stay inside the left 50% and the top 75%. The right 50% and the bottom 25% show only the natural "
        "setting continuing (dark stage, soft light) with no objects."
    ),
    "phone_hero": (
        "Composition: the subject holds an oversized smartphone toward the viewer on the right side of the frame, the "
        "phone about a third of the frame height, screen facing the camera. The phone screen is completely plain bright "
        "white, evenly lit, with nothing on it. The subject and props stay inside the right 60% and the top 75%; the "
        "left 40% and the bottom 25% show only the natural setting continuing with no objects."
    ),
}

THEMES: dict[Theme, str] = {
    "sky": "Bright turquoise and blue sky with fluffy white clouds, airy, sunlit, fresh lime-green accents.",
    "urban": "Sunny modern city street or skyline in daylight, realistic colours, small lime-green accents.",
    "lush": "Green indoor set with grass, plants and simple props, natural light, moderate AIS lime and dark green.",
    "neon": "Dark green tech stage with glowing lime-green neon light, reflections and haze (opt-in look).",
    "cyber": "Deep navy and purple digital space with magenta and turquoise glow (opt-in look).",
    "pastel": "Soft pastel pink and lime tones, gentle daylight, light and airy.",
    "studio": "Clean bright white photo studio with soft lime-green light spill and a light floor.",
}

HARD_CONSTRAINTS = (
    "Hard constraints: absolutely no text, letters, words, numbers, digits, logos, brand marks, watermarks, signs, "
    "labels or captions anywhere in the image. Any phone screen is plain and blank with no UI, icons or app content. "
    "Any floating spheres are plain glossy balls with no icons or symbols. Square 1:1 image. Any people are Thai / "
    "Southeast Asian talent. Modest, friendly "
    "styling suitable for a mass-market telco advert. Photorealistic advertising photography, sharp subject."
)

# ---------- editable image prompt template (Deloitte row 3) ----------

# Non-mandatory visual preferences. Users can edit this through PUT /api/config/image-prompt, and a campaign's
# art direction may override any of it.
DEFAULT_GUIDANCE = """Image guidance:
- Support the campaign objective, audience, offer and channel given above. People, setting, activity, objects, devices
  and visual treatment follow the brief; do not add cultural elements, settings, clothing, activities, products or
  themes the brief does not support.
- Where people appear, cast individuals relatable to the Thai target audience, with natural and varied Thai or
  Southeast Asian features where the audience calls for it, never stereotyped or exaggerated. Realistic skin tones and
  skin texture, correct anatomy, authentic expressions, natural body language. Age, clothing, occupation and lifestyle
  match the target segment.
- Do not place people in a visibly Thai location or add Thai cultural symbols (temples, traditional dress, flags,
  landmarks) unless the brief calls for them. Thai relevance comes from the people, context, behaviour and styling.
- Clean, realistic commercial-advertising treatment: balanced exposure, realistic lighting, natural skin tones,
  controlled contrast, moderate saturation. Colours stay clear without becoming neon, overly vivid, dark or heavily
  processed.
- Avoid a Korean K-pop, K-drama or K-beauty look unless requested: no overly pale or heavily retouched skin, glass
  skin, heavy facial smoothing, heavy beauty make-up, highly stylised hair or fashion that does not match the audience,
  artificial studio perfection, neon lighting, strong cinematic shadows, extreme contrast or dramatic colour grading.
- Do not apply a fixed mood (premium, youthful, luxurious, futuristic, playful, energetic) unless the brief sets one.
- Keep the main subject fully visible and away from the frame edges so resizing or cropping for other placements does
  not remove faces, products or actions.
- Leave a simple copy-safe area only where the template's composition above asks for one; never leave an arbitrary
  empty area."""

# Brand-safety rules. Neither the edit API nor a campaign's art direction can change these.
DEFAULT_MANDATORY = """- Paint the visual background and subjects only. No AIS logo, competitor logos, brand marks, campaign text, prices,
  promotional claims, CTA text, disclaimers, watermarks, signatures or fake UI inside the image.
- Nothing that could be mistaken for a competitor's branding: no competitor logos, marks, uniforms, storefronts,
  product packaging, signature colour combinations or campaign designs (for example the red and white of TrueMove H
  or the blue of dtac).
- No visible generation defects: blurred faces, distorted hands or fingers, duplicated people or objects, malformed
  devices, unreadable screen content, wrong reflections or shadows, floating objects, text artifacts."""

MANDATORY_HEADER = "Mandatory brand-safety rules (these override any instruction above):"

_HERE = Path(__file__).resolve()
# The deployed app ships only app/, so app/data (filled by scripts/sync_seed.sh) wins over the repo's data/.
_PROMPT_CANDIDATES = (_HERE.parents[1] / "data" / "image_prompt.json", _HERE.parents[2] / "data" / "image_prompt.json")
IMAGE_PROMPT_FILE = Path(os.getenv("IMAGE_PROMPT_FILE") or next(
    (p for p in _PROMPT_CANDIDATES if p.exists()),
    _PROMPT_CANDIDATES[0] if _PROMPT_CANDIDATES[0].parent.is_dir() else _PROMPT_CANDIDATES[1]))


def default_image_prompt() -> dict:
    return {"guidance": DEFAULT_GUIDANCE, "mandatory": DEFAULT_MANDATORY, "source": "default"}


def _lakebase_image_prompt() -> dict | None:
    """Lakebase override, when the Lakebase agent's module exposes a config getter."""
    try:
        from . import lakebase  # type: ignore[attr-defined]

        getter = getattr(lakebase, "get_config", None)
        value = getter("image_prompt") if getter else None
    except Exception:
        return None
    return value if isinstance(value, dict) and value.get("guidance") else None


def current_image_prompt() -> dict:
    """Lakebase override, else data/image_prompt.json, else the defaults. The mandatory rules always come from code."""
    stored = _lakebase_image_prompt()
    source = "lakebase"
    if stored is None and IMAGE_PROMPT_FILE.exists():
        try:
            stored, source = json.loads(IMAGE_PROMPT_FILE.read_text()), "file"
        except (OSError, ValueError):
            log.exception("unreadable %s, using defaults", IMAGE_PROMPT_FILE)
            stored = None
    if not stored or not str(stored.get("guidance", "")).strip():
        return default_image_prompt()
    return {"guidance": str(stored["guidance"]).strip(), "mandatory": DEFAULT_MANDATORY, "source": source}


def save_image_prompt(guidance: str) -> dict:
    """Writes the editable guidance. An empty string restores the defaults."""
    IMAGE_PROMPT_FILE.parent.mkdir(parents=True, exist_ok=True)
    if guidance.strip():
        IMAGE_PROMPT_FILE.write_text(json.dumps({"guidance": guidance.strip()}, ensure_ascii=False, indent=2))
    elif IMAGE_PROMPT_FILE.exists():
        IMAGE_PROMPT_FILE.unlink()
    return current_image_prompt()


def system_prompt() -> str:
    guide = current_image_prompt()
    return f"{_SYSTEM_HEAD}\n{guide['guidance']}\n\n{MANDATORY_HEADER}\n{guide['mandatory']}\n{_SYSTEM_TAIL}"


_TONE_KEYWORDS: dict[ToneTag, tuple[str, ...]] = {
    "gift": ("gift", "free", "freebie", "reward"),
    "playful": ("playful", "fun", "prompt", "curiosity", "tease"),
    "device": ("device", "unlock", "potential", "upgrade", "5g"),
    "streaming": ("stream", "series", "reelshort", "content", "entertain", "scroll"),
    "value": ("value", "price", "save", "worth", "benefit"),
    "urgency": ("urgen", "days left", "remind", "hurry", "last chance", "deadline"),
    "final": ("final", "last call", "last day", "ends today"),
    "speed": ("speed", "fast", "full speed"),
}

_CTA_TONES: dict[str, tuple[ToneTag, ...]] = {
    "soft": (),
    "medium": (),
    "urgent": ("urgency",),
    "final": ("final", "urgency"),
}


def stage_tones(stage: Stage) -> set[ToneTag]:
    text = f"{stage.tone} {stage.objective}".lower()
    tags = {tag for tag, words in _TONE_KEYWORDS.items() if any(w in text for w in words)}
    tags.update(_CTA_TONES[stage.cta_strength])
    return tags


def pick_concepts(stage: Stage, product_line: ProductLine, n: int, exclude: Iterable[str] = ()) -> list[str]:
    """Best-matching concept ids for a stage, most specific first; deterministic for re-runs."""
    tones = stage_tones(stage)
    excluded = set(exclude)
    order = list(CONCEPTS)

    def score(cid: str) -> tuple[int, int]:
        c = CONCEPTS[cid]
        overlap = len(tones & set(c.tones))
        streaming_bonus = int(product_line == "prepaid" and "streaming" in c.tones)
        return (-(overlap * 2 + streaming_bonus), order.index(cid))

    ranked = sorted((cid for cid in order if cid not in excluded and not CONCEPTS[cid].opt_in), key=score)
    return ranked[:n]


def _offer_motif(brief: CampaignBrief) -> str:
    offer = brief.offer
    content = [f.name_en for f in offer.freebies if f.kind == "content"]
    data = [f for f in offer.freebies if f.kind == "data"]
    if content:
        return f"streaming entertainment ({', '.join(content)}): the person enjoys watching short vertical series"
    if data:
        return "a free high-speed data gift: delight, surprise, a sense of receiving something"
    if any("5g" in t.speed.lower() for t in offer.data_tiers) or "5g" in offer.plan_name_en.lower():
        return "5G full speed: energy, motion, excitement"
    return "a better mobile plan: happy, connected, carefree"


def _stage_for(brief: CampaignBrief, creative: Creative) -> Stage | None:
    key = creative.message_id.split("-", 1)[-1]
    return next((s for s in brief.stages if s.key == key), None)


def _concept_for(brief: CampaignBrief, creative: Creative) -> Concept:
    if creative.concept in CONCEPTS:
        return CONCEPTS[creative.concept]
    stage = _stage_for(brief, creative)
    ranked = pick_concepts(stage, brief.offer.product_line, len(CONCEPTS)) if stage else list(CONCEPTS)
    fits = [cid for cid in ranked if creative.template in CONCEPTS[cid].templates and creative.theme in CONCEPTS[cid].themes]
    return CONCEPTS[(fits or ranked)[0]]


def _finish(scene: str, creative: Creative, *, copy_safe: bool = True) -> str:
    """Scene, theme, layout block (only when the template overlays copy), editable guidance, then the locked rules."""
    guide = current_image_prompt()
    parts = [scene.strip(), THEMES[creative.theme]]
    if copy_safe:
        parts.append(LAYOUTS[creative.template])
    parts += [guide["guidance"], f"{MANDATORY_HEADER}\n{guide['mandatory']}", HARD_CONSTRAINTS]
    return "\n\n".join(p for p in parts if p)


def fallback_scene(brief: CampaignBrief, creative: Creative, art_direction: str | None = None) -> str:
    concept = _concept_for(brief, creative)
    parts = [concept.scene, concept.composition, f"Mood: {_offer_motif(brief)}."]
    if art_direction:
        parts.append(f"Art direction: {art_direction}")
    return " ".join(parts)


_SYSTEM_HEAD = """You are the art director for AIS, Thailand's largest mobile operator. You write one photographic scene
description for an image model that paints the BACKGROUND of a promotional creative. All words, prices and the
logo are added later by a designer, so the scene must never ask for text, numbers, logos, UI, signs or screens with content.

Follow this image guidance (AIS). The campaign brief and art direction may change mood, lighting, colour
treatment and composition, never the mandatory rules at the end:
"""

_SYSTEM_TAIL = """

Write 3 to 5 sentences, concrete and visual: who (age, look, outfit), pose and expression, what they hold, setting,
props, lighting, lens. Keep the concept. Choose camera distance and placement so the subject fits the composition you are given, and
describe the empty areas as the real setting continuing (sky, wall, floor), never as blur, gradient or panels. Do not
restate percentages or constraints; they are appended separately. Output only the scene description."""


StyleMode = Literal["house", "blend", "supersede"]


def _user_message(brief: CampaignBrief, creative: Creative, art_direction: str | None,
                  style_notes: str | None = None, mode: StyleMode = "house") -> str:
    concept = _concept_for(brief, creative)
    stage = _stage_for(brief, creative)
    lines = [
        f"Offer theme: {_offer_motif(brief)}.",
        f"Product line: {brief.offer.product_line}. Plan: {brief.offer.plan_name_en}.",
        f"Segment: {brief.segment_name}.",
    ]
    if stage:
        lines.append(f"Journey stage tone: {stage.tone}. Objective: {stage.objective}. CTA strength: {stage.cta_strength}.")
    if mode == "supersede":
        # The kit and the user's direction replace the house concept and theme; the composition still applies.
        lines += [
            f"Style kit (use this look instead of the house style): {style_notes or 'none given'}",
            f"The subject must fit this composition: {LAYOUTS[creative.template]}",
        ]
    else:
        lines += [
            f"Visual theme: {THEMES[creative.theme]}",
            f"Concept '{concept.id}': {concept.scene} {concept.composition}",
            f"The subject must fit this composition: {LAYOUTS[creative.template]}",
        ]
        if mode == "blend" and style_notes:
            lines.append(f"Blend in this style kit (palette, lighting, styling, mood), keeping the concept: {style_notes}")
    if brief.brand_notes:
        lines.append(f"Brand notes: {brief.brand_notes}")
    if creative.scene_prompt and art_direction:
        lines.append(f"Current scene description:\n{_strip_suffix(creative.scene_prompt)}")
        lines.append(f"Revise it with this art direction, keeping everything it does not change: {art_direction}")
    elif art_direction:
        lines.append(f"Extra art direction: {art_direction}")
    return "\n".join(lines)


def _strip_suffix(prompt: str) -> str:
    return prompt.split("\n\n", 1)[0]


def _client():
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient().serving_endpoints.get_open_ai_client()


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(p.get("text", "") for p in content or [] if isinstance(p, dict))


def scene_prompt(
    brief: CampaignBrief,
    creative: Creative,
    *,
    art_direction: str | None = None,
    style_notes: str | None = None,
    mode: StyleMode = "house",
    model: str = os.getenv("COPY_MODEL", "databricks-claude-sonnet-5-5"),
) -> str:
    try:
        resp = _client().chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt()},
                {"role": "user", "content": _user_message(brief, creative, art_direction, style_notes, mode)},
            ],
            max_tokens=4000,  # Claude 5.x thinks by default; a small cap returns only reasoning parts
            timeout=60,
        )
        scene = " ".join(_text_of(resp.choices[0].message.content).split())
        if len(scene) < 40:
            raise ValueError(f"scene too short: {scene!r}")
    except Exception:
        log.exception("art director LLM failed, using fallback scene")
        if creative.scene_prompt and art_direction:
            scene = f"{_strip_suffix(creative.scene_prompt)} Art direction: {art_direction}"
        elif mode == "supersede":
            scene = " ".join(x for x in (style_notes, art_direction and f"Art direction: {art_direction}") if x)
        else:
            scene = fallback_scene(brief, creative, art_direction)
            if mode == "blend" and style_notes:
                scene += f" Style: {style_notes}"
    return _finish(scene, creative)
