#!/usr/bin/env python3
"""Claude Code -> rows/claude.json.

Sources: $CLAUDE_CONFIG_DIR/projects, ~/.claude/projects, ~/.config/claude/projects (*.jsonl, */subagents/*.jsonl).
Backfill: Claude Desktop's claude-code-sessions/**/*.json (session metadata only; kept even when the CLI
transcripts were cleaned up after 30 days).

Typed prompt = type=user on the main thread, not meta / compact summary / tool_result / injected text,
origin (when present) is human. Entries are de-duplicated by uuid, usage by message id, tool calls by id.
"""
import glob
import json
import multiprocessing as mp
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import (HOME, active_seconds, add_usage, bump, claude_dir_project, cli, empty_source, features, log,  # noqa: E402
                 parse_ts, project_key, read_text, save, window)

INJECTED = ('<command-name>', '<command-message>', '<command-args>', '<local-command-', '<task-notification>',
            '<system-reminder>', 'Caveat:', '<side-sessions-event>', '<ci-monitor-event>', 'This session is being continued',
            'Another Claude session sent', '<bash-input>', '<bash-stdout>', '<bash-stderr>', '<user-memory-input>',
            '<scheduled-task', '<cross-session-message', '<user-prompt-submit-hook>')
STRIP = [r'<pasted_content[^>]*>.*?</pasted_content[^>]*>', r'<[a-z-]+-annotation[^>]*>.*?</[a-z-]+-annotation>',
         r'<preview-annotation-context>.*?</preview-annotation-context>', r'<system-reminder>.*?</system-reminder>',
         r'<launch-selected-element>.*?</launch-selected-element>', r'<[a-z_-]+-context>.*?</[a-z_-]+-context>']
HIST_PH = re.compile(r'\[(?:Pasted text|Image) #\d+[^\]]*\]')   # history.jsonl placeholders for pastes and images
HIST_IMG = re.compile(r'\[Image #\d+')
IMG_TXT = re.compile(r'^\[Image[: #].*?\]\s*$', re.S)
LIMIT = re.compile(r"(hit your [\w\- ]+? limit|limit reached|usage limit)", re.I)
LIMIT_KIND = (('spend', re.compile(r'spend', re.I)), ('week', re.compile(r'weekly', re.I)), ('5h', re.compile(r'session|\d+-hour|usage limit|limit reached', re.I)))
RESETS = re.compile(r'resets\s+(.*?)\s*(?:\(|$)', re.I)


def limit_key(ts, txt):
    """One key per limit window: the same window repeats its message in every session until it resets."""
    kind = next((k for k, rx in LIMIT_KIND if rx.search(txt)), 'other')
    m = RESETS.search(txt)
    if kind == 'spend':
        return kind, time.strftime('%Y-%m', time.localtime(ts))
    if m:  # 'resets 3:20pm' / 'resets Oct 4 at 9am': same reset text within a day (5h) or a week = same window
        span = 7 * 86400 if kind == 'week' else 86400
        return kind, m.group(1).lower(), int(ts // span)
    return kind, int(ts // (5 * 3600))
REJECT = ("The user doesn't want to proceed with this tool use", "The user doesn't want to take this action")


def roots():
    out = []
    env = os.environ.get('CLAUDE_CONFIG_DIR')
    for r in ([Path(env) / 'projects'] if env else []) + [HOME / '.claude' / 'projects', HOME / '.config' / 'claude' / 'projects']:
        if r.is_dir() and r.resolve() not in [x.resolve() for x in out]:
            out.append(r)
    return out


def scan(args):
    """One file -> partial results. A file that breaks the parser is dropped alone, never the whole source."""
    try:
        return _scan(args)
    except Exception as e:
        return dict(entries=[], usage=[], tools=[], prompts=[], ev=[], limits=[], sub_file=None, err=type(e).__name__)


def _scan(args):
    path, start, end, sub = args
    proj = claude_dir_project(path.split(os.sep)[-4 if sub else -2])
    R = dict(entries=[], usage=[], tools=[], prompts=[], ev=[], limits=[], sub_file=None)
    try:
        fh = read_text(path)
    except OSError:
        return R
    for line in fh:
        if sub and '"usage"' not in line and '"tool_use"' not in line:
            continue
        if '"user"' not in line and '"assistant"' not in line:  # summaries, snapshots, progress...: no need to parse
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        t = d.get('type')
        if t not in ('user', 'assistant'):
            continue
        ts = parse_ts(d.get('timestamp'))
        if ts is None or not (start <= ts < end):
            continue
        sid = d.get('sessionId') or Path(path).stem
        msg = d.get('message') or {}
        content = msg.get('content')
        side = bool(d.get('isSidechain')) or sub
        cwd = d.get('cwd')
        uid = d.get('uuid') or f'{path}:{ts}'
        R['entries'].append((uid, sid, ts, side, project_key(cwd) if cwd else proj))
        if sub:
            R['sub_file'] = path
        if t == 'assistant':
            mid = (msg.get('id') or '') + ':' + (d.get('requestId') or '')
            u = msg.get('usage')
            model = msg.get('model')
            if model == '<synthetic>':
                txt = ' '.join(c.get('text', '') for c in content or [] if isinstance(c, dict))
                if LIMIT.search(txt):
                    R['limits'].append((ts, txt[:160]))
                continue
            if u and mid != ':':
                cc = u.get('cache_creation') if isinstance(u.get('cache_creation'), dict) else {}
                R['usage'].append((mid, ts, model, u.get('input_tokens') or 0, u.get('output_tokens') or 0,
                                   u.get('cache_read_input_tokens') or 0, u.get('cache_creation_input_tokens') or 0, side,
                                   cc.get('ephemeral_1h_input_tokens') or 0, u.get('speed') == 'fast',
                                   ((u.get('server_tool_use') or {}).get('web_search_requests') or 0)))
            for b in content if isinstance(content, list) else []:
                if isinstance(b, dict) and b.get('type') == 'tool_use':
                    name = b.get('name') or '?'
                    inp = b.get('input') or {}
                    if name.startswith('mcp__'):
                        name = 'mcp'
                    elif name == 'Bash' and isinstance(inp.get('command'), str):
                        cmd = inp['command']
                        for k, rx in (('git_commit', r'\bgit\s+(?:-C\s+\S+\s+)?commit\b'), ('git_push', r'\bgit\s+(?:-C\s+\S+\s+)?push\b'), ('ssh', r'(^|[;&|]\s*)ssh\s')):
                            n = len(re.findall(rx, cmd))
                            if n:
                                R['tools'].append((b.get('id'), 'cmd:' + k, n))
                    nl = lambda x: (x.count('\n') + 1) if isinstance(x, str) and x else 0
                    add = rem = 0
                    if name == 'Edit':
                        add, rem = nl(inp.get('new_string')), nl(inp.get('old_string'))
                    elif name == 'Write':
                        add = nl(inp.get('content'))
                    elif name == 'MultiEdit':
                        for e in inp.get('edits') or []:
                            add += nl(e.get('new_string')); rem += nl(e.get('old_string'))
                    if add or rem:
                        R['ev'].append((b.get('id'), 'lines_added', add)); R['ev'].append((b.get('id'), 'lines_removed', rem))
                    R['tools'].append((b.get('id'), ('sub:' if side else '') + name, 1))
            continue
        if side or d.get('isMeta') or d.get('isCompactSummary') or d.get('userType') not in (None, 'external'):
            continue
        if isinstance(content, list) and any(isinstance(b, dict) and b.get('type') == 'tool_result' for b in content):
            if any(r in line for r in REJECT):  # the raw line holds the result text; no need to re-serialise each block
                R['ev'].append((uid, 'rejections', 1))
            continue
        origin = d.get('origin')
        if isinstance(origin, dict) and origin.get('kind') not in (None, 'human'):
            continue
        texts, images = [], 0
        if isinstance(content, str):
            texts = [content]
        elif isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get('type') == 'text':
                    texts.append(b.get('text', ''))
                elif isinstance(b, dict) and b.get('type') == 'image':
                    images += 1
        full = '\n'.join(texts).strip()
        if full.startswith('[Request interrupted by user'):
            R['ev'].append((uid, 'interrupts', 1))
            continue
        if re.match(r'<command-name>', full):
            R['ev'].append((uid, 'slash_commands', 1))
            continue
        if full.startswith(INJECTED):
            continue
        typed = full
        for pat in STRIP:
            typed = re.sub(pat, ' ', typed, flags=re.S)
        typed = '\n'.join(l for l in typed.split('\n') if not IMG_TXT.match(l.strip())).strip()
        pasted = '<pasted_content' in full
        if not typed and not images and not pasted:
            continue
        f = features(typed, images)
        if pasted and not typed:
            f['p'] = 1
        R['prompts'].append((uid, ts, sid, R['entries'][-1][4], f))
    fh.close()
    return R


def desktop_sessions(start, end):
    base = HOME / 'Library' / 'Application Support' / 'Claude' / 'claude-code-sessions'
    if sys.platform.startswith('win'):
        base = Path(os.environ.get('APPDATA', '')) / 'Claude' / 'claude-code-sessions'
    elif sys.platform.startswith('linux'):
        base = HOME / '.config' / 'Claude' / 'claude-code-sessions'
    out = []
    for f in glob.glob(str(base / '**' / '*.json'), recursive=True):
        try:
            j = json.load(read_text(f))
        except (OSError, ValueError):
            continue
        if not isinstance(j, dict):
            continue
        c = parse_ts(j.get('createdAt'))
        if c is None or not (start <= c < end):
            continue
        out.append(dict(ids=[j.get('cliSessionId'), j.get('sessionId')] + list(j.get('priorCliSessionIds') or []),
                        start=c, end=parse_ts(j.get('lastActivityAt')) or c, model=j.get('model'),
                        turns=j.get('completedTurns') or 0, proj=project_key(j.get('cwd') or j.get('originCwd'))))
    return out


def main():
    a = cli()
    start, end = window(a.year)
    src = empty_source('claude', 'Claude Code')
    rts = roots()
    jobs = []
    for r in rts:
        for p in glob.glob(str(r / '*' / '*.jsonl')):
            if os.path.getmtime(p) >= start:
                jobs.append((p, start, end, False))
        for p in glob.glob(str(r / '*' / '*' / 'subagents' / '*.jsonl')):
            if os.path.getmtime(p) >= start:
                jobs.append((p, start, end, True))
    log(f'claude: {len(jobs)} transcript files in {len(rts)} roots')
    seen_u, seen_m, seen_t, seen_p, seen_e, sub_files = set(), set(), set(), set(), set(), set()
    stamps, sess_proj, sub_sessions = {}, {}, set()
    limits = {}
    with mp.Pool(max(1, min(8, (os.cpu_count() or 2)))) as pool:
        bad_files = 0
        for R in pool.imap_unordered(scan, jobs, chunksize=4):
            for u, sid, ts, side, proj in R['entries']:
                if u and (u, side) in seen_u:
                    continue
                seen_u.add((u, side))
                if side:
                    sub_sessions.add(sid)
                    continue
                stamps.setdefault(sid, []).append(ts)
                sess_proj.setdefault(sid, proj)
            for mid, ts, model, i, o, cr, cw, side, cw1, fast, web in R['usage']:
                if mid in seen_m:
                    continue
                seen_m.add(mid)
                add_usage(src, ts, model, i, o, cr, cw, cw1=cw1, web=web, fast=fast)
            for tid, name, n in R['tools']:
                if tid and (tid, name) in seen_t:
                    continue
                seen_t.add((tid, name))
                bump(src['tools'], name, n)
            for u, ts, sid, proj, f in R['prompts']:
                if u in seen_p:
                    continue
                seen_p.add(u)
                src['prompts'].append(dict(t=round(ts, 1), s=sid, proj=proj, **f))
            for k, name, n in R['ev']:
                if (k, name) in seen_e:
                    continue
                seen_e.add((k, name))
                bump(src['events'], name, n)
            if R['sub_file']:
                sub_files.add(R['sub_file'])
            if R.get('err'):
                bad_files += 1
            for ts, txt in R['limits']:
                limits[limit_key(ts, txt)] = ts
    prompted = {p['s'] for p in src['prompts']}
    for sid, st in stamps.items():
        if sid in prompted:
            src['sessions'].append(dict(s=sid, proj=sess_proj.get(sid), start=min(st), end=max(st), active=round(active_seconds(st)), sub=0))
    src['events']['subagent_sessions'] = len(sub_files)
    src['events']['limit_hits'] = len(limits)
    for k in limits:  # limit_5h / limit_week / limit_spend: windows, not messages
        bump(src['events'], 'limit_' + k[0])
    # history.jsonl: every prompt typed at the prompt box, kept after transcripts are cleaned up (30 days by default).
    # Only sessions with no transcript prompts are added, so nothing is counted twice.
    first_tx = min((p['t'] for p in src['prompts']), default=end)
    hist_n, hstamps, hproj = 0, {}, {}
    cfg = [r.parent for r in rts] + [d for d in ([Path(os.environ['CLAUDE_CONFIG_DIR'])] if os.environ.get('CLAUDE_CONFIG_DIR') else [])
                                      + [HOME / '.claude', HOME / '.config' / 'claude'] if d.is_dir()]
    for c in dict.fromkeys(x.resolve() for x in cfg):
        h = c / 'history.jsonl'
        if not h.is_file():
            continue
        try:
            for line in read_text(h):
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                ts, txt, sid = parse_ts(d.get('timestamp')), (d.get('display') or '').strip(), d.get('sessionId')
                if ts is None or not (start <= ts < end) or not txt or txt[0] in '/!#':
                    continue   # slash commands, shell (!) and memory (#) lines are not prompts
                if sid in prompted or (not sid and ts >= first_tx - 3600):
                    continue   # its transcript was read
                proj = project_key(d.get('project'))
                sid = sid or f"h-{proj}-{int(ts // 86400)}"
                key = (sid, round(ts))
                if key in seen_p:
                    continue
                seen_p.add(key)
                imgs = len(HIST_IMG.findall(txt))
                f = features(HIST_PH.sub(' ', txt).strip(), images=imgs)
                if d.get('pastedContents'):
                    f['p'] = 1
                src['prompts'].append(dict(t=round(ts, 1), s=sid, proj=proj, hist=1, **f))
                hstamps.setdefault(sid, []).append(ts); hproj.setdefault(sid, proj); hist_n += 1
        except OSError:
            continue
    for sid, st in hstamps.items():
        src['sessions'].append(dict(s=sid, proj=hproj[sid], start=min(st), end=max(st), active=round(active_seconds(st)), sub=0))
    if hist_n:
        src['extra']['history_prompts'] = hist_n
        src['notes'].append(f'{hist_n} Claude Code prompts came from history.jsonl (their transcripts were cleaned up): '
                            'counts and times are exact, tokens and tool calls for them are not stored')
    # Desktop backfill: sessions whose CLI transcript is gone (30-day cleanup)
    known = set(stamps) | set(hstamps)
    back = [s for s in desktop_sessions(start, end) if not any(i in known for i in s['ids'] if i)]
    if back:
        src['extra']['desktop_backfill'] = dict(sessions=len(back), turns=sum(s['turns'] for s in back),
                                               by_month=_by_month(back), models=_count(s['model'] for s in back))
        for s in back:
            src['sessions'].append(dict(s=(s['ids'][0] or s['ids'][1]), proj=s['proj'], start=s['start'], end=s['end'],
                                        active=None, sub=0, est_turns=s['turns'], backfill=1))
    first = min((p['t'] for p in src['prompts']), default=None)
    src['extra']['transcripts_from'] = first
    if first and first - start > 45 * 86400 and not hist_n:
        src['notes'].append('Claude Code keeps transcripts ~30 days by default (cleanupPeriodDays). '
                            'Older months come only from Desktop session metadata, if any.')
    if bad_files:
        src['notes'].append(f'{bad_files} Claude Code log file(s) could not be parsed and were skipped')
    src['found'] = bool(src['prompts'] or src['sessions'])
    p = save(a.work, 'claude', src)
    log(f'claude: {len(src["prompts"])} prompts, {len(src["sessions"])} sessions -> {p}')


def _by_month(rows):
    import datetime
    out = {}
    for s in rows:
        m = datetime.datetime.fromtimestamp(s['start']).strftime('%Y-%m')
        v = out.setdefault(m, [0, 0]); v[0] += 1; v[1] += s['turns']
    return dict(sorted(out.items()))


def _count(it):
    out = {}
    for x in it:
        out[x or '?'] = out.get(x or '?', 0) + 1
    return out


if __name__ == '__main__':
    main()
