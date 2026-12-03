#!/usr/bin/env python3
"""Run every collector, then aggregate. One command for the agent:

    python3 collect_all.py [--work ~/.ai-wrapped/2026] [--year 2026] [--only claude,codex] [--skip cursor] [--github] [--chat FILE ...]

Also runs collect/generic.py for every WORK/specs/*.json (tools the user agreed to add).

Collectors run in parallel, each fails soft (a crash in one never stops the others). --github is opt-in because it
calls the GitHub API through the user's own `gh` login. Prints one line per source and the path to summary.md.
Tools left out with --skip/--only are written to WORK/exclude.json, so a later `aggregate.py --work WORK --topics ...`
leaves them out too. When nothing at all is found it says so in one line and writes stats.json {"empty": true}.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
COLLECTORS = ['claude', 'codex', 'gemini_cli', 'antigravity', 'opencode', 'kilo', 'cursor', 'grok', 'voice', 'local_models', 'git_coauthor', 'apps']
SLOW_FIRST = ['claude', 'codex']  # biggest logs; they get their own process pools
UTF8 = dict(os.environ, PYTHONUTF8='1')  # Windows defaults to cp1252; every file this skill reads or writes is UTF-8
ROWS = dict(gemini_cli='gemini', git_coauthor='git', chat_export='chat')  # collector -> rows/<name>.json when they differ
ALIAS = {v: k for k, v in ROWS.items()}  # --skip/--only take stats keys too: gemini -> gemini_cli


def default_year():
    t = datetime.date.today()
    return t.year if t.month > 1 else t.year - 1


def run(name, work, year, extra=()):
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, str(HERE / 'collect' / f'{name}.py'), '--work', str(work), '--year', str(year), *extra],
                           capture_output=True, text=True, timeout=900, env=UTF8, encoding='utf-8', errors='replace')
        ok = r.returncode == 0
        lines = r.stderr.strip().splitlines()
        if ok and name == 'generic':  # one line per spec, so every added tool is confirmed
            msg = ' | '.join(lines[-8:])
        else:
            msg = (lines or [''])[-1] if ok else (lines or ['failed'])[-1]
    except subprocess.TimeoutExpired:
        ok, msg = False, 'timed out after 15 min'
    return name, ok, msg, time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--year', type=int, default=default_year())
    ap.add_argument('--work')
    ap.add_argument('--only', default='')
    ap.add_argument('--skip', default='')
    ap.add_argument('--github', action='store_true', help='also read GitHub contributions via gh (network)')
    ap.add_argument('--topics')
    ap.add_argument('--chat', nargs='+', help='official chat export files (ChatGPT / Claude.ai zip or conversations.json, Gemini MyActivity.json)')
    a = ap.parse_args()
    work = Path(a.work).expanduser() if a.work else Path.home() / '.ai-wrapped' / str(a.year)
    work.mkdir(parents=True, exist_ok=True)
    os.chmod(work.parent, 0o700) if work.parent.name == '.ai-wrapped' else None
    os.chmod(work, 0o700)
    only = {ALIAS.get(x, x) for x in a.only.split(',') if x}
    skip = {ALIAS.get(x, x) for x in a.skip.split(',') if x}

    def keep(n):
        return (not only or n in only) and n not in skip

    names = [n for n in COLLECTORS if keep(n)]
    jobs = [(n, ()) for n in names]
    if a.github:
        jobs.append(('github', ('--yes',)))
    if a.chat:
        jobs.append(('chat_export', tuple(str(Path(f).expanduser()) for f in a.chat)))
    specs, skipped = [], [ROWS.get(n, n) for n in COLLECTORS if n not in names]
    for f in sorted((work / 'specs').glob('*.json')) if (work / 'specs').is_dir() else []:
        try:
            tool = str(json.load(open(f, encoding='utf-8')).get('tool') or '')
        except (OSError, ValueError, AttributeError):
            tool = ''  # a broken spec still goes to generic.py, which reports it
        if keep(tool):
            specs.append(f)
        elif tool:
            skipped.append(tool)
    if specs:  # tools the user agreed to add, described by the agent (collect/generic.py)
        jobs.append(('generic', ('--spec', *map(str, specs))))
    # a fresh run never mixes in an older run's output: drop this machine's rows (and spec rows) before collecting.
    # Rows copied from other machines (rows/claude-laptop.json) keep their own names and stay.
    rows = work / 'rows'
    for n in COLLECTORS + ['github', 'chat_export']:
        (rows / f'{ROWS.get(n, n)}.json').unlink(missing_ok=True)
    for f in rows.glob('spec_*.json') if rows.is_dir() else []:
        f.unlink()
    (work / 'exclude.json').write_text(json.dumps(skipped), encoding='utf-8')  # aggregate.py reads it on every run
    t0 = time.time()
    print(f'collecting {a.year} into {work}', flush=True)
    # claude + codex use multiprocessing internally; run them alongside the light collectors
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(run, n, work, a.year, e) for n, e in sorted(jobs, key=lambda j: j[0] not in SLOW_FIRST)]
        for f in futs:
            name, ok, msg, dt = f.result()
            print(f"  {'ok ' if ok else 'ERR'} {name:<13} {dt:5.1f}s  {msg}", flush=True)
    cmd = [sys.executable, str(HERE / 'aggregate.py'), '--work', str(work), '--year', str(a.year)]
    if a.topics:
        cmd += ['--topics', a.topics]
    r = subprocess.run(cmd, capture_output=True, text=True, env=UTF8, encoding='utf-8', errors='replace')
    print(r.stdout.strip() or r.stderr.strip())
    try:
        empty = r.returncode == 0 and json.load(open(work / 'stats.json', encoding='utf-8')).get('empty')
    except (OSError, ValueError):
        empty = False
    if empty:  # aggregate.py printed the one line that says so
        sys.exit(0)
    print(f'done in {time.time() - t0:.0f}s -> read {work / "summary.md"}')
    sys.exit(r.returncode)


if __name__ == '__main__':
    main()
