#!/usr/bin/env python3
"""Cursor (IDE + cursor-agent CLI) -> rows/cursor.json. Best effort: Cursor's storage is undocumented.

Sources:
- IDE: <User>/globalStorage/state.vscdb, table cursorDiskKV: composerData:<id> (createdAt, lastUpdatedAt) and
  bubbleId:<composer>:<bubble> (type 1 = you, text, createdAt). Tokens are mostly not stored locally.
- CLI: ~/.cursor/projects/*/agent-transcripts/**/*.jsonl (role/content lines).
If the schema has moved, run scripts/probe.py on the file and adapt; never guess numbers.
"""
import glob
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import claude_dir_project, HOME, active_seconds, cli, empty_source, features, log, parse_ts, read_text, ro, save, window  # noqa: E402


def state_db():
    if sys.platform == 'darwin':
        return HOME / 'Library' / 'Application Support' / 'Cursor' / 'User' / 'globalStorage' / 'state.vscdb'
    if sys.platform.startswith('win'):
        return Path(os.environ.get('APPDATA', '')) / 'Cursor' / 'User' / 'globalStorage' / 'state.vscdb'
    return HOME / '.config' / 'Cursor' / 'User' / 'globalStorage' / 'state.vscdb'


def text_of(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return ' '.join(x.get('text', '') for x in c if isinstance(x, dict))
    return ''


def main():
    a = cli()
    start, end = window(a.year)
    src = empty_source('cursor', 'Cursor')
    stamps = {}
    db = state_db()
    if db.exists():
        try:
            con = ro(db)
            comp = {}
            for k, v in con.execute("select key, value from cursorDiskKV where key like 'composerData:%'"):
                try:
                    j = json.loads(v)
                except (TypeError, ValueError):
                    continue
                ts = parse_ts(j.get('createdAt'))
                if ts and start <= ts < end:
                    comp[k.split(':', 1)[1]] = ts
            for k, v in con.execute("select key, value from cursorDiskKV where key like 'bubbleId:%'"):
                parts = k.split(':')
                if len(parts) < 3 or parts[1] not in comp:
                    continue
                try:
                    j = json.loads(v)
                except (TypeError, ValueError):
                    continue
                ts = parse_ts(j.get('createdAt')) or comp[parts[1]]
                stamps.setdefault(parts[1], []).append(ts)
                if j.get('type') == 1 and (j.get('text') or '').strip():
                    src['prompts'].append(dict(t=round(ts, 1), s=parts[1], proj='(cursor)', **features(j['text'])))
            for cid, ts in comp.items():
                stamps.setdefault(cid, []).append(ts)
        except Exception as e:
            src['notes'].append(f'Cursor state DB unreadable ({type(e).__name__}); run probe.py on it and adapt')
    for f in glob.glob(str(HOME / '.cursor' / 'projects' / '*' / 'agent-transcripts' / '**' / '*.jsonl'), recursive=True):
        mt = os.path.getmtime(f)
        if mt < start:
            continue
        sid = Path(f).stem
        slug = Path(f).parts[Path(f).parts.index('projects') + 1]  # the encoded absolute path, e.g. Users-sam-Projects-app
        proj = claude_dir_project('-' + slug.lstrip('-'))
        try:
            fh = read_text(f)
        except OSError:
            continue
        for line in fh:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            ts = parse_ts(d.get('timestamp') or d.get('createdAt')) or mt
            if not (start <= ts < end):
                continue
            stamps.setdefault(sid, []).append(ts)
            role = d.get('role') or (d.get('message') or {}).get('role')
            if role == 'user':
                txt = text_of(d.get('content') or (d.get('message') or {}).get('content'))
                if txt.strip():
                    src['prompts'].append(dict(t=round(ts, 1), s=sid, proj=proj, approx=int(ts == mt), **features(txt)))
    for sid, st in stamps.items():
        src['sessions'].append(dict(s=sid, proj='(cursor)', start=min(st), end=max(st), active=round(active_seconds(st)), sub=0))
    if src['sessions']:
        src['notes'].append('Cursor does not store token counts locally; tokens cards leave Cursor out.')
    src['found'] = bool(src['sessions'])
    p = save(a.work, 'cursor', src)
    log(f'cursor: {len(src["prompts"])} prompts, {len(src["sessions"])} sessions -> {p}')


if __name__ == '__main__':
    main()
