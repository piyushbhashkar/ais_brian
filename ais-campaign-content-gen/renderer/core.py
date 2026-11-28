"""Renders creatives server-side by running app/static/composer.js unchanged in headless Chromium.

The browser composer owns every layout rule and the Thai shaping (Chromium's HarfBuzz and ICU word breaks), so the
server reuses it instead of re-implementing it. One Renderer holds one browser page; render() calls the composer's own
renderBlob() and returns the PNG bytes, the composer's file name and its per-block fit report.
"""
from __future__ import annotations

import base64
import json
import threading
import mimetypes
import os
import re
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import quote, unquote, urlsplit

Language = Literal["th", "en", "bilingual"]
LANGUAGES: tuple[str, ...] = ("th", "en", "bilingual")
STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"
ORIGIN = "http://renderer.local"
# Unhinted glyph metrics on Linux sit closer to what Chrome measures on macOS, so the composer's fit loops pick the
# same font size more often (measured on serverless: 4 of 236 text blocks differ, against 17 with hinting).
LAUNCH_ARGS = ["--font-render-hinting=none"]
LIB_CACHE = Path(os.environ.get("RENDERER_LIB_CACHE", Path.home() / ".cache" / "ais-renderer" / "libs"))

_RENDER_JS = """async ([creative, language, backgroundUrl, placement, logoAnchor]) => {
  const m = await import('/static/composer.js');
  const { blob, report } = await m.renderBlob(creative, language, { backgroundUrl, placement, logoAnchor });
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return { png: btoa(s), report, fileName: m.fileName(creative, language, placement) };
}"""


@dataclass(frozen=True)
class Rendered:
    png: bytes
    file_name: str
    report: list[dict]

    @property
    def overflowing(self) -> list[str]:
        return [r["block"] for r in self.report if r.get("overflow")]


def read_asset(path: str) -> bytes:
    """Reads a background image: a local or FUSE-mounted path (/Volumes on Databricks compute), else the Files API."""
    local = Path(path)
    if local.is_file():
        return local.read_bytes()
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient().files.download(path).contents.read()


def install_browser() -> None:
    """Downloads Playwright's headless Chromium shell. Idempotent: a present browser is left alone."""
    _playwright("install", "--only-shell", "chromium")


# Ubuntu 24.04 package for each shared library Chromium may lack. Serverless environment 3 nodes lacked the first six or seven.
LIB_PACKAGES = {
    "libatk-1.0.so.0": "libatk1.0-0t64", "libatspi.so.0": "libatspi2.0-0t64", "libXcomposite.so.1": "libxcomposite1",
    "libXdamage.so.1": "libxdamage1", "libXfixes.so.3": "libxfixes3", "libxkbcommon.so.0": "libxkbcommon0",
    "libatk-bridge-2.0.so.0": "libatk-bridge2.0-0t64", "libXext.so.6": "libxext6", "libXrandr.so.2": "libxrandr2", "libgbm.so.1": "libgbm1",
    "libnss3.so": "libnss3", "libnspr4.so": "libnspr4", "libasound.so.2": "libasound2t64", "libcups.so.2": "libcups2t64",
    "libdrm.so.2": "libdrm2", "libdbus-1.so.3": "libdbus-1-3", "libpango-1.0.so.0": "libpango-1.0-0", "libcairo.so.2": "libcairo2",
}


def install_system_libs(binary: str) -> None:
    """Provides the shared libraries the Chromium binary lacks. As root that is Playwright's apt-get install. Without
    root (Databricks serverless) the packages are downloaded as .debs and unpacked into LIB_CACHE, repeating until ldd
    resolves everything, since an unpacked library can need another one."""
    if os.geteuid() == 0:
        _playwright("install-deps", "chromium-headless-shell")
        return
    apt = ["apt-get", "-o", f"Dir::State::Lists={LIB_CACHE}/lists", "-o", f"Dir::Cache={LIB_CACHE}/apt", "-o", "Debug::NoLocking=1"]
    for d in ("lists/partial", "apt/archives/partial", "debs"):
        (LIB_CACHE / d).mkdir(parents=True, exist_ok=True)
    for _ in range(4):
        ldd = subprocess.run(["ldd", binary], env=_browser_env(), capture_output=True, text=True).stdout
        missing = sorted({line.split()[0] for line in ldd.splitlines() if "not found" in line})
        if not missing:
            return
        unknown = [lib for lib in missing if lib not in LIB_PACKAGES]
        if unknown:
            raise RuntimeError(f"Chromium lacks {unknown}; add their Ubuntu packages to renderer.core.LIB_PACKAGES")
        if not any((LIB_CACHE / "lists").glob("*Packages*")):
            subprocess.run(apt + ["update"], capture_output=True)
        subprocess.run(apt + ["download", *(LIB_PACKAGES[lib] for lib in missing)], cwd=LIB_CACHE / "debs", check=True, capture_output=True)
        for deb in sorted((LIB_CACHE / "debs").glob("*.deb")):
            subprocess.run(["dpkg", "-x", str(deb), str(LIB_CACHE / "root")], check=True)
    raise RuntimeError(f"Chromium still lacks {missing} after unpacking them into {LIB_CACHE}")


def _playwright(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "playwright", *args], check=True, capture_output=True, text=True)


def _browser_env() -> dict[str, str]:
    env = dict(os.environ)
    libs = sorted({str(p.parent) for p in (LIB_CACHE / "root").rglob("*.so*")})
    if libs:
        env["LD_LIBRARY_PATH"] = ":".join(libs + [env.get("LD_LIBRARY_PATH", "")]).rstrip(":")
    return env


def load_placement(placement_id: str, static_dir: Path = STATIC_DIR) -> dict:
    cfg = json.loads((static_dir / "brand" / "placements.json").read_text())
    for p in cfg["placements"]:
        if p["id"] == placement_id:
            return p
    raise ValueError(f"unknown placement {placement_id!r}; known: {[p['id'] for p in cfg['placements']]}")


def find_creative(plan: dict, creative_id: str) -> dict:
    for c in plan.get("creatives", []):
        if c["creative_id"] == creative_id:
            return c
    raise KeyError(f"creative {creative_id!r} not in plan {plan.get('brief_id')!r}")


class Renderer:
    """Context manager owning one headless Chromium page. Reuse it across renders: launch costs about 2 s, a render
    about 0.15 s. Not safe to share across threads; open one Renderer per thread instead."""

    def __init__(self, static_dir: Path = STATIC_DIR, asset_reader: Callable[[str], bytes] = read_asset):
        if not (static_dir / "composer.js").is_file():
            raise FileNotFoundError(f"composer.js not found in {static_dir}")
        self.static_dir = static_dir
        self.asset_reader = asset_reader
        self._assets: dict[str, bytes] = {}

    def __enter__(self) -> Renderer:
        # Every Playwright call runs on one private thread: the sync API refuses a thread with a running asyncio loop,
        # which is how Databricks serverless runs a Python task, and allows one session per thread.
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="renderer")
        try:
            self._call(self._start)
        except BaseException:
            self._worker.shutdown()
            raise
        return self

    def __exit__(self, *exc) -> None:
        try:
            self._call(self._stop)
        finally:
            self._worker.shutdown()

    def _call(self, fn, *args):
        return self._worker.submit(fn, *args).result()

    def _start(self) -> None:
        from playwright.sync_api import Error, sync_playwright

        self._pw = sync_playwright().start()
        try:
            self._browser = self._launch(Error)
        except BaseException:
            self._pw.stop()
            raise
        self._page = self._browser.new_page()
        self._page.route(f"{ORIGIN}/**", self._serve)
        self._page.goto(f"{ORIGIN}/")

    def _launch(self, Error):
        # A fresh serverless node has neither the browser nor its libraries: each failed launch installs what it named.
        for attempt in range(3):
            try:
                return self._pw.chromium.launch(args=LAUNCH_ARGS, env=_browser_env())
            except Error as e:
                msg = str(e)
                if attempt < 2 and "Executable doesn't exist" in msg:
                    install_browser()
                elif attempt < 2 and (binary := re.search(r"<launching> (\S+)", msg)) and "shared libraries" in msg:
                    install_system_libs(binary.group(1))
                else:
                    raise

    def _stop(self) -> None:
        self._browser.close()
        self._pw.stop()

    @property
    def browser_version(self) -> str:
        return self._browser.version

    def _serve(self, route) -> None:
        url = urlsplit(route.request.url)
        if url.path == "/":
            return route.fulfill(body="<!doctype html><meta charset=utf-8><body></body>", content_type="text/html")
        if url.path.startswith("/asset/"):
            body = self._assets.get(unquote(url.path[len("/asset/"):]))
            return route.fulfill(body=body, content_type="image/png") if body is not None else route.fulfill(status=404)
        f = (self.static_dir / unquote(url.path).removeprefix("/static/")).resolve()
        if not url.path.startswith("/static/") or not f.is_relative_to(self.static_dir.resolve()) or not f.is_file():
            return route.fulfill(status=404)
        route.fulfill(body=f.read_bytes(), content_type=mimetypes.guess_type(f.name)[0] or "application/octet-stream")

    def render(self, creative: dict, language: Language, placement: dict | None = None, logo_anchor: str = "top_right",
               background: bytes | None = None) -> Rendered:
        """Renders one creative. The background comes from `background` when given, else creative.background_path.
        Raises instead of drawing a placeholder when the copy for the language or the background is missing."""
        if language not in LANGUAGES:
            raise ValueError(f"language must be one of {LANGUAGES}, got {language!r}")
        bg_url = None
        if background is None and creative.get("background_path"):
            background = self.asset_reader(creative["background_path"])
        if background is not None:
            key = uuid.uuid4().hex
            self._assets[key] = background
            bg_url = f"/asset/{quote(key)}"
        try:
            out = self._call(self._page.evaluate, _RENDER_JS, [creative, language, bg_url, placement, logo_anchor])
        finally:
            self._assets.clear()
        if any(r["block"] == "copy" for r in out["report"]):
            raise ValueError(f"{creative['creative_id']} has no {language} copy")
        return Rendered(png=base64.b64decode(out["png"]), file_name=out["fileName"], report=out["report"])


_shared: Renderer | None = None
_shared_lock = threading.Lock()


def render(spec: dict) -> bytes:
    """Renders spec = {"brief_id", "creative", "language"} to PNG bytes on one browser shared by the process, started
    on the first call. Optional keys: "placement" (dict) and "logo_anchor". The browser exits with the process, since
    Playwright's driver closes it when its pipe to Python closes."""
    global _shared
    creative = spec["creative"]
    if creative.get("brief_id") not in (None, spec["brief_id"]):
        raise ValueError(f"creative {creative['creative_id']} belongs to {creative['brief_id']}, not {spec['brief_id']}")
    with _shared_lock:
        if _shared is None:
            _shared = Renderer().__enter__()
        return _shared.render(creative, spec["language"], placement=spec.get("placement"),
                              logo_anchor=spec.get("logo_anchor", "top_right")).png
