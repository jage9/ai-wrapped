#!/usr/bin/env python3
"""Official chat exports the user hands over -> rows/chat.json. Counts only; message text never leaves this script.

    python3 chat_export.py --work WORK --year 2026 FILE [FILE ...]

Accepts (zip or the extracted file):
- ChatGPT export: conversations.json  (list of {create_time, mapping: {id: {message: {author.role, create_time, content.parts}}}})
- Claude.ai export: conversations.json (list of {created_at, chat_messages: [{sender, created_at, text}]})
- Gemini (Google Takeout, "Gemini Apps"): MyActivity.json (list of {time, title: "Prompted ..."}); "Prompted" is the
  only text read, to tell prompts from other activity.
"""
import argparse
import collections
import datetime
import io
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import denied, empty_source, features, log, parse_ts, read_text, save, swear_root, window  # noqa: E402


def load_json(path):
    p = Path(path).expanduser()
    if denied(p):
        raise PermissionError(p.name)
    if zipfile.is_zipfile(p):
        with zipfile.ZipFile(p) as z:
            for name in z.namelist():
                if name.endswith(('conversations.json', 'MyActivity.json')):
                    yield name, json.load(io.TextIOWrapper(z.open(name), encoding='utf-8'))
        return
    yield p.name, json.load(read_text(p))


def detect(data):
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return None
    d = data[0]
    if 'mapping' in d:
        return 'chatgpt'
    if 'chat_messages' in d:
        return 'claude_ai'
    if 'time' in d and 'title' in d:
        return 'gemini_app'
    return None


def prompts_of(kind, data):
    """yield (epoch, text, conversation_id) for each message the user sent."""
    if kind == 'chatgpt':
        for c in data:
            for node in (c.get('mapping') or {}).values():
                m = (node or {}).get('message') or {}
                if (m.get('author') or {}).get('role') != 'user':
                    continue
                parts = (m.get('content') or {}).get('parts') or []
                txt = ' '.join(x for x in parts if isinstance(x, str))
                yield parse_ts(m.get('create_time') or c.get('create_time')), txt, c.get('id') or c.get('conversation_id')
    elif kind == 'claude_ai':
        for c in data:
            for m in c.get('chat_messages') or []:
                if m.get('sender') == 'human':
                    yield parse_ts(m.get('created_at')), m.get('text') or '', c.get('uuid')
    elif kind == 'gemini_app':
        for a in data:
            t = a.get('title') or ''
            if t.startswith('Prompted '):
                yield parse_ts(a.get('time')), t[len('Prompted '):], None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', required=True)
    ap.add_argument('--year', type=int, default=datetime.date.today().year)
    ap.add_argument('files', nargs='+')
    a = ap.parse_args()
    start, end = window(a.year)
    src = empty_source('chat', 'Chat apps')
    out = {}
    for f in a.files:
        try:
            for name, data in load_json(f):
                kind = detect(data)
                if not kind:
                    src['notes'].append(f'{Path(name).name}: not a recognised export')
                    continue
                o = out.setdefault(kind, dict(prompts=0, words=0, conversations=set(), months=collections.Counter(), hours=[0] * 24,
                                              days=set(), swears=0, polite=0, questions=0,
                                              swear_words=collections.Counter(), swear_months=collections.Counter()))
                for ts, txt, cid in prompts_of(kind, data):
                    if not ts or not (start <= ts < end) or not txt.strip():
                        continue
                    ft = features(txt)
                    d = datetime.datetime.fromtimestamp(ts)
                    o['prompts'] += 1; o['words'] += ft['w']; o['months'][d.strftime('%Y-%m')] += 1; o['hours'][d.hour] += 1
                    o['days'].add(d.date()); o['swears'] += len(ft['sw']); o['polite'] += ft['pol']; o['questions'] += ft['q']
                    for w in ft['sw']:   # roots and months only, so the swear card covers chats too
                        o['swear_words'][swear_root(w)] += 1; o['swear_months'][d.strftime('%Y-%m')] += 1
                    if cid:
                        o['conversations'].add(cid)
        except (OSError, ValueError, PermissionError, zipfile.BadZipFile) as e:
            src['notes'].append(f'{Path(f).name}: unreadable ({type(e).__name__})')
    res = {}
    for kind, o in out.items():
        if o['prompts']:
            res[kind] = dict(prompts=o['prompts'], words=o['words'], conversations=len(o['conversations']) or None, days=len(o['days']),
                             by_month=dict(sorted(o['months'].items())), peak_hour=max(range(24), key=lambda h: o['hours'][h]),
                             swears=o['swears'], polite=o['polite'], questions=o['questions'],
                             swear_words=dict(o['swear_words']), swear_months=dict(o['swear_months']))
    src['extra']['chat'] = res
    src['found'] = bool(res)
    p = save(a.work, 'chat', src)
    found = ', '.join('%s %d prompts' % (k, v['prompts']) for k, v in res.items()) or 'nothing usable'
    log(f'chat exports: {found} -> {p}')


if __name__ == '__main__':
    main()
