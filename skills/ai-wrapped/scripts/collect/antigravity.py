#!/usr/bin/env python3
"""Google Antigravity (IDE + CLI) -> rows/antigravity.json.

Sources (each optional):
- ~/.gemini/antigravity{,-cli,-ide}/conversation_summaries.db: conversation_summaries (step counts, times, workspace)
  and the conversations_fts search table (your messages, split by step byte offsets).
- the IDE's state.vscdb (trajectorySummaries, nested base64 protobuf) for first-seen times.
- brain/<conversation>/.system_generated/steps/* folder times (approximate per-step times).
Encrypted .pb conversation files are never read. Conversations whose only workspace is a temp/scratch folder are
"orchestrated" (driven by another agent): counted as sessions, not as your typing.
"""
import base64
import glob
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import HOME, active_seconds, cli, columns, empty_source, features, log, parse_ts, project_key, ro, save, window  # noqa: E402


def vsdb():
    if sys.platform == 'darwin':
        return HOME / 'Library' / 'Application Support' / 'Antigravity' / 'User' / 'globalStorage' / 'state.vscdb'
    if sys.platform.startswith('win'):
        return Path(os.environ.get('APPDATA', '')) / 'Antigravity' / 'User' / 'globalStorage' / 'state.vscdb'
    return HOME / '.config' / 'Antigravity' / 'User' / 'globalStorage' / 'state.vscdb'


def varint(b, i):
    r = s = 0
    while True:
        c = b[i]; i += 1; r |= (c & 0x7f) << s; s += 7
        if not c & 0x80:
            return r, i


def walk(b, depth=0):
    out = []; i = 0
    try:
        while i < len(b):
            key, i = varint(b, i); f, w = key >> 3, key & 7
            if w == 0:
                v, i = varint(b, i); out.append((f, 'v', v))
            elif w == 2:
                n, i = varint(b, i); chunk = b[i:i + n]; i += n
                sub = walk(chunk, depth + 1) if depth < 6 and n > 1 else None
                try:
                    txt = chunk.decode('utf-8')
                except UnicodeDecodeError:
                    txt = None
                if sub and (txt is None or not txt.isprintable()):
                    out.append((f, 'm', sub))
                elif txt is not None:
                    out.append((f, 's', txt))
            elif w == 1:
                i += 8
            elif w == 5:
                i += 4
            else:
                return out
    except (IndexError, ValueError):
        return out if depth == 0 else None
    return out


def stamps_in(fields):
    ts = []
    for f, k, v in fields or []:
        if k == 'm':
            if v and v[0][0] == 1 and v[0][1] == 'v' and 1.2e9 < v[0][2] < 2.2e9:
                ts.append(v[0][2])
            ts += stamps_in(v)
    return ts


def trajectories():
    out = {}
    p = vsdb()
    if not p.exists():
        return out
    try:
        s = ro(p).execute("select value from ItemTable where key='antigravityUnifiedStateSync.trajectorySummaries'").fetchone()
        top = walk(base64.b64decode(s[0])) if s else []
    except Exception:
        return out
    for f, k, entry in top:
        if k != 'm':
            continue
        cid = next((v for ff, kk, v in entry if ff == 1 and kk == 's'), None)
        inner = next((v for ff, kk, v in entry if ff == 2 and kk == 'm'), None)
        if not cid or not inner:
            continue
        b64 = next((v for ff, kk, v in inner if ff == 1 and kk == 's'), None)
        try:
            msg = walk(base64.b64decode(b64))
        except Exception:
            continue
        ts = stamps_in(msg)
        steps = next((v for ff, kk, v in msg if ff == 2 and kk == 'v'), None)
        out[cid] = dict(first=min(ts) if ts else None, last=max(ts) if ts else None, steps=steps)
    return out


def main():
    a = cli()
    start, end = window(a.year)
    src = empty_source('antigravity', 'Antigravity')
    bases = [p for p in (HOME / '.gemini' / 'antigravity', HOME / '.gemini' / 'antigravity-cli', HOME / '.gemini' / 'antigravity-ide') if p.is_dir()]
    conv = {}
    traj = trajectories()
    steps_total = 0
    for base in bases:
        db = base / 'conversation_summaries.db'
        brain = {}
        for d in glob.glob(str(base / 'brain' / '*')):
            st = {}
            for sd in glob.glob(d + '/.system_generated/steps/*'):
                try:
                    s = os.stat(sd)
                    st[int(Path(sd).name)] = getattr(s, 'st_birthtime', s.st_mtime)
                except (OSError, ValueError):
                    pass
            brain[Path(d).name] = st
        if not db.exists():
            continue
        try:
            con = ro(db)
            cols = columns(con, 'conversation_summaries')
            pick = [c for c in ('conversation_id', 'step_count', 'last_modified_time', 'last_user_input_time', 'workspace_uris', 'source', 'parent_conversation_id') if c in cols]
            for row in con.execute(f'select {", ".join(pick)} from conversation_summaries'):
                r = dict(zip(pick, row))
                uris = re.findall(r'file://[^"\],\s]+', r.get('workspace_uris') or '')
                projs = [project_key(u) for u in uris]
                cid = r['conversation_id']
                t = traj.get(cid) or {}
                st = brain.get(cid) or {}
                first = t.get('first') or (min(st.values()) if st else None) or parse_ts(r.get('last_user_input_time')) or parse_ts(r.get('last_modified_time'))
                conv[cid] = dict(first=first, last=parse_ts(r.get('last_modified_time')) or first, steps=r.get('step_count') or 0,
                                 orch=bool(projs) and all(p == '(scratch)' for p in projs),
                                 proj=next((p for p in projs if p != '(scratch)'), projs[0] if projs else '(none)'),
                                 sub=int(bool(r.get('parent_conversation_id'))), brain=st, base=base.name)
            # your messages from the search table
            fts = [t for (t,) in con.execute("select name from sqlite_master where name='conversations_fts'")]
            if fts:
                for cid, offs, ub in con.execute('select conversation_id, user_step_byte_offsets, user_body from conversations_fts'):
                    v = conv.get(cid)
                    if not v or v['orch'] or v['sub']:  # a child conversation's "user" text was written by the parent agent
                        continue
                    try:
                        o = json.loads(offs if isinstance(offs, str) else (offs or b'[]').decode())
                    except ValueError:
                        o = []
                    bb = (ub or '').encode('utf-8')
                    for k, pair in enumerate(o):
                        step, s0 = pair[0], pair[1]
                        e0 = o[k + 1][1] if k + 1 < len(o) else len(bb)
                        txt = bb[s0:e0].decode('utf-8', 'ignore')
                        txt = re.sub(r'</?USER_REQUEST>|<ADDITIONAL_METADATA>.*?(</ADDITIONAL_METADATA>|\Z)', ' ', txt, flags=re.S).strip()
                        later = [x for i, x in v['brain'].items() if i >= step]
                        when = min(later) if later else v['first']
                        if not txt or when is None or not (start <= when < end):
                            continue
                        src['prompts'].append(dict(t=round(when, 1), s=cid, proj=v['proj'], approx=1, **features(txt)))
        except Exception as e:
            src['notes'].append(f'{base.name}: summaries unreadable ({type(e).__name__})')
    for cid, v in conv.items():
        if v['first'] is None or not (start <= v['first'] < end):
            continue
        steps_total += v['steps']
        src['sessions'].append(dict(s=cid, proj=v['proj'], start=v['first'], end=v['last'] or v['first'],
                                    active=round(active_seconds(list(v['brain'].values()))) if v['brain'] else None, sub=v['sub'], orch=int(v['orch'])))
    src['events']['agent_steps'] = steps_total
    src['events']['subagent_sessions'] = sum(1 for s in src['sessions'] if s['sub'])
    rec = [f for b in bases for f in glob.glob(str(b / 'browser_recordings' / '**' / '*.jpg'), recursive=True)]
    src['extra']['browser_screenshots'] = sum(1 for f in rec if start <= os.path.getmtime(f) < end)
    if any(p['approx'] for p in src['prompts'][:1]):
        src['notes'].append('Antigravity message times are approximate (from agent step folders).')
    src['found'] = bool(src['sessions'])
    p = save(a.work, 'antigravity', src)
    log(f'antigravity: {len(src["prompts"])} prompts, {len(src["sessions"])} conversations -> {p}')


if __name__ == '__main__':
    main()
