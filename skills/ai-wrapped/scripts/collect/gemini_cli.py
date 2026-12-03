#!/usr/bin/env python3
"""Google Gemini CLI -> rows/gemini.json.

Source: ${GEMINI_CLI_HOME:-~/.gemini}/tmp/<project slug or hash>/chats/session-*.json (older) and *.jsonl (since ~v0.39:
line 1 = metadata, then message records; $set/$patch lines update earlier records, last write wins), plus logs.json.
Messages: type user|gemini, model, tokens{input,output,cached,thoughts,tool,total}. Default retention is 30 days.
"""
import glob
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import HOME, active_seconds, add_usage, cli, empty_source, features, log, parse_ts, read_text, save, window  # noqa: E402


def gem_root():
    return Path(os.environ.get('GEMINI_CLI_HOME') or HOME) / '.gemini'


def text_of(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return ' '.join(x.get('text', '') if isinstance(x, dict) else str(x) for x in c)
    if isinstance(c, dict):
        return c.get('text', '')
    return ''


def read_session(f):
    """-> (session_id, messages list)"""
    if f.endswith('.json'):
        try:
            j = json.load(read_text(f))
        except (OSError, ValueError):
            return None, []
        return (j.get('sessionId') if isinstance(j, dict) else None), (j.get('messages') or [] if isinstance(j, dict) else [])
    meta, msgs = {}, {}
    order = []
    try:
        fh = read_text(f)
    except OSError:
        return None, []
    for line in fh:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        if '$set' in d or '$patch' in d:
            upd = d.get('$set') or d.get('$patch') or {}
            tid = d.get('id') or upd.get('id')
            if tid in msgs:
                msgs[tid].update(upd)
            else:
                meta.update(upd)
            continue
        if '$rewindTo' in d:
            cut = d['$rewindTo']
            if cut in order:
                for k in order[order.index(cut) + 1:]:
                    msgs.pop(k, None)
                order = order[:order.index(cut) + 1]
            continue
        if d.get('type') in ('user', 'gemini', 'model', 'info', 'error') and d.get('id'):
            if d['id'] not in msgs:
                order.append(d['id'])
            msgs[d['id']] = d
        elif 'sessionId' in d:
            meta.update(d)
    return meta.get('sessionId'), [msgs[k] for k in order if k in msgs]


def main():
    a = cli()
    start, end = window(a.year)
    src = empty_source('gemini', 'Gemini CLI')
    root = gem_root() / 'tmp'
    names = {}
    try:
        pj = json.load(read_text(gem_root() / 'projects.json'))
        if isinstance(pj, dict):
            for k, v in (pj.get('projects') or pj).items():
                if isinstance(v, str):
                    names[v] = Path(k).name
    except (OSError, ValueError):
        pass
    files = [f for f in glob.glob(str(root / '*' / 'chats' / 'session-*.json*')) if os.path.getmtime(f) >= start]
    seen = set()
    for f in files:
        slug = Path(f).parts[-3]
        proj = names.get(slug, slug if len(slug) < 40 else '(gemini)')
        sid, msgs = read_session(f)
        sid = sid or Path(f).stem
        st = []
        for m in msgs:
            ts = parse_ts(m.get('timestamp'))
            if ts is None or not (start <= ts < end):
                continue
            st.append(ts)
            if m.get('type') == 'user':
                txt = text_of(m.get('content'))
                k = (sid, m.get('id'), ts)
                if k in seen or txt.strip().startswith('/'):
                    continue
                seen.add(k)
                src['prompts'].append(dict(t=round(ts, 1), s=sid, proj=proj, **features(txt)))
            elif m.get('type') in ('gemini', 'model'):
                t = m.get('tokens') or {}
                # Gemini bills thinking as output; 'input' includes the cached part
                add_usage(src, ts, m.get('model'), (t.get('input') or 0) - (t.get('cached') or 0), (t.get('output') or 0) + (t.get('thoughts') or 0),
                          t.get('cached') or 0, 0, prompt=t.get('input') or 0)
                for tc in m.get('toolCalls') or []:
                    n = (tc.get('name') or '?') if isinstance(tc, dict) else '?'
                    src['tools'][n] = src['tools'].get(n, 0) + 1
        if st and any(p['s'] == sid for p in src['prompts'][-50:]):
            src['sessions'].append(dict(s=sid, proj=proj, start=min(st), end=max(st), active=round(active_seconds(st)), sub=0))
    # logs.json (one per project folder): your messages, kept after chat files are cleaned up
    have = {p['s'] for p in src['prompts']}
    hist_n, hstamps, hproj = 0, {}, {}
    for f in glob.glob(str(root / '*' / 'logs.json')):
        if os.path.getmtime(f) < start:
            continue
        slug = Path(f).parts[-2]
        proj = names.get(slug, slug if len(slug) < 40 else '(gemini)')
        try:
            L = json.load(read_text(f))
        except (OSError, ValueError):
            continue
        for m in L if isinstance(L, list) else []:
            if not isinstance(m, dict) or m.get('type') != 'user':
                continue
            ts, sid, txt = parse_ts(m.get('timestamp')), m.get('sessionId'), text_of(m.get('message'))
            if ts is None or not (start <= ts < end) or not sid or sid in have or not txt.strip() or txt.strip().startswith('/'):
                continue
            k = (sid, m.get('messageId'), ts)
            if k in seen:
                continue
            seen.add(k)
            src['prompts'].append(dict(t=round(ts, 1), s=sid, proj=proj, hist=1, **features(txt)))
            hstamps.setdefault(sid, []).append(ts); hproj.setdefault(sid, proj); hist_n += 1
    for sid, st in hstamps.items():
        src['sessions'].append(dict(s=sid, proj=hproj[sid], start=min(st), end=max(st), active=round(active_seconds(st)), sub=0))
    if hist_n:
        src['notes'].append(f'{hist_n} Gemini CLI prompts came from logs.json (their chat files were cleaned up)')
    if files:
        src['notes'].append('Gemini CLI keeps sessions ~30 days by default (general.sessionRetention).')
    src['found'] = bool(src['prompts'])
    p = save(a.work, 'gemini', src)  # logs.json alone also counts as found
    log(f'gemini: {len(src["prompts"])} prompts from {len(files)} files -> {p}')


if __name__ == '__main__':
    main()
