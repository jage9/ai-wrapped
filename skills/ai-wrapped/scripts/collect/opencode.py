#!/usr/bin/env python3
"""OpenCode -> rows/opencode.json.

Source: ${XDG_DATA_HOME:-~/.local/share}/opencode/opencode.db (v1.2+): session (tokens_*, cost, model, directory,
parent_id), message (data.role), part (data.type == text). Older installs: storage/{session,message,part} JSON files.
"""
import glob
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import HOME, active_seconds, add_usage, cli, columns, empty_source, features, log, parse_ts, project_key, ro, save, window  # noqa: E402


def data_dir(name='opencode'):
    base = Path(os.environ.get('XDG_DATA_HOME') or HOME / '.local' / 'share')
    if sys.platform.startswith('win'):
        base = Path(os.environ.get('LOCALAPPDATA', '')) if not os.environ.get('XDG_DATA_HOME') else base
    return base / name


def main(tool='opencode', label='OpenCode'):
    """Also reads forks that keep OpenCode's schema (Kilo: collect/kilo.py calls main('kilo', 'Kilo'))."""
    a = cli()
    start, end = window(a.year)
    src = empty_source(tool, label)
    db = data_dir(tool) / f'{tool}.db'
    if not db.exists():
        if (data_dir(tool) / 'storage').is_dir():
            src['notes'].append('legacy OpenCode JSON storage found; only the SQLite format (v1.2+) is read')
        save(a.work, tool, src)
        log(f'{tool}: not found')
        return
    con = ro(db)
    scols = columns(con, 'session')
    want = [c for c in ('id', 'parent_id', 'directory', 'time_created', 'time_updated', 'model', 'cost', 'tokens_input', 'tokens_output',
                        'tokens_reasoning', 'tokens_cache_read', 'tokens_cache_write', 'summary_additions', 'summary_deletions') if c in scols]
    sess = {}
    cost = 0.0
    for row in con.execute(f'select {", ".join(want)} from session'):
        r = dict(zip(want, row))
        ts = parse_ts(r.get('time_created'))
        if ts is None or not (start <= ts < end):
            continue
        sess[r['id']] = dict(r, ts=ts, proj=project_key(r.get('directory')), stamps=[ts])
        cost += float(r.get('cost') or 0)
        model = r.get('model')
        if isinstance(model, str) and model.startswith('{'):
            try:
                model = json.loads(model).get('modelID') or model
            except ValueError:
                pass
        # a session total, not per request: no long-context tier can be told apart
        add_usage(src, ts, model, r.get('tokens_input'), (r.get('tokens_output') or 0) + (r.get('tokens_reasoning') or 0),
                  r.get('tokens_cache_read'), r.get('tokens_cache_write'), prompt=0)
    # user messages -> their text parts
    users, msg_sid = {}, {}
    for mid, sid, tc, data in con.execute('select id, session_id, time_created, data from message'):
        if sid not in sess:
            continue
        msg_sid[mid] = sid
        try:
            d = json.loads(data)
        except (TypeError, ValueError):
            continue
        ts = parse_ts(tc)
        if ts and start <= ts < end:
            sess[sid]['stamps'].append(ts)
        if d.get('role') == 'user' and ts and start <= ts < end:
            users[mid] = (sid, ts, [])
    for mid, data in con.execute('select message_id, data from part'):
        if mid not in msg_sid:
            continue
        try:
            d = json.loads(data)
        except (TypeError, ValueError):
            continue
        if d.get('type') == 'text' and not d.get('synthetic') and mid in users:
            users[mid][2].append(d.get('text') or '')
        elif d.get('type') == 'tool':
            src['tools'][d.get('tool') or '?'] = src['tools'].get(d.get('tool') or '?', 0) + 1
    for mid, (sid, ts, texts) in users.items():
        txt = '\n'.join(texts).strip()
        if txt and not sess[sid].get('parent_id'):
            src['prompts'].append(dict(t=round(ts, 1), s=sid, proj=sess[sid]['proj'], **features(txt)))
    for sid, v in sess.items():
        src['sessions'].append(dict(s=sid, proj=v['proj'], start=min(v['stamps']), end=max(v['stamps']),
                                    active=round(active_seconds(v['stamps'])), sub=int(bool(v.get('parent_id')))))
    src['events']['subagent_sessions'] = sum(1 for v in sess.values() if v.get('parent_id'))
    src['events']['lines_added'] = sum(int(v.get('summary_additions') or 0) for v in sess.values())
    src['events']['lines_removed'] = sum(int(v.get('summary_deletions') or 0) for v in sess.values())
    src['extra']['cost_usd'] = round(cost, 2)
    src['found'] = bool(sess)
    p = save(a.work, tool, src)
    log(f'{tool}: {len(src["prompts"])} prompts, {len(sess)} sessions, ${cost:.2f} -> {p}')


if __name__ == '__main__':
    main()
