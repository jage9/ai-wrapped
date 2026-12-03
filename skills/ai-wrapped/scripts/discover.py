#!/usr/bin/env python3
"""Find AI history this skill has no collector for. Metadata only: folder names, file counts, sizes, dates, and the
TABLE NAMES of SQLite files (never rows). Prints candidates the agent can offer to include via generic.py.

    python3 discover.py [--json] [--budget 12]

Where it looks (shallow, time-boxed): ~/.<dir> (CLI tools), ~/.config, ~/.local/share, ~/Library/Application Support,
%APPDATA% / %LOCALAPPDATA%, and the extension storage of every VS Code-family editor there (Code, Cursor, Windsurf,
Antigravity, VSCodium, ...), where agents like Cline, Roo, Kilo or Continue keep their tasks. Never ~/Documents or
~/Desktop (reading them raises macOS privacy prompts).
A folder is a candidate when its name looks AI-related (keywords below), or, for CLI folders (~/.<dir>, ~/.config,
~/.local/share), when it has the shape of chat history (a sessions/chats/threads/... folder, JSONL logs, or a SQLite
table named like messages/conversations/sessions/recordings/transcripts). Any agent counts, known or not.
Never looked into: messaging, mail, browsers, password managers, system folders (DENY below), and the sources the
bundled collectors already read.
"""
import argparse
import datetime
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import APP_DENY as DENY, HOME, denied  # noqa: E402

NAME = re.compile(r'(^|[^a-z])(ai|llm|gpt|chat|agent|assistant|copilot|claude|codex|gemini|grok|kimi|qwen|deepseek|mistral|llama|ollama|'
                  r'whisper|voice|dictat|transcri|speech|wispr|aqua|otter|fireflies|granola|cursor|windsurf|cline|roo|kilo|aider|goose|'
                  r'amp|droid|factory|warp|zed|continue|tabby|jan|lmstudio|perplexity|poe|raycast|hermes|openclaw|opencode|antigravity|'
                  r'model|prompt|cody|tabnine|devin|jules|codeium|augment|kiro|trae|void|lovable|bolt)([^a-z]|$)', re.I)
SHAPE_DIRS = {'sessions', 'session', 'chats', 'chat', 'conversations', 'threads', 'history', 'transcripts', 'recordings',
              'dictations', 'messages', 'agent-transcripts', 'logs'}
SHAPE_TABLES = re.compile(r'^(messages?|conversations?|sessions?|chats?|threads?|recordings?|transcripts?|transcriptions?|'
                          r'dictations?|history|prompts?|turns?|events?)$', re.I)
NOISE = re.compile(r'^(node_modules|\.git|caches?|cache2|code cache|gpucache|shadercache|crashpad|crashes|blob_storage|'
                   r'\.npm|\.cargo|\.rustup|\.pyenv|\.nvm|\.gradle|\.m2|\.docker|\.vscode-server|site-packages|venv|\.venv|'
                   r'extensions|models|blobs|weights)$', re.I)
HANDLED = re.compile(r'^(\.?(claude|codex|gemini|grok|cursor|ollama|lmstudio|ai-wrapped|local|config|cache)|claude|codex|antigravity|cursor|'
                     r'opencode|kilo|ai\.opencode\.desktop|superwhisper|wispr flow|huggingface)([-_ .].*)?$', re.I)  # bundled collectors read these
CHAT_SHAPE = {'sessions', 'session', 'chats', 'chat', 'conversations', 'threads', 'transcripts', 'recordings', 'dictations', 'agent-transcripts'}


EDITORS = re.compile(r'^(code|code - insiders|vscodium|cursor|windsurf|antigravity|trae|kiro|void|positron)$', re.I)


def roots():
    r = [(HOME, 'dot'), (HOME / '.config', 'xdg'), (HOME / '.local' / 'share', 'xdg'), (HOME / 'Library' / 'Application Support', 'app')]
    for env in ('APPDATA', 'LOCALAPPDATA'):
        if os.environ.get(env):
            r.append((Path(os.environ[env]), 'app'))
    return [(p, k) for p, k in r if p.is_dir()]


def tables(db):
    try:
        con = sqlite3.connect(Path(db).resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
        names = [n for (n,) in con.execute("select name from sqlite_master where type='table'")]
        con.close()
        return names
    except sqlite3.Error:
        return None  # encrypted or locked


def inspect(d, deadline, cap=4000):
    files, size, newest, oldest = 0, 0, 0, None
    shape, dbs, jsonl = set(), [], 0
    for dp, dns, fns in os.walk(d):
        depth = len(Path(dp).relative_to(d).parts)
        dns[:] = [x for x in dns if not NOISE.match(x) and not DENY.search(x) and depth < 5]
        for x in dns:
            if x.lower() in SHAPE_DIRS:
                shape.add(x.lower())
        for f in fns:
            p = Path(dp) / f
            if denied(p):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            files += 1; size += st.st_size; newest = max(newest, st.st_mtime); oldest = min(oldest or st.st_mtime, st.st_mtime)
            if f.endswith(('.jsonl', '.jsonl.zst', '.ndjson')):
                jsonl += 1
            if f.endswith(('.sqlite', '.sqlite3', '.db', '.vscdb')) and len(dbs) < 6:
                dbs.append(p)
            if files >= cap or time.time() > deadline:
                break
        if files >= cap or time.time() > deadline:
            break
    tabs = {}
    for db in dbs:
        t = tables(db)
        if t is None:  # locked or encrypted: worth a mention only if the name says it holds chats
            if re.search(r'chat|conv|message|history|record|transcri|enc', db.name, re.I) and 'Partitions' not in db.parts:
                tabs[str(db.relative_to(d))] = 'unreadable (encrypted?)'
            continue
        tabs[str(db.relative_to(d))] = [x for x in t if SHAPE_TABLES.match(x)]
    return dict(files=files, mb=round(size / 1e6, 1), jsonl=jsonl, shape=sorted(shape),
                tables={k: v for k, v in tabs.items() if v}, oldest=day(oldest), newest=day(newest))


def day(t):
    return datetime.datetime.fromtimestamp(t).strftime('%Y-%m-%d') if t else None


def editor(app, deadline, year_start):
    """Agents that live inside a VS Code-family editor: one candidate per AI-looking extension folder with history in it,
    plus the editor's own chat sessions (Copilot Chat and the built-in chat keep them per workspace). Counts only."""
    out, user = [], app / 'User'
    try:
        exts = sorted(os.scandir(user / 'globalStorage'), key=lambda e: e.name.lower())
    except OSError:
        exts = []
    for e in exts:
        if time.time() > deadline or not e.is_dir(follow_symlinks=False):
            continue
        if not NAME.search(re.sub(r'[._-]', ' ', e.name)):  # saoudrizwan.claude-dev, kilocode.kilo-code, continue.continue
            continue
        info = inspect(Path(e.path), deadline)
        if not info['files'] or not (info['shape'] or info['jsonl'] or info['tables'] or os.path.exists(os.path.join(e.path, 'tasks'))):
            continue
        if info['newest'] and datetime.datetime.fromisoformat(info['newest']).timestamp() < year_start:
            continue
        out.append(dict(path=str(Path(e.path)).replace(str(HOME), '~', 1), why=f'extension in {app.name}', **info))
    sessions, newest = 0, 0
    for f in user.glob('workspaceStorage/*/chatSessions/*.json'):
        if time.time() > deadline:
            break
        try:
            newest = max(newest, f.stat().st_mtime); sessions += 1
        except OSError:
            pass
    if sessions and newest >= year_start and not HANDLED.match(app.name):  # Cursor/Antigravity chats: bundled collectors
        out.append(dict(path=str(user / 'workspaceStorage').replace(str(HOME), '~', 1) + '/*/chatSessions', why=f'{app.name} chat',
                        files=sessions, mb=0, jsonl=0, shape=['chatSessions'], tables={}, oldest=None, newest=day(newest)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--budget', type=float, default=12, help='seconds')
    a = ap.parse_args()
    deadline = time.time() + a.budget
    year_start = datetime.datetime(datetime.date.today().year - (datetime.date.today().month == 1), 1, 1).timestamp()
    out = []
    for root, kind in roots():
        try:
            entries = sorted(os.scandir(root), key=lambda e: e.name.lower())
        except OSError:
            continue
        for e in entries:
            if time.time() > deadline:
                break
            n = e.name
            if not e.is_dir(follow_symlinks=False) or DENY.search(n):
                continue
            if kind != 'dot' and EDITORS.match(n):  # before HANDLED: Cursor/Antigravity's own chats are collected, their extensions aren't
                out += editor(Path(e.path), deadline, year_start)
                continue
            if HANDLED.match(n) or (kind == 'dot' and not n.startswith('.')):
                continue
            named = bool(NAME.search(re.sub(r'([a-z])([A-Z])', r'\1 \2', n.lstrip('.'))))  # MacWhisper -> Mac Whisper
            if not named and kind == 'app':
                continue
            info = inspect(Path(e.path), deadline)
            if not info['files']:
                continue
            shaped = bool(info['shape'] or info['jsonl'] or info['tables'])
            strong = bool(set(info['shape']) & CHAT_SHAPE or any(isinstance(v, list) for v in info['tables'].values()))
            if not ((named and shaped) or (kind in ('dot', 'xdg') and strong and (info['jsonl'] or info['tables']))):
                continue
            if info['newest'] and datetime.datetime.fromisoformat(info['newest']).timestamp() < year_start:
                continue  # nothing touched this year
            out.append(dict(path=str(Path(e.path)).replace(str(HOME), '~', 1), why='name+shape' if named else 'shape', **info))
    if a.json:
        print(json.dumps(out, indent=1))
        return
    if not out:
        print('No other AI history found.')
        return
    print('Possible AI history without a bundled collector (metadata only):')
    for c in out:
        bits = [c['why'], f"{c['files']} files", f"{c['mb']} MB", f"{c['oldest'] or '?'}..{c['newest']}"]
        if c['jsonl']:
            bits.append(f"{c['jsonl']} jsonl")
        if c['shape']:
            bits.append('folders: ' + ','.join(c['shape']))
        if c['tables']:
            bits.append('tables: ' + '; '.join(f"{k}={v}" for k, v in c['tables'].items()))
        print(f"  {c['path']}  ({', '.join(bits)})")


if __name__ == '__main__':
    main()
