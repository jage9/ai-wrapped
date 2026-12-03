#!/usr/bin/env python3
"""Generate AI Wrapped cover art with Codex's built-in image generation.

Stdlib only. Runs `codex exec` headless, one job per image, and copies each
result to <out>/<key>.png.

    gen_art.py --check
        Is Codex installed and logged in with ChatGPT? (image generation needs a
        ChatGPT Plus or higher login; it is disabled under API-key auth)

    gen_art.py jobs.json OUT_DIR [--timeout 240] [--parallel 3] [--work WORK]
        jobs.json: [{"key": "proj-1", "brief": "a pair of dice tumbling"}]
        frame (optional) defaults to "dreamlike", the only house frame (see
        references/art.md); literal frame text containing {brief} also works.
        Prints a summary JSON {"ok": [...], "failed": [...]} on stdout.

    gen_art.py jobs.json --prompts
        Print the full prompt for each job and run nothing. Use it to send the same
        frames to another image tool.

Privacy: this script reads only the generated_images folder under CODEX_HOME
(listing PNGs). It never opens auth.json, accounts or any other Codex file. The
prompt (frame + brief) is the only thing sent anywhere, by Codex itself, and
every prompt is first leak-scanned like the deck (check.py): a brief that names a
project folder, a home path, the account name or an email is refused. The
private names come from WORK/stats.json (--work, default ~/.ai-wrapped/<year>).
"""

import argparse
import concurrent.futures as cf
import datetime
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

PREAMBLE = (
    "$imagegen Use your image generation tool to create ONE square image, then save it in the "
    "current directory as {key}.png (copy the generated file here). "
)
SUFFIX = " Reply only with the saved filename."

KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check import leak_scan, private_tokens  # noqa: E402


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


# ---------------------------------------------------------------- --check

def check() -> dict:
    exe = shutil.which("codex")
    out = {
        "codex": bool(exe),
        "path": exe,
        "version": None,
        "login": "none",
        "image_gen_ready": False,
        "generated_images_dir": str(images_dir()),
        "note": "",
    }
    if not exe:
        out["note"] = "Codex CLI not found. Install it (npm i -g @openai/codex) or use another image tool."
        return out
    try:
        v = subprocess.run([exe, "--version"], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=20)
        out["version"] = (v.stdout or v.stderr).strip() or None
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        s = subprocess.run([exe, "login", "status"], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=30)
        text = (s.stdout + "\n" + s.stderr).lower()
    except (OSError, subprocess.TimeoutExpired):
        out["login"] = "unknown"
        out["note"] = "`codex login status` did not answer."
        return out
    if "chatgpt" in text and "not logged" not in text:
        out["login"] = "chatgpt"
        out["image_gen_ready"] = True
        out["note"] = ("Logged in with ChatGPT. Image generation needs Plus or higher, uses roughly "
                       "3-5x the quota of a normal turn per image, and may hit a daily cap.")
    elif "api key" in text or "api_key" in text:
        out["login"] = "api_key"
        out["note"] = "Logged in with an API key: Codex image generation is disabled. Run `codex login` with ChatGPT, or use another image tool."
    elif "not logged" in text:
        out["note"] = "Not logged in. Run `codex login` (ChatGPT Plus or higher)."
    else:
        out["login"] = "unknown"
        out["note"] = "Could not read the login state from `codex login status`."
    return out


# ---------------------------------------------------------------- jobs

def build_prompt(job: dict) -> str:
    frame = job.get("frame") or "dreamlike"
    tmpl = FRAMES.get(frame, frame)
    if "{brief}" not in tmpl:
        raise ValueError(f"unknown frame {frame!r} (use {', '.join(FRAMES)} or text with {{brief}})")
    body = tmpl.replace("{brief}", job["brief"].strip().rstrip("."))
    return PREAMBLE.format(key=job["key"]) + body + SUFFIX


def load_jobs(path: str) -> list:
    jobs = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(jobs, list):
        raise ValueError("jobs file must be a JSON list")
    seen = set()
    for j in jobs:
        if not isinstance(j, dict) or not j.get("key") or not j.get("brief"):
            raise ValueError(f"each job needs key and brief: {j!r}")
        if not KEY_RE.match(j["key"]):
            raise ValueError(f"key must be lowercase letters, digits, - or _: {j['key']!r}")
        if j["key"] in seen:
            raise ValueError(f"duplicate key {j['key']!r}")
        seen.add(j["key"])
        build_prompt(j)  # validates the frame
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
            # same time, and it would end up in a deck they share. The card falls back to the house art instead.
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


def default_work() -> Path:
    t = datetime.date.today()
    return Path.home() / ".ai-wrapped" / str(t.year if t.month > 1 else t.year - 1)  # as collect_all.py


def screen(jobs: list, work) -> tuple:
    """Leak-scan every prompt against the user's private names. -> (jobs that may be sent, refused [{key, reason}])."""
    stats = Path(work).expanduser() / "stats.json" if work else default_work() / "stats.json"
    try:
        S = json.loads(stats.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"[gen_art] no stats.json at {stats}; pass --work", file=sys.stderr)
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jobs", nargs="?", help="JSON job list [{key, frame, brief}]")
    ap.add_argument("out", nargs="?", help="output directory")
    ap.add_argument("--check", action="store_true", help="report whether Codex image generation is ready")
    ap.add_argument("--prompts", action="store_true", help="print each job's full prompt and exit")
    ap.add_argument("--timeout", type=int, default=240, help="seconds per attempt (default 240)")
    ap.add_argument("--parallel", type=int, default=3, help="jobs at once (max 3)")
    ap.add_argument("--work", help="the run's folder, for its private names (default ~/.ai-wrapped/<year>)")
    a = ap.parse_args()

    if a.check:
        r = check()
        print(json.dumps(r, indent=2))
        return 0 if r["image_gen_ready"] else 1
    if not a.jobs:
        ap.print_usage(sys.stderr)
        return 2
    try:
        jobs = load_jobs(a.jobs)
    except (OSError, ValueError, KeyError) as e:
        print(f"[gen_art] bad jobs file: {e}", file=sys.stderr)
        return 2
    jobs, refused = screen(jobs, a.work)
    if a.prompts:
        print(json.dumps({j["key"]: build_prompt(j) for j in jobs}, indent=2))
        return 0 if not refused else 1
    if not a.out:
        ap.print_usage(sys.stderr)
        return 2
    if not shutil.which("codex"):
        print(json.dumps({"ok": [], "failed": refused + [{"key": j["key"], "reason": "codex not installed"} for j in jobs]}, indent=2))
        return 1

    out = Path(a.out).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    runner = Runner(out, a.timeout)
    ok, failed = [], list(refused)
    order = {j["key"]: i for i, j in enumerate(jobs + refused)}
    with cf.ThreadPoolExecutor(max_workers=max(1, min(3, a.parallel))) as pool:
        futs = {pool.submit(runner.run, j): j for j in jobs}
        for f in cf.as_completed(futs):
            res, err = f.result()
            if res:
                ok.append(res)
                print(f"[gen_art] {res['key']}: ok ({res['seconds']}s, {res['source']})", file=sys.stderr)
            else:
                failed.append(err)
    ok.sort(key=lambda r: order[r["key"]])
    failed.sort(key=lambda r: order[r["key"]])
    print(json.dumps({"ok": ok, "failed": failed}, indent=2))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
