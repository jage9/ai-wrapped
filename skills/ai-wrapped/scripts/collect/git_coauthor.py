#!/usr/bin/env python3
"""Local git history -> rows/git.json. No network.

Finds repos under common code folders (lib.CODE_DIRS; never ~/Documents or ~/Desktop, which raise macOS privacy
prompts) or --roots, counts this year's commits by you (your git user.email,
used locally only) and how many carry an AI co-author trailer. Output is counts only: no repo names, no messages.
"""
import argparse
import datetime
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import CODE_DIRS, HOME, empty_source, log, save, window  # noqa: E402

AGENTS = [('claude', re.compile(r'anthropic\.com|\bclaude\b', re.I)), ('codex', re.compile(r'openai\.com|\bcodex\b|chatgpt', re.I)),
          ('copilot', re.compile(r'copilot|github-actions', re.I)), ('cursor', re.compile(r'cursor', re.I)),
          ('gemini', re.compile(r'gemini|google\.com', re.I)), ('other AI', re.compile(r'\b(ai|bot|agent|devin|aider|amp|droid)\b', re.I))]


def find_repos(roots, depth=3):
    out = []
    for r in roots:
        r = Path(r)
        if not r.is_dir():
            continue
        for dirpath, dirnames, _ in os.walk(r):
            rel = len(Path(dirpath).relative_to(r).parts)
            if '.git' in dirnames:
                out.append(dirpath)
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if not d.startswith('.') and d not in ('node_modules', 'venv', '.venv', 'build', 'dist', 'Library')]
            if rel >= depth:
                dirnames[:] = []
    return sorted(set(out))


def git(args, cwd=None):
    try:
        # a repo's own config must not run anything: no signature checks (gpg.program), no fsmonitor hook
        return subprocess.run(['git', '-c', 'log.showSignature=false', '-c', 'gpg.program=false', '-c', 'core.fsmonitor=false'] + args, cwd=cwd, capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', required=True)
    ap.add_argument('--year', type=int, default=datetime.date.today().year)
    ap.add_argument('--roots', nargs='*')
    a = ap.parse_args()
    start, end = window(a.year)
    src = empty_source('git', 'Git commits')
    emails = {e.strip().lower() for e in git(['config', '--global', '--get-all', 'user.email']).splitlines() if e.strip()}
    roots = a.roots or [str(HOME / r) for r in CODE_DIRS]
    repos = find_repos(roots)
    seen, mine, ai, by_agent, by_month, repos_active = set(), 0, 0, {}, {}, 0
    for repo in repos:
        out = git(['log', '--all', f'--since=@{int(start)}', f'--until=@{int(end)}', '--no-merges',
                   '--format=%H%x1f%at%x1f%ae%x1f%(trailers:key=Co-authored-by,valueonly,separator=%x1e)%x1d'], cwd=repo)
        hit = False
        for rec in out.split('\x1d'):
            parts = rec.lstrip('\n').split('\x1f')  # not strip(): Python counts \x1f as whitespace and would eat an empty trailer field
            if len(parts) < 4 or parts[0] in seen:
                continue
            seen.add(parts[0])
            if emails and parts[2].lower() not in emails:
                continue
            hit = True
            mine += 1
            m = datetime.datetime.fromtimestamp(int(parts[1])).strftime('%Y-%m')
            v = by_month.setdefault(m, [0, 0]); v[0] += 1
            co = parts[3]
            who = next((name for name, rx in AGENTS if co and rx.search(co)), None)
            if who:
                ai += 1; v[1] += 1
                by_agent[who] = by_agent.get(who, 0) + 1
        repos_active += hit
    if mine:
        src['extra']['git'] = dict(commits=mine, ai_coauthored=ai, share=round(ai / mine, 3), by_agent=by_agent,
                                   by_month=dict(sorted(by_month.items())), repos=repos_active, email_filter=bool(emails))
        if not emails:
            src['notes'].append('no global git user.email: counted every author')
    src['found'] = bool(mine)
    p = save(a.work, 'git', src)
    log(f'git: {len(repos)} repos scanned, {mine} commits, {ai} with an AI co-author -> {p}')


if __name__ == '__main__':
    main()
