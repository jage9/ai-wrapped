#!/usr/bin/env python3
"""Show the SHAPE of an unknown data file so a collector can be adapted: key names, column names, value types,
row counts. Never prints values.

    python3 probe.py <file.jsonl|file.json|file.sqlite|file.db|file.vscdb> [--lines 50]
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import denied, ro, zst_lines  # noqa: E402


def data_key(k):
    """A dict key that is really a value (a path, email, URL, id, date, or free text) is never printed."""
    k = str(k)
    return bool(re.search(r'[/\\@:\s]', k) or len(k) > 40 or re.fullmatch(r'[0-9a-f-]{8,}|\d[\d-]*', k, re.I))


def shape(v, depth=0):
    if isinstance(v, dict):
        if depth > 2:
            return 'dict'
        items = list(v.items())
        named = [(k, x) for k, x in items if not data_key(k)]
        out = {k: shape(x, depth + 1) for k, x in named[:40]}
        if len(named) < len(items):  # a map keyed by paths/ids: show one value's shape, not the keys
            out['<%d keys like a path or id>' % (len(items) - len(named))] = shape(next(x for k, x in items if data_key(k)), depth + 1)
        return out
    if isinstance(v, list):
        return [shape(v[0], depth + 1)] if v else []
    return type(v).__name__


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    p = Path(sys.argv[1]).expanduser()
    if denied(p):
        print('refused: looks like a credential file')
        return
    n = int(sys.argv[sys.argv.index('--lines') + 1]) if '--lines' in sys.argv else 50
    head = open(p, 'rb').read(16)
    if head.startswith(b'SQLite format 3'):
        con = ro(p)
        for (t,) in con.execute("select name from sqlite_master where type in ('table','view') order by name"):
            cols = [(r[1], r[2]) for r in con.execute(f'pragma table_info("{t}")')]
            try:
                cnt = con.execute(f'select count(*) from "{t}"').fetchone()[0]
            except Exception:
                cnt = '?'
            print(f'{t} ({cnt} rows): ' + ', '.join(f'{c}:{ty or "?"}' for c, ty in cols))
        return
    if p.suffix == '.json':
        print(json.dumps(shape(json.load(open(p, encoding='utf-8'))), indent=1))
        return
    seen = {}
    for i, raw in enumerate(zst_lines(p)):
        if i >= n:
            break
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        key = (d.get('type'), (d.get('payload') or {}).get('type') if isinstance(d.get('payload'), dict) else None) if isinstance(d, dict) else type(d).__name__
        seen.setdefault(str(key), shape(d))
    for k, v in seen.items():
        print(k, json.dumps(v))


if __name__ == '__main__':
    main()
