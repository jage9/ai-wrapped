#!/usr/bin/env python3
"""Set up one eval case: build a synthetic fixture home in the current directory and write the env file that points
the skill's scripts at it.

    python3 dev/eval_scaffold.py <fixture> [--remote] [--dir DIR]

Run from the run's workspace (the `claude plugin eval` scaffold cwd, or any empty folder for a local run). It writes:

  .aiw/<fixture>/     the synthetic home from make_fixtures.py (the other homes and expect.json are removed)
  aiw-env.sh          `export` lines: HOME, CLAUDE_CONFIG_DIR, CODEX_HOME, XDG_DATA_HOME, AIW_SYSROOT (all the fixture),
                      SSH_CONNECTION with --remote; it unsets every other variable the collectors or detect.py read

A scaffold can't change the environment of the agent run that follows it, so each case's prompt tells the agent to
start its shell commands with `. ./aiw-env.sh && `. Don't source the file in the shell that launches the agent: it
would move the agent's own HOME and CLAUDE_CONFIG_DIR (its login and settings) into the fixture.

Fixtures (dev/make_fixtures.py): solo-claude, solo-codex, duel, squad, extras-only, empty.
"""
import argparse
import datetime
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

DEV = Path(__file__).resolve().parent
FIXTURES = ['solo-claude', 'solo-codex', 'duel', 'squad', 'extras-only', 'empty']
# read by detect.py or a collector; a value left over from the real machine would point a script outside the fixture
UNSET = ['GEMINI_CLI_HOME', 'GROK_HOME', 'QWEN_HOME', 'AMP_DATA_DIR', 'OLLAMA_MODELS', 'HF_HOME', 'APPDATA', 'LOCALAPPDATA',
         'SSH_CONNECTION', 'SSH_TTY', 'CLAUDE_CODE_REMOTE', 'CODESPACES', 'GITPOD_WORKSPACE_ID', 'CODEX_SANDBOX', 'container']
TEMPISH = re.compile(r'(^|/)(private/)?tmp/|/scratchpad|/T/|/Temp/|scratch-workspaces')  # lib.project_key's scratch test


def skill_year(today):
    """The year the skill picks with no year named: January -> last year, otherwise this year (SKILL.md)."""
    return today.year - 1 if today.month == 1 else today.year


def playwright_cache():
    """Playwright looks for its Chromium under HOME; keep the real cache visible once HOME moves to the fixture."""
    if os.environ.get('PLAYWRIGHT_BROWSERS_PATH'):
        return os.environ['PLAYWRIGHT_BROWSERS_PATH']
    for p in (Path.home() / 'Library' / 'Caches' / 'ms-playwright', Path.home() / '.cache' / 'ms-playwright'):
        if p.is_dir():
            return str(p)
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('fixture', choices=FIXTURES)
    ap.add_argument('--remote', action='store_true', help='mark the machine as an SSH box (sets SSH_CONNECTION)')
    ap.add_argument('--dir', default='.', help='workspace to set up (default: the current directory)')
    a = ap.parse_args()

    ws = Path(a.dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    build = ws / '.aiw'
    year = skill_year(datetime.date.today())
    # make_fixtures writes absolute paths into the history (cwd fields, Claude's project folder names), so build the
    # homes where they will stay instead of moving them afterwards
    r = subprocess.run([sys.executable, str(DEV / 'make_fixtures.py'), '--out', str(build), '--year', str(year)],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit(f'make_fixtures.py failed:\n{r.stderr}')
    for p in build.iterdir():  # leave only the named home: no answer key, no other homes for the agent to find
        if p.name != a.fixture:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    home = build / a.fixture

    env = {'HOME': home, 'CLAUDE_CONFIG_DIR': home / '.claude', 'CODEX_HOME': home / '.codex',
           'XDG_DATA_HOME': home / '.local' / 'share', 'AIW_SYSROOT': home, 'GIT_CONFIG_NOSYSTEM': '1'}
    if a.remote:
        env['SSH_CONNECTION'] = '203.0.113.7 52114 198.51.100.20 22'  # documentation-range addresses
    pw = playwright_cache()
    if pw:
        env['PLAYWRIGHT_BROWSERS_PATH'] = pw
    lines = ['# written by dev/eval_scaffold.py: points the ai-wrapped scripts at a synthetic fixture home',
             f'# fixture: {a.fixture}  year: {year}  remote: {"yes" if a.remote else "no"}',
             'unset ' + ' '.join(k for k in UNSET if k not in env)]
    lines += [f'export {k}={shlex.quote(str(v))}' for k, v in env.items()]
    (ws / 'aiw-env.sh').write_text('\n'.join(lines) + '\n')
    print(f'fixture {a.fixture} ({year}) at {home}\nenv file {ws / "aiw-env.sh"}')
    if TEMPISH.search(str(home)):
        print('WARNING: the fixture sits under a temp/scratch path. lib.project_key tests that pattern on the full cwd '
              'before stripping HOME, so every project becomes (scratch) and the projects card is not eligible. '
              'Use --dir with a non-temp folder until the scripts strip HOME first.', file=sys.stderr)


if __name__ == '__main__':
    main()
