# Server-side creative renderer

The renderer turns a saved creative into the same PNG the browser composer produces, without a browser tab. A Lakeflow Job task can now finish a weekly re-run with final PNGs instead of waiting for someone to open the Creatives step.

It loads `app/static/composer.js` unchanged into headless Chromium (Playwright) and calls the composer's own `renderBlob()`. Layout rules, fit loops, Thai word breaks (ICU) and Thai shaping (HarfBuzz) all come from the same code the browser runs, so a change to `composer.js` reaches server renders with no port.

## Use

Render one creative from a plan file (the JSON that `GET /api/plans/<brief_id>` returns):

```
python -m renderer --brief plan.json --creative prepaid-seg1-220-MMS-S1-V1 --lang th --out x.png
```

`--lang` takes `th`, `en` or `bilingual`. `--placement mobile_banner` renders a size from `app/static/brand/placements.json`, and `--background img.png` replaces `creative.background_path`. The command prints the composer's file name and any text blocks that overflow their box.

From Python, open one `Renderer` and reuse it, since launching Chromium takes about a second and a render takes 0.15 s on a laptop or 0.33 s on serverless:

```python
from renderer import Renderer

with Renderer() as r:
    out = r.render(creative_dict, "th")
    out.png, out.file_name, out.overflowing
```

`render()` raises when the creative has no copy for the language or when its background cannot be read. The browser draws a placeholder in those cases, which a batch job would otherwise save as a finished creative.

## Job task

`renderer/job_task.py` renders every creative of a brief's saved plan in `th` and `en`, writes each PNG to the path `POST /api/creatives/{id}/render` uses, and records it with `set_rendered_path`. `renderer/job.example.yml` shows the task to add after `generate_campaigns` in `resources/job.yml`.

## Databricks compute

Serverless job compute (environment version 3) runs it with `playwright==1.65.2` as the only added dependency. That was tested on fevm-nbo, which allows only serverless compute, so a classic job cluster with an init script could not be tried there. On the first launch the renderer:

1. downloads Chromium's headless shell with `playwright install --only-shell chromium` (124 MB download, 287 MB on disk, about 12 s);
2. finds the shared libraries the binary lacks with `ldd` (serverless nodes lacked six to seven, such as `libatk-1.0.so.0` and `libxkbcommon.so.0`);
3. downloads their Ubuntu packages with `apt-get download` into a user-owned apt cache and unpacks them with `dpkg -x` under `~/.cache/ais-renderer/libs` (1.1 MB), because serverless gives no root and no passwordless sudo.

A cold start, including both installs, took 26.5 s. Each step is skipped when its result is already present. As root (a classic cluster init script) the renderer uses `playwright install-deps` instead. A library that is not in `LIB_PACKAGES` in `core.py` stops the launch with its name, so adding it there fixes the next run.

Serverless runs a Python task inside an IPython kernel with a live asyncio loop, where Playwright's sync API refuses to start. The renderer therefore runs every Playwright call on its own worker thread.

## Parity

The browser PNGs saved in the demo volume came from Chrome on macOS. Measured on 20 live creatives (all four templates, six themes, 15 Thai and 5 English):

| Where it ran | Pixels off by more than 32 levels (median, max) | SSIM (median, min) | Font sizes that differ |
|---|---|---|---|
| macOS, Chromium 159 | 0.027%, 0.113% | 0.9991, 0.9978 | not measured |
| Serverless Linux, Chromium 159 | 1.91%, 3.56% | 0.978, 0.945 | 4 of 236 text blocks |

On macOS the only differences are anti-aliasing at glyph and shape edges. On Linux, FreeType measures glyphs slightly differently from macOS, so the composer's fit loops sometimes pick a font size one or two pixels smaller, and one English benefit line wrapped at a different word. A Windows browser would differ from both in the same way. `--font-render-hinting=none` is on because it cut the differing font sizes from 17 to 4.

`python -m renderer.parity --app-url <app url> --brief <brief_id>` repeats the comparison against the PNGs in the volume, read-only, and fails when an image passes `--max-gt32`.

## Tests

`tests/test_renderer.py` renders the fixture plan in `app/static/fixtures`, so it needs no network or workspace. It skips when Playwright is not installed. To run it:

```
uv run --with playwright pytest -q tests/test_renderer.py
```
