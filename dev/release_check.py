#!/usr/bin/env python3
"""Scan the repo for anything personal before a publish. Exit 1 on any hit.

    python3 dev/release_check.py [--deny-file ~/.ai-wrapped-deny.txt]

Checks every file that would ship (skips .gitignored build/test folders):
- the owner's home path, username, machine-specific paths, emails other than allowed ones
- project names from the owner's own history: pass them in a local deny file (one term per line, never committed)
- real headline numbers from the owner's deck (also via the deny file)
- secrets: API-key shapes, private keys
- files that should never ship: *.jsonl, stats/combined/extras json, *.sqlite, *.db, *.pkl, portraits, renders
"""
import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {'.git', 'node_modules', '__pycache__', 'fixtures', 'out', 'work'}
SKIP_FILES = {'release_check.py'}
PUBLIC = ('technonium', 'harshitchaudhari', 'Harshit Chaudhari')  # the owner's chosen public credit
ALLOWED_EMAILS = {'noreply@anthropic.com', 'codex@openai.com', 'test@example.invalid'}
BAD_NAMES = re.compile(r'(\.jsonl|\.sqlite|\.db|\.pkl|\.mp4|\.mov|(^|/)(stats|combined|extras|codex_stats|antigravity_stats)\.json|portrait|selfie)$', re.I)
SECRETS = [re.compile(p) for p in (r'sk-[A-Za-z0-9_-]{20,}', r'ghp_[A-Za-z0-9]{30,}', r'github_pat_[A-Za-z0-9_]{30,}', r'xox[bap]-[A-Za-z0-9-]{10,}',
                                    r'AKIA[0-9A-Z]{16}', r'-----BEGIN [A-Z ]*PRIVATE KEY-----', r'AIza[0-9A-Za-z_-]{35}',
                                    r'eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.', r'(?i)bearer\s+[A-Za-z0-9._~+/-]{20,}',
                                    r'\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2,3}\b',  # private IPs
                                    r'\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.\d{1,3}){2}\b', r'[a-z0-9-]+\.ts\.net\b')]  # Tailscale
EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')


def shipped_files():
    for dp, dns, fns in os.walk(ROOT):
        dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.endswith('-workspace')]
        for f in fns:
            if f not in SKIP_FILES and f != '.DS_Store' and '.local.' not in f:  # *.local.* is gitignored
                yield Path(dp) / f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--deny-file', default=str(Path.home() / '.ai-wrapped-deny.txt'),
                    help='local list of private terms (project names, headline numbers); never commit it')
    a = ap.parse_args()
    home = str(Path.home())
    user = Path.home().name
    deny = [home, f'/Users/{user}', f'/home/{user}', '/private/tmp/claude-', 'scratchpad/']
    if len(user) >= 4:
        deny.append(user)
    if Path(a.deny_file).exists():
        deny += [l.strip() for l in open(a.deny_file) if l.strip() and not l.startswith('#')]
    else:
        print(f'note: no deny file at {a.deny_file}; add your project names and real headline numbers there')
    pats = [re.compile(r'(?<![\w/])' + re.escape(t) + r'(?![\w])', re.I) for t in deny]
    hits = 0
    n = 0
    for f in shipped_files():
        n += 1
        rel = f.relative_to(ROOT)
        if BAD_NAMES.search(str(rel)):
            print(f'FILE   {rel}: this kind of file must not ship'); hits += 1
            continue
        try:
            text = f.read_text(errors='strict')
        except (UnicodeDecodeError, OSError):
            raw = f.read_bytes().lower()  # binary (png, webp, woff2): metadata can carry a path or a name
            for t in deny:
                if len(t) >= 4 and t.lower().encode() in raw:
                    print(f'PRIVATE {rel}: binary contains a denied term'); hits += 1
            continue
        for i, line in enumerate(text.splitlines(), 1):
            for p in pats:
                if p.search(line) and not (p.pattern.lower().find(re.escape(user).lower()) >= 0 and any(x.lower() in line.lower() for x in PUBLIC)):
                    print(f'PRIVATE {rel}:{i}: matches a denied term'); hits += 1
            for p in SECRETS:
                if p.search(line):
                    print(f'SECRET {rel}:{i}: looks like a credential'); hits += 1
            for e in EMAIL.findall(line):
                if e.lower() not in ALLOWED_EMAILS and not e.lower().endswith(('@example.com', '.invalid')):
                    print(f'EMAIL  {rel}:{i}: {e}'); hits += 1
    print(f'{n} files scanned, {hits} problem(s)')
    sys.exit(1 if hits else 0)


if __name__ == '__main__':
    main()
