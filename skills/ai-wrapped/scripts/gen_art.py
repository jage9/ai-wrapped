#!/usr/bin/env python3
"""Make the AI Wrapped pictures, and record every one in WORK/art/manifest.json.

Stdlib only. Every picture key ends with a file or an honest reason; nothing falls back silently.

    gen_art.py --check [--work WORK] [--json] [--no-probe]
        The ladder, best first, and the one next action:
        1 your own image tool (inside Codex: image_gen.imagegen; elsewhere any image tool or MCP in your list)
        2 the Codex CLI from this script (outside Codex only, after a real one-picture probe, up to 90 s)
        3 the Antigravity CLI (agy -p, its built-in generate_image tool)
        4 Gemini CLI with the nanobanana extension
        5 offer to set up Codex (the user says yes, the agent installs it, the user signs in)
        6 a stock photo + the house gradient map (only when answers.stock is true)
        7 a simple SVG the agent draws itself
        8 bundled pictures, with a reason recorded per key

    gen_art.py jobs.json --prompts [--work WORK]
        jobs.json: [{"key": "proj-1", "from": 3, "brief": "a pair of dice tumbling"}]
        "from" is the profile.insights index the picture is about. Prints [{key, from, prompt}] and runs nothing.

    gen_art.py --work WORK --record KEY (--file PATH | --latest | --reason "why") [--method M] [--from N]
        --file copies PATH to WORK/art/KEY.png (PNG, JPEG, WebP, GIF) or KEY.svg (a safe SVG: no scripts, no links
        out, no text). --latest takes the newest PNG under $CODEX_HOME/generated_images (default ~/.codex), made in
        the last 30 minutes. --reason records a bundled picture and why. M: host-tool, codex-cli, gemini-cli, stock,
        antigravity-cli, drawn or library.

    gen_art.py --work WORK --stylize KEY --file PHOTO --palette NAME --source URL --license L [--author A]
               --query "WORDS" [--from N]
        Makes WORK/art/KEY.svg: the photo (base64) under a luminance gradient map in a house palette. Only CC0,
        public domain or CC BY (with --author). The search words are leak-scanned.

    gen_art.py --missing --work WORK [--json]
        The picture keys this deck needs (required_art_keys) that have neither a file nor a reason yet.

    gen_art.py jobs.json [OUT_DIR] [--work WORK] [--timeout 240] [--parallel 3]
        Runs `codex exec` once per job (outside Codex only). OUT_DIR defaults to WORK/art. Each picture made is
        recorded (method codex-cli); a failure records nothing and prints a FAILED line.

check.py imports required_art_keys(stats, profile) from here, so both agree on the list.

Privacy: this script lists PNG names under CODEX_HOME/generated_images and copies the one picture it records. It
never opens auth.json, accounts/, private/ or any other Codex or Gemini file. Briefs and search words are the only
text that leaves the machine, and each is first leak-scanned like the deck (check.py): text that names a project
folder, a home path, the account name or an email is refused. The private names come from WORK/stats.json.
"""

import argparse
import concurrent.futures as cf
import contextlib
import datetime
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from lib import denied  # noqa: E402  (check.py is imported lazily: it imports this file)

# The one frame the cards use: a long-exposure, dreamlike photograph of one object on a dark
# ground. The deck recolours it with a gradient map, so the source colours don't matter.
# Keep in sync with references/art.md.
FRAMES = {
    "dreamlike": (
        "Image brief: {brief}, rendered as a dreamlike, ethereal photograph: the subject "
        "partly dissolves into soft blurred gradient light, long-exposure ghosting trails, "
        "heavy film grain, glowing edges, abstract and moody, single subject centred and "
        "clearly recognisable, plain dark background, high contrast between subject and "
        "background. No text, no letters, no logos, no numbers anywhere."
    ),
}

# Only for the nested `codex exec` run: it tells that Codex where to save the picture.
PREAMBLE = (
    "$imagegen Use your image generation tool to create ONE square image, then save it in the "
    "current directory as {key}.png (copy the generated file here). "
)
SUFFIX = " Reply only with the saved filename."

KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
METHODS = ("host-tool", "codex-cli", "antigravity-cli", "gemini-cli", "stock", "drawn", "library")
LATEST_MAX_AGE = 30 * 60      # --latest: only a picture made in the last 30 minutes
PROBE_TIMEOUT = 90            # --check: the one-image Codex CLI test
PROBE_KEEP = 12 * 3600        # a passed probe is trusted this long (each probe spends image quota)
TOOL_WORDS = ("generate_image, image, gpt-image, imagen, nano-banana, flux, fal, replicate, seedream, "
              "or an MCP server that makes images")


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def images_dir() -> Path:
    return codex_home() / "generated_images"


def snapshot() -> set:
    """Paths of every PNG under generated_images (names only, contents never read)."""
    root = images_dir()
    if not root.is_dir():
        return set()
    return {str(p) for p in root.rglob("*.png") if p.is_file()}


def default_work() -> Path:
    t = datetime.date.today()
    return Path.home() / ".ai-wrapped" / str(t.year if t.month > 1 else t.year - 1)  # as collect_all.py


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def emit_next(work, to_stderr=False):
    """The NEXT block (next.py, owned by Flow). JSON modes send it to stderr so stdout stays parseable."""
    sys.stdout.flush()
    try:
        from next import emit
        with contextlib.redirect_stdout(sys.stderr) if to_stderr else contextlib.nullcontext():
            emit(Path(work), "art")
    except Exception:
        pass


# ---------------------------------------------------------------- host

def detect_host() -> str:
    """Which agent runs us: codex, claude, gemini, cursor, opencode or unknown (best effort, env only)."""
    e = os.environ
    if e.get("CODEX_THREAD_ID") or e.get("CODEX_SANDBOX") or e.get("CODEX_SESSION_ID"):
        return "codex"
    if e.get("CLAUDECODE"):
        return "claude"
    if e.get("GEMINI_CLI"):
        return "gemini"
    if e.get("CURSOR_TRACE_ID") or e.get("CURSOR_AGENT"):
        return "cursor"
    if e.get("OPENCODE"):
        return "opencode"
    return "unknown"


# ---------------------------------------------------------------- required keys + manifest

def required_art_keys(stats, profile) -> list:
    """The picture keys a deck with art on must cover, each with a file or a recorded reason.

    archetype, whew; proj-1 .. proj-min(5, projects in stats); topic-1 .. topic-k for the moonlighting rows (themes
    with 10+ prompts, at most 5) when that card is in profile.lineup; then the own "art" key of each wildcard in the
    lineup (a house picture such as "flame" needs nothing). check.py's required_art lists the same keys."""
    stats, profile = stats or {}, profile or {}
    lineup = profile.get("lineup") or []
    keys = ["archetype", "whew"]
    keys += [f"proj-{i}" for i in range(1, min(5, len(stats.get("projects") or [])) + 1)]
    if "moonlighting" in lineup:
        topics = stats.get("topics") or {}
        rows = sum(1 for n in topics.values() if isinstance(n, (int, float)) and n >= 10) if isinstance(topics, dict) else 0
        keys += [f"topic-{i}" for i in range(1, min(5, rows) + 1)]
    house = read_json(HERE.parent / "assets" / "art" / "index.json", {}) or {}
    for w in profile.get("wildcards") or []:
        k = w.get("art") if isinstance(w, dict) and w.get("id") in lineup else None
        if isinstance(k, str) and k.strip() and k.strip() not in house:
            keys.append(k.strip())
    return list(dict.fromkeys(keys))


def manifest_path(work: Path) -> Path:
    return work / "art" / "manifest.json"


def read_manifest(work: Path) -> dict:
    m = read_json(manifest_path(work), {})
    return m if isinstance(m, dict) else {}


def write_entry(work: Path, key: str, entry: dict):
    """Merge one key into the manifest; written to a temp file, then swapped in (never half-written)."""
    art = work / "art"
    art.mkdir(parents=True, exist_ok=True)
    m = read_manifest(work)
    m[key] = entry
    fd, tmp = tempfile.mkstemp(prefix=".manifest-", suffix=".json", dir=art)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, manifest_path(work))


def entry_done(work: Path, e) -> bool:
    if not isinstance(e, dict):
        return False
    if e.get("file") and (work / e["file"]).is_file():
        return True
    return bool(str(e.get("reason") or "").strip())


def missing_keys(work: Path):
    """-> (required keys, the ones with neither a file nor a reason). Needs WORK/stats.json."""
    stats = read_json(work / "stats.json")
    if not isinstance(stats, dict):
        raise ValueError(f"no stats.json in {work}: run aggregate.py first")
    req = required_art_keys(stats, read_json(work / "profile.json", {}))
    m = read_manifest(work)
    return req, [k for k in req if not entry_done(work, m.get(k))]


def insight_count(work: Path):
    p = read_json(work / "profile.json", {})
    ins = p.get("insights") if isinstance(p, dict) else None
    return len(ins) if isinstance(ins, list) else None


def check_from(n, work: Path):
    """None when fine, else a plain error."""
    if n is None:
        return None
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        return f"from must be an insight index (0, 1, 2 ...), got {n!r}"
    have = insight_count(work)
    if have is not None and n >= have:
        return f"from {n}: profile.insights has only {have} entries (0 to {have - 1})"
    return None


# ---------------------------------------------------------------- --record

def sniff(path: Path):
    with open(path, "rb") as f:
        head = f.read(12)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"GIF8"):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


def sha1(path: Path) -> str:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def latest_image(work: Path) -> Path:
    """The newest PNG under generated_images made in the last 30 minutes, not already recorded for another key.
    Inside Codex, the folder of this session (CODEX_THREAD_ID / CODEX_SESSION_ID) is preferred."""
    root = images_dir()
    if not root.is_dir():
        raise ValueError(f"no {root} folder: no picture was made here. Pass --file PATH instead.")
    pngs = [Path(p) for p in snapshot()]
    for sid in (os.environ.get("CODEX_THREAD_ID"), os.environ.get("CODEX_SESSION_ID")):
        mine = [p for p in pngs if sid and p.parent.name == sid]
        if mine:
            pngs = mine
            break
    now = time.time()
    fresh = sorted((p for p in pngs if now - p.stat().st_mtime <= LATEST_MAX_AGE), key=lambda p: p.stat().st_mtime, reverse=True)
    if not fresh:
        raise ValueError(f"no picture under {root} from the last 30 minutes. Make it first, or pass --file PATH.")
    pick = fresh[0]
    taken = {e.get("sha1"): k for k, e in read_manifest(work).items() if isinstance(e, dict) and e.get("sha1")}
    skip = set((read_json(work / "art" / "probe.json", {}) or {}).get("skip") or [])
    fresh = [p for p in fresh if sha1(p) not in skip]  # the --check test picture is never a real one
    if not fresh:
        raise ValueError("the only new picture is the --check test picture. Make this key's picture first, or pass --file PATH.")
    pick = fresh[0]
    h = sha1(pick)
    if h in taken:
        raise ValueError(f"the newest picture is already recorded as '{taken[h]}'. Make this key's picture first, "
                         "or pass --file PATH.")
    return pick


MAX_BYTES = 4 * 1024 * 1024   # a recorded picture or stock photo: 4 MB at most
SVG_BAD_TAGS = {"script", "foreignobject", "iframe", "embed", "object", "audio", "video", "text", "tspan", "textpath"}
EXTERNAL_URL = re.compile(r"url\(\s*['\"]?\s*(?!#|data:image/)", re.I)


def is_svg(path: Path) -> bool:
    with open(path, "rb") as f:
        head = f.read(2048).lstrip(b"\xef\xbb\xbf \t\r\n")
    return head.startswith(b"<svg") or (head.startswith((b"<?xml", b"<!--")) and b"<svg" in head)


def svg_problem(path: Path):
    """None when the SVG is safe to put in a shared deck, else a plain reason. Refuses scripts, on* handlers,
    links out (only #ids and data:image/ URIs), DOCTYPE/entities, foreign HTML, and text (the house rule)."""
    import xml.etree.ElementTree as ET
    raw = path.read_text(encoding="utf-8", errors="replace")
    if re.search(r"<!DOCTYPE|<!ENTITY", raw, re.I):
        return "it has a DOCTYPE or ENTITY"
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        return f"it is not valid SVG XML ({e})"
    local = lambda s: s.rsplit("}", 1)[-1].lower()
    if local(root.tag) != "svg":
        return "the root element is not <svg>"
    for el in root.iter():
        tag = local(el.tag)
        if tag in SVG_BAD_TAGS:
            return f"it has a <{tag}> element" + (" (no text in pictures)" if tag in ("text", "tspan", "textpath") else "")
        if tag == "style" and el.text and (EXTERNAL_URL.search(el.text) or "@import" in el.text.lower()):
            return "its <style> loads something from outside"
        for k, v in el.attrib.items():
            name, val = local(k), (v or "").strip()
            if name.startswith("on"):
                return f"it has an event handler ({name})"
            if "javascript:" in val.lower():
                return "it has a javascript: link"
            if name in ("href", "src") and not (val.startswith("#") or val.lower().startswith("data:image/")):
                return "it links outside the file (only #ids and data:image/ are allowed)"
            if EXTERNAL_URL.search(val):
                return "it loads something from outside with url()"
    return None


def record(work: Path, key: str, file=None, latest=False, reason=None, method=None, frm=None) -> int:
    if not KEY_RE.match(key or ""):
        return fail(f"key must be lowercase letters, digits, - or _: {key!r}")
    err = check_from(frm, work)
    if err:
        return fail(err)

    if reason is not None:
        if not reason.strip():
            return fail("--reason is empty. Say why this key has no custom picture.")
        write_entry(work, key, {"method": method or "library", "file": None, "reason": reason.strip(), "from": frm,
                                "at": now_iso()})
        print(f"recorded {key}: no custom picture ({reason.strip()}). The deck uses a bundled picture for it.")
        return 0

    try:
        src = latest_image(work) if latest else Path(file).expanduser()
    except ValueError as e:
        return fail(str(e))
    if denied(src):
        return fail("that path looks like a credential file; it is never read")
    if not src.is_file():
        return fail(f"no file at {src}")
    if src.stat().st_size > MAX_BYTES:
        return fail(f"{src.name} is over 4 MB. Use a smaller picture.")
    kind = "svg" if is_svg(src) else sniff(src)
    if not kind:
        return fail(f"{src.name} is not an image (PNG, JPEG, WebP, GIF or SVG). Nothing recorded.")
    if kind == "svg":
        why = svg_problem(src)
        if why:
            return fail(f"{src.name} refused: {why}. Nothing recorded.")
        method = method or "drawn"

    art = work / "art"
    art.mkdir(parents=True, exist_ok=True)
    dest = art / f"{key}.{'svg' if kind == 'svg' else 'png'}"
    if kind not in ("png", "svg"):  # convert to PNG when sips (macOS) can; else keep the real format under its own extension
        ok = False
        if shutil.which("sips"):
            r = subprocess.run(["sips", "-s", "format", "png", str(src), "--out", str(dest)], capture_output=True)
            ok = r.returncode == 0 and dest.is_file() and sniff(dest) == "png"
        if not ok:
            dest = art / f"{key}.{kind}"
            shutil.copyfile(src, dest)
    elif not (dest.exists() and os.path.samefile(src, dest)):
        shutil.copyfile(src, dest)
    return finish(work, key, dest, {"method": method or "host-tool", "from": frm})


def finish(work: Path, key: str, dest: Path, entry: dict) -> int:
    rel = dest.relative_to(work).as_posix()
    write_entry(work, key, dict(entry, file=rel, reason=None, sha1=sha1(dest), at=now_iso()))
    frm = entry.get("from")
    print(f"recorded {key}: {rel} ({entry['method']}{'' if frm is None else f', insight {frm}'})")
    print("build.py reads it from art/manifest.json; profile.json needs no change.")
    if frm is None:
        print("note: add --from N next time (the profile.insights index this picture is about).")
    return 0


# ---------------------------------------------------------------- --stylize (stock photo + gradient map)

PUBLIC = re.compile(r"^(cc0|pdm|pd|public[\s-]?domain|cc[\s-]?0)(\s.*)?$", re.I)
CC_BY = re.compile(r"^(cc[\s-]?)?by([\s-]?\d(\.\d)?)?$", re.I)


def palettes() -> dict:
    """The house gradient-map ramps, read from assets/template.html (const PAL), dark to light."""
    text = (HERE.parent / "assets" / "template.html").read_text(encoding="utf-8")
    block = re.search(r"const PAL = \{(.*?)\};", text, re.S)
    pals = {m.group(1): re.findall(r"#[0-9a-fA-F]{6}", m.group(2))
            for m in re.finditer(r"(\w+):\s*\[([^\]]*)\]", block.group(1) if block else "")}
    if not pals:
        raise ValueError("could not read the palettes from assets/template.html")
    return pals


def stops_for(palette: str) -> list:
    pals = palettes()
    if palette in pals:
        return pals[palette]
    stops = [s.strip() for s in palette.split(",")]
    if 2 <= len(stops) <= 6 and all(re.fullmatch(r"#[0-9a-fA-F]{6}", s) for s in stops):
        return stops
    raise ValueError(f"--palette must be one of {', '.join(pals)} or 2 to 6 hex stops, dark to light (#141414,#c2262e,#ffd36b)")


def gradient_svg(data: bytes, mime: str, stops: list, meta: dict) -> str:
    """A square SVG in the house look: the photo (base64) gets long-exposure ghost trails and a soft glow, is turned
    to luminance with deeper darks, mapped dark→light onto the palette stops, then film grain and a dark vignette."""
    import base64
    from xml.sax.saxutils import escape
    ch = lambda i: " ".join(f"{int(s[1 + 2 * i:3 + 2 * i], 16) / 255:.3f}" for s in stops)
    note = escape(" · ".join(f"{k}: {v}" for k, v in meta.items() if v))
    fade = lambda src, a, out: (f'<feComponentTransfer in="{src}" result="{out}"><feFuncA type="linear" slope="{a}"/>'
                                '</feComponentTransfer>\n')
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="1024" height="1024">\n'
        f"<title>{note}</title>\n"
        '<defs><filter id="gm" color-interpolation-filters="sRGB" x="0" y="0" width="100%" height="100%">\n'
        # long-exposure ghosting: two blurred, shifted copies and a wide glow, screened over a softened photo
        '<feGaussianBlur in="SourceGraphic" stdDeviation="1.5" result="base"/>\n'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="12" result="soft"/>\n'
        '<feOffset in="soft" dx="-64" dy="8" result="g1"/>\n'
        '<feOffset in="soft" dx="48" dy="-14" result="g2"/>\n'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="42" result="wide"/>\n'
        + fade("g1", .6, "g1a") + fade("g2", .45, "g2a") + fade("wide", .55, "wa") +
        '<feBlend in="g1a" in2="base" mode="screen" result="m1"/>\n'
        '<feBlend in="g2a" in2="m1" mode="screen" result="m2"/>\n'
        '<feBlend in="wa" in2="m2" mode="screen" result="m3"/>\n'
        # luminance, deeper darks, then the palette
        '<feColorMatrix in="m3" type="matrix" values=".2126 .7152 .0722 0 0 .2126 .7152 .0722 0 0 .2126 .7152 .0722 0 0 0 0 0 1 0"/>\n'
        '<feComponentTransfer><feFuncR type="gamma" exponent="2"/><feFuncG type="gamma" exponent="2"/>'
        '<feFuncB type="gamma" exponent="2"/></feComponentTransfer>\n'
        f'<feComponentTransfer result="mapped"><feFuncR type="table" tableValues="{ch(0)}"/><feFuncG type="table" tableValues="{ch(1)}"/>'
        f'<feFuncB type="table" tableValues="{ch(2)}"/></feComponentTransfer>\n'
        # film grain
        '<feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed="7" result="noise"/>\n'
        '<feColorMatrix in="noise" type="matrix" values=".33 .33 .33 0 0 .33 .33 .33 0 0 .33 .33 .33 0 0 0 0 0 0 .16" result="grain"/>\n'
        '<feBlend in="grain" in2="mapped" mode="overlay"/></filter>\n'
        '<radialGradient id="vg" cx="50%" cy="50%" r="72%"><stop offset="45%" stop-color="#000" stop-opacity="0"/>'
        '<stop offset="100%" stop-color="#000" stop-opacity=".92"/></radialGradient></defs>\n'
        f'<image width="1024" height="1024" preserveAspectRatio="xMidYMid slice" filter="url(#gm)" '
        f'href="data:{mime};base64,{base64.b64encode(data).decode()}"/>\n'
        '<rect width="1024" height="1024" fill="url(#vg)"/>\n'
        "</svg>\n"
    )


def stylize(work: Path, key: str, file, palette, source, license_, author=None, query=None, frm=None) -> int:
    if not KEY_RE.match(key or ""):
        return fail(f"key must be lowercase letters, digits, - or _: {key!r}")
    err = check_from(frm, work)
    if err:
        return fail(err)
    lic = (license_ or "").strip()
    by = CC_BY.match(lic)
    if not (PUBLIC.match(lic) or by):
        return fail(f"licence {lic!r} is not allowed. Use only CC0, public domain or CC BY (no SA, NC or ND).")
    lic = ("CC BY " + by.group(2).strip(" -")).strip() if by and by.group(2) else "CC BY" if by else \
        "CC0" if re.match(r"(?i)^cc[\s-]?0", lic) else "Public domain"
    if by and not (author or "").strip():
        return fail("a CC BY photo needs --author NAME (the attribution)")
    if not re.match(r"^https?://\S+$", source or ""):
        return fail("--source must be the photo's web page (http or https)")
    if not (query or "").strip():
        return fail('--query "WORDS" is required: the words you searched (they are checked for private names)')
    _, refused = screen([{"key": key, "brief": query}], work)
    if refused:
        return fail("the search words name something private. Search again with plain object words.")
    try:
        stops = stops_for(palette or "violet")
    except ValueError as e:
        return fail(str(e))
    src = Path(file).expanduser()
    if denied(src) or not src.is_file():
        return fail(f"no photo at {src}")
    if src.stat().st_size > MAX_BYTES:
        return fail(f"{src.name} is over 4 MB. Download a smaller size.")
    kind = sniff(src)
    if kind not in ("png", "jpg", "webp"):
        return fail(f"{src.name} is not a JPEG, PNG or WebP photo")
    data, mime = src.read_bytes(), {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}[kind]
    if shutil.which("sips"):  # smaller deck: 1024 px JPEG when macOS can make one
        tmp = Path(tempfile.mkdtemp(prefix="aiw-"))
        try:
            out = tmp / "a.jpg"
            r = subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "80", "-Z", "1024", str(src),
                                "--out", str(out)], capture_output=True)
            if r.returncode == 0 and out.is_file() and sniff(out) == "jpg":
                data, mime = out.read_bytes(), "image/jpeg"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    meta = {"photo": source, "licence": lic, "author": (author or "").strip() or None}
    dest = work / "art" / f"{key}.svg"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(gradient_svg(data, mime, stops, meta), encoding="utf-8")
    return finish(work, key, dest, {"method": "stock", "from": frm, "source": source, "license": lic,
                                    "author": meta["author"], "query": query.strip(), "palette": palette or "violet"})


def now_iso() -> str:
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def fail(msg) -> int:
    print(f"[gen_art] error: {msg}", file=sys.stderr)
    return 2


# ---------------------------------------------------------------- --check (the ladder)

def codex_cli_state() -> dict:
    """Codex CLI installed and logged in with ChatGPT? Runs only `codex --version` and `codex login status`."""
    exe = shutil.which("codex")
    out = {"codex": bool(exe), "path": exe, "version": None, "login": "none", "note": ""}
    if not exe:
        out["note"] = "not installed"
        return out
    try:
        v = subprocess.run([exe, "--version"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=20)
        out["version"] = (v.stdout or v.stderr).strip() or None
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        s = subprocess.run([exe, "login", "status"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)
        text = (s.stdout + "\n" + s.stderr).lower()
    except (OSError, subprocess.TimeoutExpired):
        out["login"], out["note"] = "unknown", "`codex login status` did not answer"
        return out
    if "chatgpt" in text and "not logged" not in text:
        out["login"] = "chatgpt"
    elif "api key" in text or "api_key" in text:
        out["login"], out["note"] = "api_key", "logged in with an API key, which can't make pictures; `codex login` with ChatGPT"
    elif "not logged" in text:
        out["note"] = "not logged in; run `codex login` (ChatGPT Plus or higher)"
    else:
        out["login"], out["note"] = "unknown", "could not read `codex login status`"
    return out


def probe_codex(work: Path) -> tuple:
    """One real tiny picture through `codex exec`. -> (ok, note). A pass is kept for 12 h in WORK/art/probe.json."""
    cache = work / "art" / "probe.json"
    c = read_json(cache, {})
    if isinstance(c, dict) and c.get("ok") and time.time() - float(c.get("t") or 0) < PROBE_KEEP:
        return True, "a test picture worked in the last 12 hours"
    print(f"[gen_art] probing: asking Codex for one tiny test picture (up to {PROBE_TIMEOUT} s)...", file=sys.stderr)
    tmp = Path(tempfile.mkdtemp(prefix="aiw-probe-"))
    before = set(snapshot())
    try:
        res, err = Runner(tmp, PROBE_TIMEOUT).attempt({"key": "probe", "brief": "a small white pebble"}, 1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # the test picture must never be taken for a real one by --latest
    made = [sha1(Path(f)) for f in set(snapshot()) - before if Path(f).is_file()]
    if made:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({**(c if isinstance(c, dict) else {}), "skip": sorted(set((c or {}).get("skip") or []) | set(made))}), encoding="utf-8")
        except OSError:
            pass
        c = read_json(cache, {})
    if res:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"ok": True, "t": time.time(), "skip": (c or {}).get("skip") or []}), encoding="utf-8")
        except OSError:
            pass
        return True, f"a test picture worked ({res['seconds']} s)"
    return False, f"the test picture failed ({err})"


def gemini_state() -> dict:
    """gemini on PATH and a nanobanana extension folder? Lists folder names only, opens no Gemini file."""
    ext = Path.home() / ".gemini" / "extensions"
    names = [p.name for p in ext.iterdir() if p.is_dir() and "nanobanana" in p.name.lower()] if ext.is_dir() else []
    return {"gemini": bool(shutil.which("gemini")), "nanobanana": bool(names)}


HOST_NOTES = {
    "claude": "Claude Code has no built-in image tool: look for an image MCP in your tool list",
    "gemini": "Gemini CLI: the nanobanana extension's image tool, if it is in your tool list",
    "cursor": "Cursor: an image tool from an MCP server, if it is in your tool list",
    "opencode": "OpenCode: an image tool from an MCP server, if it is in your tool list",
}
SETUP_QUESTION = ("Do you have ChatGPT Plus or higher? I can set up Codex to draw your pictures: install it with "
                  "`npm i -g @openai/codex`, then you sign in with `codex login`.")
RUNG_NAMES = {1: "your own image tool", 2: "Codex CLI from gen_art.py", 3: "Antigravity CLI (agy)",
              4: "Gemini CLI + nanobanana", 5: "offer to set up Codex", 6: "stock photo + gradient map",
              7: "draw it yourself (SVG)", 8: "bundled pictures"}
NO = (False, "no", "declined", "skip")


def ladder(work: Path, probe=True) -> dict:
    """Seven rungs, best first, each with a status: yes / check / maybe / ask / unknown / no."""
    host = detect_host()
    answers = read_json(work / "answers.json", {})
    answers = answers if isinstance(answers, dict) else {}
    rungs = []

    def rung(method, status, note):
        rungs.append({"rung": len(rungs) + 1, "method": method, "status": status, "note": note})

    # 1: the host's own image tool
    if host == "codex":
        rung("host-tool", "yes", "you are inside Codex: image_gen.imagegen is built in (or write $imagegen)")
    else:
        rung("host-tool", "check", f"{HOST_NOTES.get(host, 'look in your tool list')}: {TOOL_WORDS}")

    # 2: the Codex CLI from this script, proven by one real picture
    cx = {"codex": bool(shutil.which("codex")), "login": None, "probe": None}
    if host == "codex":
        rung("codex-cli", "no", "inside Codex a nested `codex exec` has no network and can't write ~/.codex; never run jobs here")
    elif not cx["codex"]:
        rung("codex-cli", "no", "Codex CLI not installed")
    else:
        st = codex_cli_state()
        cx.update(login=st["login"], version=st["version"])
        if st["login"] != "chatgpt":
            rung("codex-cli", "no", st["note"])
        elif not probe:
            rung("codex-cli", "unknown", "logged in with ChatGPT, but not tested (--no-probe); only a real picture proves it")
        else:
            ok, note = probe_codex(work)
            cx["probe"] = ok
            rung("codex-cli", "yes" if ok else "no", note)

    # 3: the Antigravity CLI: its agent has a built-in generate_image tool (seen working: agy -p, ~40 s a picture)
    agy = bool(shutil.which("agy"))
    if agy:
        rung("antigravity-cli", "maybe", "agy is installed: its agent draws with generate_image when the user is signed in; try one key first")
    else:
        rung("antigravity-cli", "no", "Antigravity CLI (agy) not installed")

    # 4: Gemini CLI + nanobanana
    g = gemini_state()
    if g["gemini"] and g["nanobanana"]:
        rung("gemini-cli", "maybe", "installed, not tested here (it needs its own Gemini API key)")
    else:
        rung("gemini-cli", "no", "Gemini CLI with the nanobanana extension is not installed")

    # 4: offer to set up Codex (the user signs in themselves)
    if host == "codex":
        rung("setup", "no", "not needed inside Codex")
    elif answers.get("art_setup") in NO:
        rung("setup", "no", "the user said no to setting up Codex")
    elif cx["codex"] and cx["login"] == "chatgpt":
        rung("setup", "no", "Codex is already set up" + ("; its test picture failed" if cx["probe"] is False else ""))
    elif answers.get("art_setup") == "yes":
        rung("setup", "do", "the user said yes: " + ("" if cx["codex"] else "install Codex, then ") + "they sign in with `codex login`")
    elif cx["codex"]:
        rung("setup", "ask", "Codex is installed but not signed in with ChatGPT: ask the user to run `codex login`")
    else:
        rung("setup", "ask", "ask the user if they have ChatGPT Plus; if yes, install Codex, they sign in")

    # 5: stock photo, only with the user's yes to online search
    if answers.get("stock") is True:
        rung("stock", "yes", "the user allowed online search: CC0, public domain or CC BY photos, generic search words only")
    else:
        rung("stock", "no", "the user did not allow online search (answers.stock)")

    rung("drawn", "yes", "write a simple SVG yourself: one object, no text")
    rung("library", "yes", "last: only with a reason recorded per key")

    st = {r["method"]: r["status"] for r in rungs}
    if host == "codex":
        use = "host-tool"
    else:
        use = next(m for m, ok in (("codex-cli", ("yes",)), ("antigravity-cli", ("maybe",)), ("gemini-cli", ("maybe",)), ("setup", ("ask", "do")),
                                   ("stock", ("yes",)), ("drawn", ("yes",))) if st[m] in ok)
    return {"host": host, "first": "host-tool" if host == "codex" else "host-tool-if-listed", "use": use,
            "rungs": rungs, "image_gen_ready": st["codex-cli"] == "yes", "setup_question": SETUP_QUESTION if st["setup"] == "ask" else None,
            "codex": cx, "gemini": g, "generated_images_dir": str(images_dir()), "work": str(work)}


def steps(r: dict) -> list:
    """The one recommended next action, as exact plain lines."""
    py = f"python3 {HERE / 'gen_art.py'}"
    W = r["work"]
    jobs = f"{W}/art/jobs.json"
    rec = f"{py} --work {W} --record KEY"
    head = [f"Write {jobs}: one job per key that `{py} --missing --work {W}` lists,",
            '  each {"key", "from": <insight index>, "brief"}; the brief turns a habit, number or phrase from this person into one object.',
            f"Then: {py} {jobs} --prompts --work {W}   (prints key, from and the prompt to send)"]
    tail = [f"Last: {py} --missing --work {W}   (must list nothing)",
            "A key no rung could make: " + rec + ' --reason "why" (bundled picture), and tell the user.']
    if r["host"] == "codex":
        return ["USE rung 1: your own image tool, image_gen.imagegen (or write $imagegen). Do not run gen_art.py jobs here.",
                "If no image tool shows, search your tools for 'image' first (it may be deferred).", *head,
                "For each job, one at a time:",
                "  1. call image_gen.imagegen with that prompt (one square picture);",
                f"  2. {rec} --latest --method host-tool --from N", *tail]
    use = r["use"]
    n = next(x["rung"] for x in r["rungs"] if x["method"] == use)
    out = ["USE rung 1 if your tool list has an image tool. It is the best path:", *head,
           "  For each job: call your image tool with that prompt (one square picture), save the file, then",
           f"  {rec} --file PATH --method host-tool --from N",
           f"No image tool? USE rung {n} ({RUNG_NAMES[n]}):"]
    if use == "codex-cli":
        out += [f"  {py} {jobs} --work {W}   (makes and records each one; read every FAILED line)"]
    elif use == "antigravity-cli":
        out += [f"  mkdir -p {W}/art/incoming, then for each job, one at a time (about 40 s each):",
                f"  cd {W}/art/incoming && agy -p \"Use your image generation tool to make one square picture: PROMPT "
                f"Save it as {W}/art/incoming/KEY.png and print its path.\" --print-timeout 300s",
                f"  {rec} --file {W}/art/incoming/KEY.png --method antigravity-cli --from N",
                "  If agy fails (not signed in, no quota), stop using it and run --check again: it moves down the ladder."]
    elif use == "gemini-cli":
        out += ["  Gemini CLI with nanobanana, if it works (not tested here): for each prompt,",
                "  gemini --yolo -p '/generate \"PROMPT\"', find the new PNG it saved (often ./nanobanana-output/), then",
                f"  {rec} --file PATH --method gemini-cli --from N",
                "  If it fails, run --check again with answers.art_setup recorded, or go down the ladder."]
    elif use == "setup":
        if r["setup_question"]:
            out += ["  ASK the user, then wait for the answer:", f"  \"{SETUP_QUESTION}\"",
                    "  Record it: python3 " + str(HERE / "next.py") + f" --work {W} --record art_setup '<yes|no>'"]
        else:
            out += ["  The user already said yes to setting up Codex."]
        out += ["  On yes: if `codex` is missing, run `npm i -g @openai/codex` yourself; then the user runs `codex login`",
                "  in their own terminal (never sign in for them). On no: run --check again; it moves down the ladder.",
                f"  Then: {py} --check --work {W}"]
    elif use == "stock":
        out += ["  Search with plain object words from the brief only (never a project, name, place or company):",
                "  https://api.openverse.org/v1/images/?q=WORDS&license=cc0,pdm,by (no key), Wikimedia Commons, or your web search.",
                "  Add \"black background\" to the words. Pick one object near the middle on a dark, plain background;",
                "  skip bright busy scenes. Keep only CC0, public domain or CC BY (note the author). Download it, then:",
                f"  {py} --work {W} --stylize KEY --file PHOTO --palette violet --source URL --license by --author NAME "
                "--query \"WORDS\" --from N"]
    else:
        out += ["  Write a simple SVG yourself: square viewBox, one object, flat shapes in greys (dark ground, mid-grey",
                "  object, light highlights; the deck recolours by brightness), no text, no scripts, no links. Then:",
                f"  {rec} --file KEY.svg --method drawn --from N"]
    return out + tail


def print_ladder(r: dict):
    print("AI Wrapped pictures: what can draw here")
    print(f"host: {r['host']}")
    for x in r["rungs"]:
        print(f"  {x['rung']}. {RUNG_NAMES[x['rung']]:<27} {x['status'].upper():<7} {x['note']}")
    print()
    for line in steps(r):
        print(line)


# ---------------------------------------------------------------- jobs

def image_prompt(job: dict) -> str:
    """Frame + brief: what an image tool gets."""
    frame = job.get("frame") or "dreamlike"
    tmpl = FRAMES.get(frame, frame)
    if "{brief}" not in tmpl:
        raise ValueError(f"unknown frame {frame!r} (use {', '.join(FRAMES)} or text with {{brief}})")
    return tmpl.replace("{brief}", job["brief"].strip().rstrip("."))


def build_prompt(job: dict) -> str:
    """The nested `codex exec` prompt: where to save, then the image prompt."""
    return PREAMBLE.format(key=job["key"]) + image_prompt(job) + SUFFIX


def load_jobs(path: str, work: Path) -> list:
    jobs = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(jobs, list):
        raise ValueError("jobs file must be a JSON list")
    seen = set()
    for j in jobs:
        if not isinstance(j, dict) or not j.get("key"):
            raise ValueError(f"each job needs a key and a brief: {j!r}")
        if not isinstance(j.get("brief"), str) or not j["brief"].strip():
            raise ValueError(f"job '{j['key']}' has an empty brief. Write one object from this person's data.")
        if not KEY_RE.match(j["key"]):
            raise ValueError(f"key must be lowercase letters, digits, - or _: {j['key']!r}")
        if j["key"] in seen:
            raise ValueError(f"duplicate key {j['key']!r}")
        seen.add(j["key"])
        err = check_from(j.get("from"), work)
        if err:
            raise ValueError(f"job '{j['key']}': {err}")
        if j.get("from") is None:
            print(f"[gen_art] {j['key']}: warn, no \"from\" (the insight this picture is about)", file=sys.stderr)
        image_prompt(j)  # validates the frame
    return jobs


class Runner:
    def __init__(self, out: Path, timeout: int):
        self.out = out
        self.logs = out / "logs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.lock = threading.Lock()
        self.claimed = set()   # generated_images paths already assigned to a job
        self.baseline = snapshot()

    def _find_image(self, key: str, tmp: Path, before: set, log_text: str):
        # 1. The PNG Codex was asked to save in its working directory.
        named = tmp / f"{key}.png"
        if named.is_file():
            return named, "workdir"
        pngs = sorted(tmp.rglob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
        if pngs:
            return pngs[0], "workdir"
        with self.lock:
            fresh = [p for p in snapshot() - before - self.baseline - self.claimed]
            # 2. A new PNG inside the session folder this job's log names.
            ids = set(UUID_RE.findall(log_text.lower()))
            mine = [p for p in fresh if Path(p).parent.name.lower() in ids]
            if mine:
                pick = max(mine, key=lambda p: os.path.getmtime(p))
                self.claimed.add(pick)
                return Path(pick), "generated_images (session match)"
            # No session match: don't guess. A lone new image may come from another Codex session the user runs at the
            # same time, and it would end up in a deck they share.
        return None, f"no image found ({len(fresh)} unattributed new images)"

    def attempt(self, job: dict, n: int):
        key = job["key"]
        prompt = build_prompt(job)
        tmp = Path(tempfile.mkdtemp(prefix=f"aiw-{key}-"))
        log_path = self.logs / f"{key}.attempt{n}.log"
        before = snapshot()
        cmd = [shutil.which("codex") or "codex", "exec", "--enable", "image_generation", "-s", "workspace-write",
               "--skip-git-repo-check", "-C", str(tmp), prompt]
        t0 = time.time()
        status = "ok"
        try:
            with open(log_path, "w", encoding="utf-8") as log:
                log.write(f"# job {key} attempt {n}\n# prompt: {prompt}\n\n")
                log.flush()
                proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    proc.wait(timeout=self.timeout)
                except subprocess.TimeoutExpired:
                    status = f"timeout after {self.timeout}s"
                    if os.name == "nt":  # no process groups on Windows
                        proc.kill()
                        proc.wait()
                    else:
                        try:
                            os.killpg(proc.pid, signal.SIGTERM)
                            proc.wait(timeout=10)
                        except (ProcessLookupError, subprocess.TimeoutExpired):
                            try:
                                os.killpg(proc.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                            proc.wait()
            if status == "ok" and proc.returncode != 0:
                status = f"codex exited {proc.returncode}"
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
            img, how = self._find_image(key, tmp, before, log_text)
            if img is None:
                return None, status if status != "ok" else how
            dest = self.out / f"{key}.png"
            shutil.copyfile(img, dest)
            return {"key": key, "file": str(dest), "source": how,
                    "seconds": round(time.time() - t0, 1)}, None
        except OSError as e:
            return None, f"error: {e}"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def run(self, job: dict):
        reasons = []
        for n in (1, 2):  # one retry
            res, err = self.attempt(job, n)
            if res:
                res["attempts"] = n
                return res, None
            reasons.append(err)
            print(f"[gen_art] {job['key']}: attempt {n} failed: {err}", file=sys.stderr)
        return None, {"key": job["key"], "reason": "; ".join(reasons),
                      "logs": str(self.logs / f"{job['key']}.attempt*.log")}


def screen(jobs: list, work: Path) -> tuple:
    """Leak-scan every brief against the user's private names. -> (jobs that may be sent, refused [{key, reason}])."""
    from check import leak_scan, private_tokens  # here, not at the top: check.py imports this file
    S = read_json(work / "stats.json")
    if not isinstance(S, dict):
        print(f"[gen_art] no stats.json at {work}; pass --work", file=sys.stderr)
        sys.exit(2)
    hard, soft = private_tokens(S)
    ok, refused = [], []
    for j in jobs:
        errs, warns = [], []
        frame = j.get("frame") or "dreamlike"
        text = j["brief"] if frame in FRAMES else j["brief"] + " " + frame  # only what the agent wrote, never the house frame
        leak_scan(text, "brief", hard, soft, errs.append, warns.append)
        if errs:  # never echo the private name itself
            print(f"[gen_art] {j['key']}: refused, the brief names something private (a project folder, home path, account name or email)",
                  file=sys.stderr)
            refused.append({"key": j["key"], "reason": "brief names something private; rewrite it"})
            continue
        if warns:
            print(f"[gen_art] {j['key']}: warn, the brief uses an ordinary word that is also part of a project folder name", file=sys.stderr)
        ok.append(j)
    return ok, refused


def loud_failures(failed: list):
    for f in failed:
        print(f"FAILED: {f['key']} — no custom picture. Retry, use your own image tool, or record a reason.", file=sys.stderr)


def run_jobs(jobs: list, refused: list, out: Path, work: Path, a) -> int:
    out.mkdir(parents=True, exist_ok=True)
    runner = Runner(out, a.timeout)
    ok, failed = [], list(refused)
    order = {j["key"]: i for i, j in enumerate(jobs + refused)}
    src = {j["key"]: j for j in jobs}
    with cf.ThreadPoolExecutor(max_workers=max(1, min(3, a.parallel))) as pool:
        futs = {pool.submit(runner.run, j): j for j in jobs}
        for f in cf.as_completed(futs):
            res, err = f.result()
            if res:
                ok.append(res)
                print(f"[gen_art] {res['key']}: ok ({res['seconds']}s, {res['source']})", file=sys.stderr)
            else:
                failed.append(err)
    for res in ok:  # every picture made lands in WORK/art and the manifest
        dest = work / "art" / f"{res['key']}.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not (dest.exists() and os.path.samefile(res["file"], dest)):
            shutil.copyfile(res["file"], dest)
        write_entry(work, res["key"], {"method": "codex-cli", "file": dest.relative_to(work).as_posix(), "reason": None,
                                       "from": src[res["key"]].get("from"), "sha1": sha1(dest), "at": now_iso()})
    ok.sort(key=lambda r: order[r["key"]])
    failed.sort(key=lambda r: order[r["key"]])
    print(json.dumps({"ok": ok, "failed": failed}, indent=2))
    loud_failures(failed)
    return 0 if not failed else 1


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jobs", nargs="?", help="JSON job list [{key, from, brief}]")
    ap.add_argument("out", nargs="?", help="output folder for a Codex CLI run (default WORK/art)")
    ap.add_argument("--work", help="the run's folder (default ~/.ai-wrapped/<year>)")
    ap.add_argument("--check", action="store_true", help="print the ladder: what can draw here, and the path to use")
    ap.add_argument("--json", action="store_true", help="with --check or --missing: JSON for machines")
    ap.add_argument("--no-probe", action="store_true", help="with --check: skip the one-picture Codex CLI test")
    ap.add_argument("--prompts", action="store_true", help="print each job's prompt and run nothing")
    ap.add_argument("--missing", action="store_true", help="list required picture keys with no file and no reason")
    ap.add_argument("--record", metavar="KEY", help="record one key in the manifest")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--file", help="with --record: the picture to copy in")
    src.add_argument("--latest", action="store_true", help="with --record: the newest PNG under $CODEX_HOME/generated_images")
    src.add_argument("--reason", help="with --record: why this key has no custom picture")
    ap.add_argument("--method", choices=METHODS, help="with --record: how the picture was made")
    ap.add_argument("--from", dest="frm", type=int, help="with --record or --stylize: the profile.insights index it is about")
    ap.add_argument("--stylize", metavar="KEY", help="turn a stock photo (--file) into WORK/art/KEY.svg with a house gradient map")
    ap.add_argument("--palette", help="with --stylize: thermal, violet, ember, infrared, indigo, blaze, mint, or hex stops dark to light")
    ap.add_argument("--source", help="with --stylize: the photo's web page")
    ap.add_argument("--license", help="with --stylize: CC0, public domain (pdm) or CC BY")
    ap.add_argument("--author", help="with --stylize: the photographer (required for CC BY)")
    ap.add_argument("--query", help="with --stylize: the words you searched (leak-scanned)")
    ap.add_argument("--timeout", type=int, default=240, help="seconds per attempt (default 240)")
    ap.add_argument("--parallel", type=int, default=3, help="jobs at once (max 3)")
    a = ap.parse_args()
    work = Path(a.work).expanduser().resolve() if a.work else default_work()

    if a.check:
        r = ladder(work, probe=not a.no_probe)
        if a.json:
            print(json.dumps(dict(r, steps=steps(r)), indent=2))
        else:
            print_ladder(r)
        emit_next(work, to_stderr=a.json)
        return 0

    if a.stylize:
        if not a.file:
            return fail("--stylize needs --file PHOTO")
        if not work.is_dir():
            return fail(f"no run folder at {work}; pass --work")
        rc = stylize(work, a.stylize, a.file, a.palette, a.source, a.license, a.author, a.query, a.frm)
        emit_next(work)
        return rc

    if a.record:
        if not (a.file or a.latest or a.reason is not None):
            return fail("--record needs --file PATH, --latest or --reason \"why\"")
        if not work.is_dir():
            return fail(f"no run folder at {work}; pass --work")
        rc = record(work, a.record, a.file, a.latest, a.reason, a.method, a.frm)
        emit_next(work)
        return rc

    if a.missing:
        try:
            req, miss = missing_keys(work)
        except ValueError as e:
            return fail(str(e))
        answers = read_json(work / "answers.json", {})
        off = isinstance(answers, dict) and answers.get("art") is False
        if a.json:
            print(json.dumps({"art": not off, "required": req, "missing": [] if off else miss}, indent=2))
        elif off:
            print("answers.art is false: no pictures needed.")
        elif miss:
            print(f"{len(miss)} of {len(req)} picture keys have no file and no reason: {', '.join(miss)}")
            print('Make each one (gen_art.py --check shows how), or record why not: --record KEY --reason "why".')
        else:
            print(f"all {len(req)} picture keys are done: {', '.join(req)}")
        emit_next(work, to_stderr=a.json)
        return 1 if miss and not off else 0

    if not a.jobs:
        ap.print_usage(sys.stderr)
        return 2
    try:
        jobs = load_jobs(a.jobs, work)
    except (OSError, ValueError, KeyError) as e:
        return fail(f"bad jobs file: {e}")
    jobs, refused = screen(jobs, work)

    if a.prompts:
        print(json.dumps([{"key": j["key"], "from": j.get("from"), "prompt": image_prompt(j)} for j in jobs], indent=2))
        loud_failures(refused)
        emit_next(work, to_stderr=True)
        return 0 if not refused else 1

    if detect_host() == "codex":
        print("[gen_art] You are inside Codex. A second Codex started from here has no network, so every job would "
              "fail. Use your own image tool instead: run gen_art.py --check for the steps.", file=sys.stderr)
        loud_failures(refused + [{"key": j["key"]} for j in jobs])
        return 2
    if not shutil.which("codex"):
        failed = refused + [{"key": j["key"], "reason": "codex not installed"} for j in jobs]
        print(json.dumps({"ok": [], "failed": failed}, indent=2))
        loud_failures(failed)
        return 1
    out = Path(a.out).expanduser().resolve() if a.out else work / "art"
    rc = run_jobs(jobs, refused, out, work, a)
    emit_next(work, to_stderr=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
