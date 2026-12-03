#!/usr/bin/env python3
"""Read any AI tool from a short spec the agent writes, with the same privacy rules as the bundled collectors.

    python3 generic.py --work WORK --year 2026 --spec WORK/specs/<tool>.json [--spec ...]

collect_all.py runs this for every WORK/specs/*.json, so a spec is all it takes to add a tool. The agent writes a
spec only after the user said yes to including that tool, and only from probe.py output (key and column NAMES).

Spec (JSON):
{
  "tool": "kimi",                    # key: a-z, 0-9, _ (2-24 chars)
  "label": "Kimi CLI",               # shown on cards
  "kind": "agent",                   # agent (a coding/chat agent) | voice (dictation) | chat (a chat app)
  "format": "jsonl",                 # jsonl | json | sqlite
  "files": "~/.kimi/sessions/*/*/context.jsonl",   # a path or glob (** allowed); several: a list
  "records": "messages",             # json only: dot path to the list of records ("" = the file is the list)
  "table": "message",                # sqlite only: one table or view
  "match": {"type": "message"},      # optional: keep records whose fields equal these values
  "fields": {                        # dot paths into a record (sqlite: column, then a path into a JSON column)
    "time": "timestamp",             # required
    "role": "role", "user_role": "user",   # agent/chat: which records the user typed (omit = every record)
    "text": "content.*.text",        # agent/chat: prompt text ("*" walks a list and joins its strings)
    "session": "session_id",         # omit = one session per file
    "cwd": "cwd",                    # agent: working directory -> project
    "model": "model", "tokens_in": "usage.input_tokens", "tokens_out": "usage.output_tokens",
    "words": "word_count", "seconds": "duration", "app": "app_name"   # voice
  }
}
Rules: never select columns the spec doesn't name (no SELECT *); refuse credential files and messaging/mail/browser
stores; text is turned into counts inside this process (lib.features) and never written out.
"""
import argparse
import datetime
import glob
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import (APP_DENY, HOME, active_seconds, add_usage, bump, denied, empty_source, features, log, parse_ts,  # noqa: E402
                 project_key, read_text, ro, save, window, zst_lines)

RESERVED = {'voice', 'chat', 'git', 'github', 'apps', 'local_models', 'chat_export'}
KINDS = {'agent', 'voice', 'chat'}
MAX_FILES = 20000


def fail(msg):
    raise ValueError(msg)


def check_spec(sp):
    t = sp.get('tool') or ''
    if not re.fullmatch(r'[a-z][a-z0-9_]{1,23}', t) or t in RESERVED:
        fail(f"tool key '{t}' must be 2-24 chars of a-z, 0-9, _ and not one of {sorted(RESERVED)}")
    if sp.get('kind') not in KINDS:
        fail(f"kind must be one of {sorted(KINDS)}")
    if sp.get('format') not in ('jsonl', 'json', 'sqlite'):
        fail('format must be jsonl, json or sqlite')
    if not sp.get('files'):
        fail('files is required')
    f = sp.get('fields') or {}
    if not f.get('time'):
        fail('fields.time is required')
    if sp['kind'] in ('agent', 'chat') and not f.get('text'):
        fail(f"kind {sp['kind']} needs fields.text")
    if sp['format'] == 'sqlite' and not re.fullmatch(r'[A-Za-z_][\w]*', sp.get('table') or ''):
        fail('sqlite needs a plain table name')


def files_of(sp):
    pats = sp['files'] if isinstance(sp['files'], list) else [sp['files']]
    out = []
    for pat in pats:
        pat = os.path.expanduser(os.path.expandvars(pat))
        for f in sorted(glob.glob(pat, recursive=True)):
            real = os.path.realpath(f)
            if os.path.isfile(f) and not denied(f) and not any(APP_DENY.search(x.replace(str(HOME), '')) for x in (f, real)):
                out.append(f)
            if len(out) >= MAX_FILES:
                return out
    return out


def get(rec, path):
    """Dot path into dicts/lists. '*' maps over a list; a JSON string met on the way is parsed."""
    cur = rec
    parts = path.split('.') if path else []
    for i, part in enumerate(parts):
        if isinstance(cur, str) and cur[:1] in '{[':
            try:
                cur = json.loads(cur)
            except ValueError:
                return None
        if part == '*':
            if not isinstance(cur, list):
                return None
            rest = '.'.join(parts[i + 1:])
            vals = [get(x, rest) for x in cur]
            vals = [v for v in vals if v not in (None, '')]
            return ' '.join(v for v in vals if isinstance(v, str)) or (vals[0] if vals else None)
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def records(sp, f):
    """Yield (record, default_session) for one file."""
    stem = Path(f).parent.name + '/' + Path(f).stem
    if sp['format'] == 'jsonl':
        for line in zst_lines(f):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                yield r, stem
    elif sp['format'] == 'json':
        try:
            with read_text(f) as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            return
        lst = get(d, sp.get('records') or '')
        if isinstance(lst, dict):
            lst = [lst]
        for r in lst or []:
            if isinstance(r, dict):
                yield r, stem
    else:
        con = ro(f)
        table = sp['table']
        have = {r[1] for r in con.execute(f'pragma table_info("{table}")')}
        if not have:
            fail(f'table {table} not found')
        paths = [p for k, p in sp['fields'].items() if k != 'user_role' and isinstance(p, str)] + list((sp.get('match') or {}).keys())
        cols = sorted({p.split('.')[0] for p in paths})
        missing = [c for c in cols if c not in have]
        if missing:
            fail(f'columns not in {table}: {missing}')
        for row in con.execute(f'select {", ".join(chr(34) + c + chr(34) for c in cols)} from "{table}"'):
            yield dict(zip(cols, row)), stem


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def collect(sp, start, end):
    check_spec(sp)
    F, kind = sp['fields'], sp['kind']
    match = sp.get('match') or {}
    fs = files_of(sp)
    src = empty_source(sp['tool'] if kind == 'agent' else kind, sp.get('label') or sp['tool'])
    src['extra']['kind'] = kind
    sess, voice, n_rec = {}, [], 0
    for f in fs:
        for r, stem in records(sp, f):
            if any(str(get(r, k)) != str(v) for k, v in match.items()):
                continue
            ts = parse_ts(get(r, F['time']))
            if ts is None or not (start <= ts < end):
                continue
            n_rec += 1
            sid = str(get(r, F['session']) if F.get('session') else stem)
            s = sess.setdefault(sid, dict(stamps=[], proj=None))
            s['stamps'].append(ts)
            if F.get('cwd') and not s['proj']:
                cwd = get(r, F['cwd'])
                s['proj'] = project_key(cwd) if isinstance(cwd, str) else None
            if F.get('tokens_in') or F.get('tokens_out'):
                add_usage(src, ts, get(r, F['model']) if F.get('model') else sp['tool'],
                          num(get(r, F.get('tokens_in', ''))), num(get(r, F.get('tokens_out', ''))))
            elif F.get('model') and get(r, F['model']):
                bump(src['extra'].setdefault('models', {}), str(get(r, F['model'])))
            is_user = not F.get('role') or str(get(r, F['role'])) == str(F.get('user_role', 'user'))
            if kind == 'voice':
                text = get(r, F['text']) if F.get('text') else None
                w = int(num(get(r, F['words']))) if F.get('words') else len(text.split()) if isinstance(text, str) else 0
                app = get(r, F['app']) if F.get('app') else None
                voice.append((ts, w, num(get(r, F['seconds'])) if F.get('seconds') else 0.0, app if isinstance(app, str) else None))
            elif is_user:
                text = get(r, F['text'])
                if isinstance(text, str) and text.strip():
                    src['prompts'].append(dict(t=round(ts, 1), s=sid, proj=s['proj'] or f"({sp['tool']})", **features(text)))
    if kind == 'agent':
        for sid, s in sess.items():
            src['sessions'].append(dict(s=sid, proj=s['proj'] or f"({sp['tool']})", start=min(s['stamps']), end=max(s['stamps']),
                                        active=round(active_seconds(s['stamps'])), sub=0))
        src['found'] = bool(src['prompts'] or src['sessions'])
    elif kind == 'chat':
        P = src['prompts']
        months, hours, days = {}, [0] * 24, set()
        for p in P:
            d = datetime.datetime.fromtimestamp(p['t'])
            months[d.strftime('%Y-%m')] = months.get(d.strftime('%Y-%m'), 0) + 1
            hours[d.hour] += 1
            days.add(d.date().isoformat())
        if P:
            src['extra']['chat'] = {sp['tool']: dict(label=src['label'], prompts=len(P), words=sum(p['w'] for p in P),
                                                     conversations=len(sess), days=len(days), by_month=dict(sorted(months.items())),
                                                     peak_hour=hours.index(max(hours)), swears=sum(len(p['sw']) for p in P),
                                                     polite=sum(p['pol'] for p in P), questions=sum(p['q'] for p in P))}
        src['prompts'] = []  # chat apps feed the chat_year card, not the coding-agent cards
        src['found'] = bool(P)
    else:
        src['extra']['voice'] = voice_summary(voice, src['label']) if voice else None
        src['found'] = bool(voice)
    src['notes'].append(f"{src['label']}: read from a spec ({n_rec} records in {len(fs)} files)")
    return src


def voice_summary(rows, label):
    """Same shape as voice.py's extra.voice, so aggregate.py can merge several voice apps."""
    days, months, hours, apps = {}, {}, [0] * 24, {}
    for ts, w, sec, app in rows:
        d = datetime.datetime.fromtimestamp(ts)
        days[d.date().isoformat()] = days.get(d.date().isoformat(), 0) + w
        months[d.strftime('%Y-%m')] = months.get(d.strftime('%Y-%m'), 0) + w
        hours[d.hour] += w
        if app:
            apps[app] = apps.get(app, 0) + w
    timed = [r for r in rows if r[2] > 2]
    ds = sorted(days)
    best = cur = 0
    prev = None
    for x in ds:
        dd = datetime.date.fromisoformat(x)
        cur = cur + 1 if prev and (dd - prev).days == 1 else 1
        best, prev = max(best, cur), dd
    words = sum(r[1] for r in rows)
    return dict(apps=[label], dictations=len(rows), words=words, hours=round(sum(r[2] for r in rows) / 3600, 1),
                wpm=round(sum(r[1] for r in timed) / (sum(r[2] for r in timed) / 60)) if timed else None,
                first=ds[0], last=ds[-1], days=len(ds), streak=best, by_month=dict(sorted(months.items())), by_hour=hours,
                daily=[days[x] for x in ds], daily_from=ds[0],
                top_apps=sorted(apps.items(), key=lambda x: -x[1])[:8], by_source={label: words})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', required=True)
    ap.add_argument('--year', type=int, required=True)
    ap.add_argument('--spec', nargs='+', required=True)
    a = ap.parse_args()
    start, end = window(a.year)
    bad = 0
    for path in a.spec:
        try:
            sp = json.load(open(Path(path).expanduser(), encoding='utf-8'))
            src = collect(sp, start, end)
        except Exception as e:  # one bad spec (bad JSON, missing key, broken sqlite) never stops the others
            log(f'spec {Path(path).name}: {e}')
            bad += 1
            continue
        p = save(a.work, f"spec_{sp['tool']}", src)
        log(f"{sp['tool']} ({sp['kind']}): {len(src['prompts'])} prompts, {len(src['sessions'])} sessions, found={src['found']} -> {p.name}")
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
