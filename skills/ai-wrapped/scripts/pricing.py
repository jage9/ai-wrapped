#!/usr/bin/env python3
"""What the year's tokens would cost at official API list prices. Used by aggregate.py; also runs on its own:

    python3 pricing.py --work ~/.ai-wrapped/2026          # prints the bill by model from rows/*.json

Method (references/pricing.md explains each choice):
- Every request is priced from its own split: uncached input, output (reasoning included), cache reads, cache writes
  (5-minute and 1-hour), and server web searches. Collectors store that split per day and model in usage rows:
  [input, output, cache_read, cache_write_all, cache_write_1h, web_searches], keyed "model|>272k|fast".
- Long-context rates apply when the request's whole prompt passed the model's threshold (the |>NNNk suffix).
- Fast mode replaces input/output rates; cache prices scale with the input rate.
- "Without caching" prices every input-side token (input + cache reads + cache writes) at the plain input rate.
- Rates come from assets/prices.json (dated, with sources) plus WORK/prices.local.json for models the table lacks.
- Model ids resolve exactly first, then by family prefix (estimated); '?' takes the tool's most-used priced model
  (estimated); anything else is left unpriced and listed. Totals that lost their split (|unsplit) are never priced.
"""
import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRICES = HERE.parent / 'assets' / 'prices.json'
WEB_DEFAULT = 10.0  # $ per 1,000 server web searches (Anthropic)


def load_prices(work=None):
    doc = json.load(open(PRICES, encoding='utf-8'))
    doc['local'] = []
    lp = Path(work) / 'prices.local.json' if work else None
    if lp and lp.exists():
        try:
            loc = json.load(open(lp, encoding='utf-8'))
            for k, v in (loc.get('models') or {}).items():
                if not isinstance(v, dict):
                    continue
                if v.get('alias') and norm(v['alias']) in doc['models']:  # no official price: priced as a named sibling, estimated
                    doc['models'][norm(k)] = dict(doc['models'][norm(v['alias'])], local='alias', alias=norm(v['alias']))
                elif isinstance(v.get('input'), (int, float)) and isinstance(v.get('output'), (int, float)):
                    doc['models'][norm(k)] = dict(v, local=True)
                else:
                    continue
                doc['local'].append(norm(k))
        except (OSError, ValueError):
            pass
    return doc


def norm(model):
    """Provider ids -> table ids: drop provider/region prefixes, date or version suffixes, context tags."""
    m = (model or '').strip().lower()
    m = re.sub(r'\[[^\]]*\]$', '', m)                       # claude-opus-4-6[1m]
    m = m.split('/')[-1]                                     # anthropic/claude-..., models/gemini-...
    m = re.sub(r'^(?:[a-z]{2}\.)?anthropic\.', '', m)        # us.anthropic.claude-... (Bedrock)
    m = re.sub(r'-v\d+(?::\d+)?$', '', m)                    # ...-v1:0
    m = re.sub(r'[@-](?:20\d{6}|20\d\d-\d\d-\d\d|latest)$', '', m)  # -20250929, @20250929, -2025-08-07, -latest
    if m.startswith('claude-'):
        m = re.sub(r'(\d)\.(\d)', r'\1-\2', m)               # claude-opus-4.5 -> claude-opus-4-5
    return m


FREE = re.compile(r'^(?:lmstudio|ollama|llamacpp|llama\.cpp|mlx|local|jan)/|(?:^|[/:_-])free(?:$|[/:_-])', re.I)


def resolve(model, table):
    """-> (table key or None, how): exact | family (longest id prefix, estimated) | free (local or free tier: $0) | None."""
    if FREE.search(model or ''):
        return 'free', 'free'
    n = norm(model)
    if not n or n == '?':
        return None, None
    if n in table:
        return n, 'exact'
    # a variant suffix (-codex, -preview, -high) may fall back to its base model; a different version (-4-9, .6) never does
    # and a size word (mini, pro...) names another price tier, so it never falls back either
    best = max((k for k in table if n.startswith(k) and re.match(r'[-_:][a-z]', n[len(k):])
                and not re.search(r'(?:^|[-_:])(?:mini|nano|lite|flash|pro|spark|haiku|small|tiny)(?:$|[-_:])', n[len(k):])), key=len, default=None)
    return (best, 'family') if best else (None, None)


def rates(p, key):
    """Rates ($/MTok) for one usage bucket of one model: long-context and fast applied."""
    r = dict(input=p['input'], output=p['output'], cache_read=p.get('cache_read', p['input']),
             cache_write_5m=p.get('cache_write_5m', p['input']), cache_write_1h=p.get('cache_write_1h', p.get('cache_write_5m', p['input'])))
    m = re.search(r'\|>(\d+)k', key)
    lg = p.get('long')
    if m and lg and int(m.group(1)) * 1000 >= lg.get('over', 1e12):
        base_in = r['input']
        r['input'], r['output'] = lg.get('input', r['input']), lg.get('output', r['output'])
        f = r['input'] / base_in if base_in else 1
        for k in ('cache_read', 'cache_write_5m', 'cache_write_1h'):
            r[k] = lg.get(k, r[k] * f)
    if '|fast' in key and p.get('fast'):
        f = p['fast']['input'] / r['input'] if r['input'] else 1
        r['input'], r['output'] = p['fast']['input'], p['fast']['output']
        for k in ('cache_read', 'cache_write_5m', 'cache_write_1h'):
            r[k] *= f
    return r


def bucket_cost(v, r, web_per_1000):
    v = list(v) + [0] * (6 - len(v))
    i, o, cr, cw, cw1, web = (float(x or 0) for x in v[:6])
    cw1 = min(cw1, cw)
    usd = (i * r['input'] + (cw - cw1) * r['cache_write_5m'] + cw1 * r['cache_write_1h'] + cr * r['cache_read'] + o * r['output']) / 1e6
    no_cache = ((i + cw + cr) * r['input'] + o * r['output']) / 1e6
    w = web * web_per_1000 / 1000
    return usd + w, no_cache + w, w


def price_year(usage_by_tool, labels=None, prompts_by_tool=None, subscription=None, work=None):
    """usage_by_tool: {tool: {day: {key: [6 counts]}}} already cut to the year. -> the stats.json 'cost' block."""
    doc = load_prices(work)
    table = doc['models']
    web_rate = (doc.get('fees') or {}).get('web_search_per_1000', WEB_DEFAULT)
    labels = labels or {}
    rows = {}          # (tool, model) -> dict
    unsplit = 0
    for t, days in usage_by_tool.items():
        for mm in days.values():
            for key, v in mm.items():
                model = key.split('|')[0] or '?'
                n = sum(int(x or 0) for x in list(v)[:4])
                if '|unsplit' in key:
                    unsplit += n
                    continue
                r = rows.setdefault((t, model), dict(tool=t, model=model, tokens=0, buckets={}))
                r['tokens'] += n
                b = r['buckets'].setdefault(key[len(model):], [0] * 6)
                for j, x in enumerate(list(v)[:6]):
                    b[j] += int(x or 0)
    # resolve each model; '?' borrows the tool's most-used priced model
    for r in rows.values():
        r['priced_as'], r['how'] = resolve(r['model'], table)
        r['rates_of'] = r['priced_as']
        if r['priced_as'] and r['how'] != 'free' and table[r['priced_as']].get('local'):
            r['how'] = 'alias' if table[r['priced_as']]['local'] == 'alias' else 'local'
            r['priced_as'] = table[r['priced_as']].get('alias') or r['priced_as']
    for r in rows.values():
        if r['priced_as'] is None and r['model'] in ('?', ''):
            same = sorted((x for x in rows.values() if x['tool'] == r['tool'] and x['priced_as'] and x['model'] not in ('?', '')),
                          key=lambda x: -x['tokens'])
            if same:
                r['priced_as'], r['rates_of'], r['how'] = same[0]['priced_as'], same[0]['rates_of'], 'tool default'
    total = without = web_usd = 0.0
    all_tok = unsplit
    priced_tok = est_tok = 0
    by_tool, by_model, unpriced = {}, [], {}
    webs = 0
    for r in sorted(rows.values(), key=lambda x: -x['tokens']):
        all_tok += r['tokens']
        if not r['priced_as']:
            unpriced[r['model']] = unpriced.get(r['model'], 0) + r['tokens']
            continue
        p = table.get(r['rates_of'] or r['priced_as']) or dict(input=0, output=0, cache_read=0, cache_write_5m=0, cache_write_1h=0)  # free
        usd = nc = 0.0
        for suffix, v in r['buckets'].items():
            a, b, w = bucket_cost(v, rates(p, r['model'] + suffix), web_rate)
            usd, nc, web_usd = usd + a, nc + b, web_usd + w
            webs += v[5]
        total, without = total + usd, without + nc
        priced_tok += r['tokens']
        if r['how'] in ('family', 'tool default', 'alias'):
            est_tok += r['tokens']
        by_tool[r['tool']] = by_tool.get(r['tool'], 0) + usd
        by_model.append(dict(tool=r['tool'], label=labels.get(r['tool'], r['tool']), model=r['model'], priced_as=r['priced_as'], how=r['how'],
                             tokens=r['tokens'], usd=round(usd, 2), without_cache=round(nc, 2)))
    not_counted = sorted(labels.get(t, t) for t, n in (prompts_by_tool or {}).items() if n and t not in usage_by_tool)
    not_counted += sorted(labels.get(t, t) for t, d in usage_by_tool.items() if not any(d.values()) and (prompts_by_tool or {}).get(t))
    priced_share = round(priced_tok / all_tok, 3) if all_tok else 0
    partial = priced_share < 0.98 or bool(not_counted)
    return dict(
        total=round(total, 2), total_round=money_round(total), without_cache=round(without, 2), without_cache_round=money_round(without),
        cache_saved=round(without - total, 2), cache_saved_round=money_round(without - total),
        cache_saved_x=round(without / total, 1) if total else None,
        by_tool={k: round(v, 2) for k, v in sorted(by_tool.items(), key=lambda x: -x[1])},
        by_model=sorted(by_model, key=lambda x: -x['usd']),
        top_model=max(by_model, key=lambda x: x['usd'])['model'] if by_model else None,
        web_searches=webs, web_usd=round(web_usd, 2),
        priced_share=priced_share, estimated_share=round(est_tok / all_tok, 3) if all_tok else 0,
        unpriced_models=dict(sorted(unpriced.items(), key=lambda x: -x[1])), unsplit_tokens=unsplit,
        not_counted=sorted(set(not_counted)), at_least=partial,
        subscription=subscription, as_of=doc.get('as_of'), local_prices=doc['local'],
    )


def money_round(x):
    """$4,316.27 -> 4320; $412.6 -> 413; $88,240 -> 88240; $312,700 -> 313000 (what a card would print)."""
    x = float(x)
    if x < 1000:
        return round(x)
    if x < 100000:
        return int(round(x, -1))
    return int(round(x, -3))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', required=True)
    ap.add_argument('--year', type=int)
    a = ap.parse_args()
    usage = {}
    for f in sorted((Path(a.work).expanduser() / 'rows').glob('*.json')):
        d = json.load(open(f, encoding='utf-8'))
        for day, mm in (d.get('usage') or {}).items():
            if a.year and day[:4] != str(a.year):
                continue
            for k, v in mm.items():
                cur = usage.setdefault(d.get('tool'), {}).setdefault(day, {}).setdefault(k, [0] * 6)
                for j, x in enumerate(list(v)[:6]):
                    cur[j] += int(x or 0)
    c = price_year(usage, work=Path(a.work).expanduser())
    print(f"API list price: ${c['total']:,.2f} (without caching ${c['without_cache']:,.2f}, saved ${c['cache_saved']:,.2f}) · prices as of {c['as_of']}")
    for m in c['by_model']:
        print(f"  {m['tool']:<12} {m['model']:<34} as {m['priced_as']:<26} {m['how']:<12} {m['tokens'] / 1e6:>10,.1f}M  ${m['usd']:>12,.2f}")
    if c['unpriced_models']:
        print('  unpriced: ' + ', '.join(f'{k} ({v / 1e6:.1f}M)' for k, v in c['unpriced_models'].items()))
    print(f"  priced share {c['priced_share']:.1%}, estimated {c['estimated_share']:.1%}, unsplit {c['unsplit_tokens']:,}")


if __name__ == '__main__':
    sys.exit(main())
