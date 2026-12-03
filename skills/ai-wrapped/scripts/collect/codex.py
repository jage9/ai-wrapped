#!/usr/bin/env python3
"""OpenAI Codex (CLI + desktop app) -> rows/codex.json.

Sources ($CODEX_HOME, default ~/.codex):
- state_*.sqlite  threads (created_at, model, tokens_used, source, agent_role) + thread_spawn_edges. Read first:
  it works even when the rollouts are compressed and no zstd reader exists.
- sessions/YYYY/MM/DD/rollout-*.jsonl[.zst] and archived_sessions/: typed prompts, turn times, token usage, tool calls.
- generated_images/, dictation-history/*/metadata.json (durations only, never the text).
Never opened: auth.json, accounts/, private/, config.toml.
Typed prompt = UserMessage text in a top-level thread (source cli/vscode), injected IDE context removed.
"""
import glob
import json
import multiprocessing as mp
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import (HOME, active_seconds, add_usage, bump, can_read_zst, cli, columns, empty_source, features, log,  # noqa: E402
                 parse_ts, project_key, read_text, ro, save, window, zst_lines)

REQ = re.compile(r'## My request(?: for Codex)?:\s*\n', re.I)
DROP = ('The next image is untrusted', 'The next image shows the browser page', '# Files mentioned by the user', '# Browser comments',
        '# Diff comments', '# Chrome tabs', '# Selected text', '# Files pasted by the user', '# Review findings', '# Response annotations',
        '## Code review guidelines', '# In app browser', '# Applications mentioned', '# AGENTS.md instructions', '<environment_context>',
        '<user_instructions>', '<INSTRUCTIONS>')


def root():
    return Path(os.environ.get('CODEX_HOME') or HOME / '.codex')


def parse_user(els):
    texts = [e.get('text') or '' for e in els if isinstance(e, dict) and e.get('type') in ('text', 'input_text')]
    imgs = sum(1 for e in els if isinstance(e, dict) and e.get('type') in ('image', 'local_image', 'input_image'))
    full = '\n'.join(texts)
    if '<heartbeat>' in full or full.lstrip().startswith('PLEASE IMPLEMENT THIS PLAN') or '<realtime_delegation' in full \
            or '<send_user_message_question_' in full or full.lstrip().startswith(('<environment_context>', '<user_instructions>', '# AGENTS.md')):
        return None, imgs
    typed = []
    for t in texts:
        for cm in re.finditer(r'^Comment:\n(.*?)(?=\n\s*\n|\n#|\n<|\Z)', t, re.S | re.M):
            typed.append(cm.group(1))
        m = list(REQ.finditer(t))
        if m:
            req = t[m[-1].end():]
            cut = re.search(r'\n# (?:' + '|'.join(re.escape(x[2:]) for x in DROP if x.startswith('# ')) + r')|<in-app-browser-context', req)
            typed.append(req[:cut.start()] if cut else req)
            continue
        t = re.sub(r'<in-app-browser-context.*?</in-app-browser-context>', '', t, flags=re.S).strip()
        if not t or t.startswith(DROP):
            continue
        typed.append(t)
    txt = '\n'.join(typed)
    txt = re.sub(r'<in-app-browser-context.*?(?:</in-app-browser-context>|\Z)', ' ', txt, flags=re.S)
    txt = re.sub(r'\[[@$]([^\]]*)\]\([^)]*\)', r'\1', txt).strip()
    return txt, imgs


def kind_of(src):
    if isinstance(src, dict):
        return 'sub'
    return 'top' if src in ('vscode', 'cli', None, '') else str(src)


def diff_lines(d):
    a = r = 0
    for l in (d or '').splitlines():
        if l.startswith('+') and not l.startswith('+++'):
            a += 1
        elif l.startswith('-') and not l.startswith('---'):
            r += 1
    return a, r


def scan(args):
    path, start, end = args
    R = dict(meta=None, turns={}, prompts=[], tools=[], ev=[], records={}, deltas={}, stamps=[], err=None, rate=[])
    turn = ('file', path)  # rollouts without turn ids: one bucket per file, so tokens don't collapse across files
    last_total = None
    cur_model = None  # the last model this file named: usage whose turn has no turn_context of its own is priced as it
    try:
        for raw in zst_lines(path):
            if b'"reasoning"' in raw[:320] and b'"response_item"' in raw[:320]:
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            typ = d.get('type')
            p = d.get('payload') if isinstance(d.get('payload'), dict) else {}
            pt = p.get('type')
            ts = parse_ts(d.get('timestamp'))
            if typ == 'session_meta':
                if R['meta'] is None:
                    R['meta'] = dict(id=p.get('id'), kind=kind_of(p.get('source')), originator=p.get('originator') or '', cwd=p.get('cwd') or '')
                continue
            if ts is None or not (start <= ts < end):
                continue
            if typ == 'turn_context':
                turn = p.get('turn_id') or turn
                R['turns'].setdefault(turn, {}).update(model=p.get('model'), cwd=p.get('cwd'))
                cur_model = p.get('model') or cur_model
            elif typ == 'event_msg':
                if pt == 'task_started':
                    turn = p.get('turn_id') or turn
                    R['turns'].setdefault(turn, {})['start'] = ts
                elif pt == 'task_complete':
                    R['turns'].setdefault(p.get('turn_id') or turn, {})['dur'] = p.get('duration_ms')
                elif pt == 'turn_aborted':
                    R['ev'].append((p.get('turn_id') or turn, 'interrupts', 1))
                elif pt == 'token_count':
                    info = p.get('info') or {}
                    rl = p.get('rate_limits') or {}
                    if rl.get('rate_limit_reached_type'):
                        R['ev'].append(((rl.get('rate_limit_reached_type'), int(ts // 3600)), 'limit_hits', 1))
                    if rl.get('limit_id') in (None, 'codex'):  # other limit ids are separate products
                        for slot in ('primary', 'secondary'):
                            w = rl.get(slot) or {}
                            if w.get('used_percent') is not None and w.get('resets_at'):
                                mins = w.get('window_minutes') or (300 if slot == 'primary' else 10080)
                                R['rate'].append(('5h' if mins <= 360 else 'week', w['resets_at'], float(w['used_percent'])))
                    tot = (info.get('total_token_usage') or {}).get('total_tokens')
                    if tot is not None and tot != last_total and info.get('last_token_usage'):
                        R['deltas'].setdefault(turn, []).append((ts, info['last_token_usage'], cur_model))
                        last_total = tot
                elif pt == 'item_completed':
                    it = p.get('item') or {}
                    t = it.get('type')
                    tid = p.get('turn_id') or turn
                    R['stamps'].append(ts)
                    if t == 'UserMessage':
                        txt, imgs = parse_user(it.get('content') or [])
                        if txt is not None and (txt or imgs):
                            R['prompts'].append((tid, it.get('id'), ts, features(txt, imgs)))
                    elif t == 'CommandExecution':
                        cmd = it.get('command')
                        cmd = cmd[-1] if isinstance(cmd, list) and cmd else (cmd or '')
                        R['tools'].append(((tid, it.get('id')), 'shell', 1))
                        for k, rx in (('git_commit', r'\bgit\s+commit\b'), ('git_push', r'\bgit\s+push\b'), ('ssh', r'(^|[;&|]\s*)ssh\s')):
                            n = len(re.findall(rx, cmd if isinstance(cmd, str) else ''))
                            if n:
                                R['tools'].append(((tid, it.get('id'), k), 'cmd:' + k, n))
                    elif t == 'FileChange':
                        add = rem = 0
                        for f, v in (it.get('changes') or {}).items():
                            a, r = diff_lines((v or {}).get('unified_diff'))
                            add += a; rem += r
                        R['tools'].append(((tid, it.get('id')), 'edit', 1))
                        R['ev'].append(((tid, it.get('id')), 'lines_added', add))
                        R['ev'].append(((tid, it.get('id')), 'lines_removed', rem))
                    elif t == 'McpToolCall':
                        R['tools'].append(((tid, it.get('id')), 'mcp', 1))
                    elif t == 'WebSearch':
                        R['tools'].append(((tid, it.get('id')), 'web_search', 1))
            elif typ == 'response_item':
                if pt in ('function_call', 'custom_tool_call'):
                    name = p.get('name') or '?'
                    if name in ('request_user_input', 'request_user_input_async'):
                        R['ev'].append((p.get('call_id'), 'asked_you', 1))
                    R['tools'].append((p.get('call_id') or p.get('id'), 'call:' + name, 1))
                elif pt == 'image_generation_call':
                    R['ev'].append((p.get('id'), 'images_generated', 1))
            elif typ == 'token_usage_record':
                u = p.get('usage') or {}
                R['records'][p.get('response_id')] = (p.get('turn_id') or turn, ts, u, cur_model)
    except Exception as e:  # one odd file never sinks the whole source
        R['err'] = type(e).__name__
    return path, R


def main():
    a = cli()
    start, end = window(a.year)
    src = empty_source('codex', 'Codex')
    C = root()
    if not C.is_dir():
        save(a.work, 'codex', src)
        log('codex: not found')
        return
    # ---- state DB (threads)
    db_threads = {}
    def db_version(f):
        m = re.search(r'state_(\d+)\.sqlite$', f)
        return int(m.group(1)) if m else -1
    for db in sorted(glob.glob(str(C / 'state_*.sqlite')), key=db_version, reverse=True)[:1]:
        try:
            con = ro(db)
            cols = columns(con, 'threads')
            pick = [c for c in ('id', 'created_at', 'created_at_ms', 'updated_at', 'model', 'tokens_used', 'source', 'cwd', 'agent_role', 'archived') if c in cols]
            for row in con.execute(f'select {", ".join(pick)} from threads'):
                r = dict(zip(pick, row))
                ts = parse_ts(r.get('created_at_ms') or r.get('created_at'))
                if ts is None or not (start <= ts < end):
                    continue
                db_threads[r.get('id')] = dict(ts=ts, model=r.get('model'), tokens=r.get('tokens_used') or 0,
                                               sub=int(bool(r.get('agent_role')) or 'subagent' in str(r.get('source') or '')),
                                               proj=project_key(r.get('cwd')), end=parse_ts(r.get('updated_at')),
                                               exec='exec' in str(r.get('source') or ''))
            if 'child_thread_id' in columns(con, 'thread_spawn_edges'):  # only children created this year
                src['events']['subagent_threads'] = sum(1 for (c,) in con.execute('select child_thread_id from thread_spawn_edges') if c in db_threads)
        except Exception as e:  # schema drift: keep going with rollouts
            src['notes'].append(f'state db unreadable: {type(e).__name__}')
    # ---- rollouts
    files = []
    y0 = str(a.year)
    for f in glob.glob(str(C / 'sessions' / '*' / '*' / '*' / 'rollout-*.jsonl*')):
        parts = Path(f).parts
        if parts[-4] >= str(a.year - 1) and os.path.getmtime(f) >= start:
            files.append(f)
    for f in glob.glob(str(C / 'archived_sessions' / '**' / 'rollout-*.jsonl*'), recursive=True):
        if os.path.getmtime(f) >= start:
            files.append(f)
    zst = [f for f in files if f.endswith('.zst')]
    if zst and not can_read_zst():
        src['notes'].append(f'{len(zst)} compressed Codex logs skipped (needs zstd, Node 22.15+ or Python 3.14+); counts come from the state DB')
        files = [f for f in files if not f.endswith('.zst')]
    log(f'codex: {len(files)} rollouts ({len(zst)} compressed), {len(db_threads)} threads in DB')
    seen_turn, seen_p, seen_t, seen_e, seen_r = set(), set(), set(), set(), set()
    thread_stamps, thread_proj, turn_model = {}, {}, {}
    usage_turns = {}
    top_threads, seen_threads = set(), set()
    rates = {'5h': [], 'week': []}  # (resets_at, used_percent) snapshots
    with mp.Pool(max(1, min(8, os.cpu_count() or 2))) as pool:
        for path, R in pool.imap_unordered(scan, [(f, start, end) for f in files], chunksize=2):
            m = R['meta'] or dict(id=Path(path).stem, kind='top', originator='', cwd='')
            seen_threads.add(m['id'])
            top = m['kind'] == 'top' and m['originator'] != 'codex_exec'
            for tid, T in R['turns'].items():
                if tid and tid not in turn_model:
                    turn_model[tid] = T.get('model')
            if top:
                top_threads.add(m['id'])
                thread_stamps.setdefault(m['id'], []).extend(R['stamps'])
                thread_proj.setdefault(m['id'], project_key(m['cwd']))
                for tid, iid, ts, f in R['prompts']:
                    k = (tid, iid, f['h'])
                    if k in seen_p:
                        continue
                    seen_p.add(k)
                    cwd = (R['turns'].get(tid) or {}).get('cwd') or m['cwd']
                    src['prompts'].append(dict(t=round(ts, 1), s=m['id'], proj=project_key(cwd), **f))
            for key, name, n in R['tools']:
                if (key, name) in seen_t:
                    continue
                seen_t.add((key, name))
                bump(src['tools'], ('' if top else 'sub:') + name, n)
            for key, name, n in R['ev']:
                if (key, name) in seen_e:
                    continue
                seen_e.add((key, name))
                bump(src['events'], name, n)
            for rid, (tid, ts, u, fm) in R['records'].items():
                if rid in seen_r:
                    continue
                seen_r.add(rid)
                usage_turns.setdefault(tid, ('rec', []))
                if usage_turns[tid][0] == 'rec':
                    usage_turns[tid][1].append((ts, u, fm))
            for tid, L in R['deltas'].items():
                if tid not in usage_turns:
                    usage_turns[tid] = ('delta', L)
            for kind, reset, pct in R['rate']:
                rates[kind].append((int(reset), pct))
            if R['err']:
                src['notes'].append('some Codex logs could not be read')
    for tid, (_, L) in usage_turns.items():
        for ts, u, fm in L:
            inp = u.get('input_tokens') or 0
            cached = u.get('cached_input_tokens') or 0
            # input_tokens includes cached_input_tokens; output_tokens includes reasoning_output_tokens (billed as output)
            add_usage(src, ts, turn_model.get(tid) or fm, inp - cached, u.get('output_tokens') or 0, cached, u.get('cache_write_input_tokens') or 0,
                      prompt=inp)
    for kind, tol in (('5h', 3600), ('week', 86400)):
        # resets_at jitters by seconds to minutes between snapshots of one window: cluster, keep each window's peak
        ws, last = [], None
        for reset, pct in sorted(rates[kind]):
            if last is None or reset - last > tol:
                ws.append(pct)
            else:
                ws[-1] = max(ws[-1], pct)
            last = reset
        if ws:
            src['events'][f'limit_{kind}'] = sum(1 for v in ws if v >= 100)          # windows maxed out
            src['events'][f'limit_{kind}_near'] = sum(1 for v in ws if 90 <= v < 100)  # windows that got past 90%
            src['events'][f'limit_{kind}_windows'] = len(ws)
    prompted = {p['s'] for p in src['prompts']}
    for t in top_threads:
        st = thread_stamps.get(t) or []
        if t in prompted and st:
            src['sessions'].append(dict(s=t, proj=thread_proj.get(t), start=min(st), end=max(st), active=round(active_seconds(st)), sub=0))
    # history.jsonl: every prompt typed into Codex (session_id, ts, text), kept even when a rollout is gone or unreadable
    hist_n, hstamps = 0, {}
    try:
        fh = read_text(C / 'history.jsonl') if (C / 'history.jsonl').is_file() else []
        for line in fh:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            sid, ts, txt = d.get('session_id'), parse_ts(d.get('ts')), (d.get('text') or '').strip()
            if not sid or ts is None or not (start <= ts < end) or not txt or txt.startswith('/') or sid in prompted or sid in seen_threads:
                continue
            v = db_threads.get(sid) or {}
            if v.get('sub') or v.get('exec'):
                continue
            src['prompts'].append(dict(t=round(ts, 1), s=sid, proj=v.get('proj') or '(codex)', hist=1, **features(txt)))
            hstamps.setdefault(sid, []).append(ts); hist_n += 1
    except OSError:
        pass
    for sid, st in hstamps.items():
        src['sessions'].append(dict(s=sid, proj=(db_threads.get(sid) or {}).get('proj') or '(codex)', start=min(st),
                                    end=max(st), active=round(active_seconds(st)), sub=0))
    if hist_n:
        src['extra']['history_prompts'] = hist_n
        src['notes'].append(f'{hist_n} Codex prompts came from history.jsonl (their session logs were missing or unreadable)')
    # DB-only fallback: threads with no readable rollout. Tokens for every such thread (history may have their prompts,
    # never their tokens); a session only for those history didn't already add.
    covered = {x['s'] for x in src['sessions']} | seen_threads  # exec / sub-agent rollouts were read and left out on purpose
    unread = {k: v for k, v in db_threads.items() if k not in seen_threads and not v['sub'] and not v['exec']}
    missing = {k: v for k, v in unread.items() if k not in covered}
    if missing:
        src['extra']['db_only_threads'] = len(missing)
        for k, v in missing.items():
            src['sessions'].append(dict(s=k, proj=v['proj'], start=v['ts'], end=v['end'] or v['ts'], active=None, sub=0, backfill=1))
    if not usage_turns:
        for v in unread.values():
            add_usage(src, v['ts'], v['model'], v['tokens'], 0, 0, 0, unsplit=True)  # a thread total: no input/output split
    src['events'].setdefault('subagent_threads', sum(1 for v in db_threads.values() if v['sub']))
    # side stores (counts only)
    imgs = [f for f in glob.glob(str(C / 'generated_images' / '**' / '*.png'), recursive=True) if start <= os.path.getmtime(f) < end]
    src['extra']['generated_images'] = len(imgs)
    secs = n = 0
    for f in glob.glob(str(C / 'dictation-history' / '*' / 'metadata.json')):
        try:
            j = json.load(read_text(f))
        except (OSError, ValueError):
            continue
        if start <= (parse_ts(j.get('createdAt') or j.get('timestamp')) or os.path.getmtime(f)) < end:
            n += 1; secs += (j.get('durationMs') or 0) / 1000
    if n:
        src['extra']['dictation'] = dict(entries=n, seconds=round(secs))
    src['found'] = bool(src['prompts'] or src['sessions'])
    p = save(a.work, 'codex', src)
    log(f'codex: {len(src["prompts"])} prompts, {len(src["sessions"])} sessions -> {p}')


if __name__ == '__main__':
    main()
