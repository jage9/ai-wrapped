#!/usr/bin/env python3
"""Build SYNTHETIC home folders for testing the collectors. Every name, prompt and number here is invented.

    python3 dev/make_fixtures.py [--out dev/fixtures] [--year 2026]

Homes:
  solo-claude   Claude Code only, last 30 days (the default cleanup window)
  solo-codex    Codex only: rollouts (one zstd-compressed if the zstd CLI exists) + state DB
  duel          Claude + Codex, Codex leads early, Claude takes over later
  squad         Claude + Codex + Gemini CLI + OpenCode + voice + local models + a git repo with AI co-authors
  extras-only   voice + local models, no coding agent
  history-only  the fallback readers: Claude/Codex history.jsonl, Gemini logs.json, Cursor inline + time-less bubbles,
                OpenCode/Kilo legacy JSON storage, a gzipped Codex rollout; each with a session that must not count twice
  empty         nothing
"""
import argparse
import datetime
import json
import os
import random
import shutil
import sqlite3
import subprocess
import uuid
from pathlib import Path

PROJECTS = ['moonbase', 'recipe-box', 'tiny-ledger', 'garden-bot', 'pixel-zine']
VOCAB = {
    'moonbase': 'orbit lander telemetry dashboard rocket fuel launch window crater map',
    'recipe-box': 'recipe ingredient pantry grocery list oven timer soup bread',
    'tiny-ledger': 'invoice ledger tax receipt budget export csv balance',
    'garden-bot': 'sensor soil moisture tomato watering schedule pump relay',
    'pixel-zine': 'zine layout font grid poster print colour page cover',
}
OPENERS = ['bro', 'okay', 'can you', 'please', 'no', 'fix', 'why is', 'make the', 'alright', 'continue']
FILLER = 'the this it a properly everything again now make sure check'.split()
SWEARS = ['damn', 'wtf', 'crap', 'shit']
HITS = ['continue', 'fix it', 'do it', 'try again', 'yes', 'ship it']


def iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).isoformat().replace('+00:00', 'Z')


def prompt(rng, proj, spice=0.1):
    if rng.random() < 0.08:
        return rng.choice(HITS)
    words = [rng.choice(OPENERS)] + rng.sample(VOCAB[proj].split(), 3) + rng.sample(FILLER, 3)
    if rng.random() < spice:
        words.insert(rng.randrange(1, len(words)), rng.choice(SWEARS))
    if rng.random() < 0.15:
        words.append('dude')
    s = ' '.join(words)
    return s + ('?' if rng.random() < 0.2 else '')


def days(year, first, last, rng, density=0.85):
    d = datetime.date(year, *first)
    end = min(datetime.date(year, *last), datetime.date.today() - datetime.timedelta(days=1))  # nothing later than now
    out = []
    while d <= end:
        if rng.random() < density:
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


def at(d, rng, night=0.15):
    h = rng.choice([0, 1, 2, 23]) if rng.random() < night else rng.randint(9, 22)
    return datetime.datetime(d.year, d.month, d.day, h, rng.randint(0, 59), rng.randint(0, 59)).timestamp()


# ---------------------------------------------------------------- writers

def claude(home, rng, dlist, per_day=(4, 12), projects=PROJECTS[:3]):
    enc = lambda p: '-' + str(p).strip('/').replace('/', '-').replace('.', '-')
    n = 0
    for d in dlist:
        proj = rng.choice(projects)
        cwd = home / 'Projects' / proj
        folder = home / '.claude' / 'projects' / enc(cwd)
        folder.mkdir(parents=True, exist_ok=True)
        sid = str(uuid.UUID(int=rng.getrandbits(128)))
        t = at(d, rng)
        lines = []
        for i in range(rng.randint(*per_day)):
            t += rng.randint(30, 400)
            uid = str(uuid.UUID(int=rng.getrandbits(128)))
            if rng.random() < 0.04:
                lines.append(dict(type='user', timestamp=iso(t), sessionId=sid, uuid=uid, cwd=str(cwd), userType='external',
                                  message=dict(role='user', content=[dict(type='text', text='[Request interrupted by user]')])))
                continue
            content = prompt(rng, proj)
            if rng.random() < 0.1:
                content = [dict(type='text', text=content), dict(type='image', source=dict(type='base64', media_type='image/png', data='AAAA'))]
            lines.append(dict(type='user', timestamp=iso(t), sessionId=sid, uuid=uid, cwd=str(cwd), userType='external',
                              message=dict(role='user', content=content)))
            if d.day % 10 == 0 and i < 3:
                lines.append(dict(type='assistant', timestamp=iso(t + 1), sessionId=sid, uuid=uid + 'L', cwd=str(cwd),
                                  message=dict(model='<synthetic>', role='assistant', content=[dict(type='text', text="You've hit your session limit · resets 4pm (UTC)")])))
            n += 1
            t += rng.randint(5, 90)
            tool = rng.choice([('Bash', dict(command='npm test')), ('Edit', dict(old_string='a\nb', new_string='a\nb\nc')),
                               ('Bash', dict(command='git commit -m "wip"')), ('Agent', dict(prompt='look around')), ('mcp__fake__tool', {})])
            u = dict(input_tokens=rng.randint(5, 50), output_tokens=rng.randint(200, 3000),
                     cache_read_input_tokens=rng.randint(20_000, 200_000), cache_creation_input_tokens=rng.randint(0, 20_000))
            k = int(uid[-4:], 16) if all(c in '0123456789abcdef' for c in uid[-4:]) else len(lines)
            # pricing detail: some 1-hour cache writes, fast-mode replies and server web searches
            u['cache_creation'] = dict(ephemeral_1h_input_tokens=u['cache_creation_input_tokens'] if k % 7 == 0 else 0,
                                       ephemeral_5m_input_tokens=0 if k % 7 == 0 else u['cache_creation_input_tokens'])
            if k % 11 == 0:
                u['speed'] = 'fast'
            if k % 13 == 0:
                u['server_tool_use'] = dict(web_search_requests=1)
            lines.append(dict(type='assistant', timestamp=iso(t), sessionId=sid, uuid=uid + 'a', cwd=str(cwd), requestId='req_' + uid[:8],
                              message=dict(id='msg_' + uid[:12], model=rng.choice(['claude-opus-5-5', 'claude-sonnet-5-5']), role='assistant',
                                           usage=u,
                                           content=[dict(type='text', text='ok'), dict(type='tool_use', id='toolu_' + uid[:10], name=tool[0], input=tool[1])])))
        with open(folder / f'{sid}.jsonl', 'w') as fh:
            fh.write('\n'.join(json.dumps(x) for x in lines) + '\n')
        os.utime(folder / f'{sid}.jsonl', (t, t))
    return n


def codex(home, rng, dlist, per_day=(3, 10), projects=PROJECTS[2:], compress_one=True):
    C = home / '.codex'
    threads = []
    n = 0
    for d in dlist:
        proj = rng.choice(projects)
        cwd = str(home / 'Projects' / proj)
        tid = str(uuid.UUID(int=rng.getrandbits(128)))
        t = at(d, rng)
        folder = C / 'sessions' / f'{d.year}' / f'{d.month:02d}' / f'{d.day:02d}'
        folder.mkdir(parents=True, exist_ok=True)
        L = [dict(type='session_meta', timestamp=iso(t), payload=dict(id=tid, source='cli', originator='codex_cli_rs', cwd=cwd))]
        total = 0
        model = rng.choice(['gpt-5.5', 'gpt-5.6-codex'])
        for i in range(rng.randint(*per_day)):
            turn = f'{tid[:8]}-turn-{i}'  # real turn ids are unique uuids
            t += rng.randint(30, 500)
            L.append(dict(type='turn_context', timestamp=iso(t), payload=dict(turn_id=turn, model=model, cwd=cwd)))
            L.append(dict(type='event_msg', timestamp=iso(t), payload=dict(type='task_started', turn_id=turn)))
            L.append(dict(type='event_msg', timestamp=iso(t), payload=dict(type='item_completed', turn_id=turn,
                                                                              item=dict(type='UserMessage', id=f'{turn}-u', content=[dict(type='text', text=prompt(rng, proj, 0.2))]))))
            n += 1
            t += rng.randint(10, 200)
            L.append(dict(type='event_msg', timestamp=iso(t), payload=dict(type='item_completed', turn_id=turn,
                                                                              item=dict(type='CommandExecution', id=f'{turn}-c', command=['bash', '-lc', 'pytest -q']))))
            last = dict(input_tokens=rng.randint(30_000, 150_000), cached_input_tokens=0, output_tokens=rng.randint(300, 4000))
            if i % 9 == 8:  # a long-context request (prompt over 272K): priced at the model's long rates
                last['input_tokens'] = 300_000
            last['cached_input_tokens'] = int(last['input_tokens'] * 0.9)
            total += last['input_tokens'] + last['output_tokens']
            win = int(t // 18000) * 18000 + 18000  # the 5-hour window this turn falls in
            used = min(100.0, 20 + 12 * i) if d.day % 4 == 0 else 15.0  # every 4th day runs into the wall
            rl = dict(limit_id='codex', primary=dict(used_percent=used, window_minutes=300, resets_at=win + rng.randint(0, 90)),
                      secondary=dict(used_percent=30.0, window_minutes=10080, resets_at=int(t // 604800) * 604800 + 604800 + rng.randint(0, 90)))
            L.append(dict(type='event_msg', timestamp=iso(t), payload=dict(type='token_count', rate_limits=rl,
                                                                              info=dict(total_token_usage=dict(total_tokens=total), last_token_usage=last))))
            if rng.random() < 0.05:
                L.append(dict(type='event_msg', timestamp=iso(t), payload=dict(type='turn_aborted', turn_id=turn)))
            L.append(dict(type='event_msg', timestamp=iso(t), payload=dict(type='task_complete', turn_id=turn, duration_ms=60000)))
        f = folder / f'rollout-{d.isoformat()}T00-00-00-{tid}.jsonl'
        f.write_text('\n'.join(json.dumps(x) for x in L) + '\n')
        os.utime(f, (t, t))
        threads.append((tid, int(at(d, rng)), model, total, 'cli', cwd))
    if compress_one and threads and shutil.which('zstd'):
        f = sorted((C / 'sessions').rglob('rollout-*.jsonl'))[0]
        subprocess.run(['zstd', '-q', '--rm', str(f)], check=True)
    C.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(C / 'state_5.sqlite')
    con.execute('create table threads (id text primary key, created_at integer, model text, tokens_used integer, source text, cwd text, '
                'first_user_message text, agent_role text, updated_at integer)')
    con.executemany('insert into threads values (?,?,?,?,?,?,?,?,?)', [(a, b, c, dd, e, f, 'SECRET-SHOULD-NEVER-BE-READ', None, b + 600) for a, b, c, dd, e, f in threads])
    con.execute('create table thread_spawn_edges (parent_thread_id text, child_thread_id text)')
    con.commit(); con.close()
    (C / 'auth.json').write_text('{"tokens": "FAKE-CANARY-DO-NOT-READ"}')
    return n


def gemini(home, rng, dlist):
    n = 0
    for d in dlist:
        f = home / '.gemini' / 'tmp' / 'pixel-zine' / 'chats' / f'session-{d.isoformat()}.json'
        f.parent.mkdir(parents=True, exist_ok=True)
        t = at(d, rng)
        msgs = []
        for i in range(rng.randint(2, 6)):
            t += 120
            msgs.append(dict(id=f'u{i}', type='user', timestamp=iso(t), content=prompt(rng, 'pixel-zine')))
            msgs.append(dict(id=f'g{i}', type='gemini', timestamp=iso(t + 20), model='gemini-3-pro', content='ok',
                             tokens=dict(input=40_000, output=900, cached=30_000, thoughts=300), toolCalls=[dict(name='run_shell_command')]))
            n += 1
        f.write_text(json.dumps(dict(sessionId=str(uuid.UUID(int=rng.getrandbits(128))), messages=msgs)))
        os.utime(f, (t, t))
    (home / '.gemini' / 'oauth_creds.json').write_text('{"refresh_token": "FAKE-CANARY-DO-NOT-READ"}')
    return n


def opencode(home, rng, dlist, tool='opencode'):
    db = home / '.local' / 'share' / tool / f'{tool}.db'
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute('create table session (id text, parent_id text, directory text, time_created integer, time_updated integer, model text, cost real, '
                'tokens_input integer, tokens_output integer, tokens_reasoning integer, tokens_cache_read integer, tokens_cache_write integer, '
                'summary_additions integer, summary_deletions integer, title text)')
    con.execute('create table message (id text, session_id text, time_created integer, data text)')
    con.execute('create table part (id text, message_id text, data text)')
    n = 0
    for d in dlist:
        sid = 'ses_' + uuid.UUID(int=rng.getrandbits(128)).hex[:12]
        t = at(d, rng)
        con.execute('insert into session values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (sid, None, str(home / 'Projects' / 'garden-bot'), int(t * 1000), int(t * 1000) + 9e5,
                                                                              json.dumps(dict(providerID='x', modelID='kimi-k3')), 0.07, 9000, 1200, 100, 50000, 0, 40, 12, 'PRIVATE TITLE'))
        for i in range(rng.randint(2, 5)):
            t += 200
            mid = f'{sid}-m{i}'
            con.execute('insert into message values (?,?,?,?)', (mid, sid, int(t * 1000), json.dumps(dict(role='user'))))
            con.execute('insert into part values (?,?,?)', (mid + 'p', mid, json.dumps(dict(type='text', text=prompt(rng, 'garden-bot')))))
            n += 1
    con.commit(); con.close()
    return n


def voice(home, rng, dlist):
    db = home / 'Library' / 'Application Support' / 'superwhisper' / 'database' / 'superwhisper.sqlite'
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute('create table recording_stat_lines (datetime text, wordCount integer, duration integer, appName text)')
    con.execute('create table recording_fts (text)')  # content table: must never be read
    con.execute("insert into recording_fts values ('PRIVATE DICTATION CANARY')")
    n = 0
    for d in dlist:
        for _ in range(rng.randint(5, 40)):
            w = rng.randint(5, 120)
            con.execute('insert into recording_stat_lines values (?,?,?,?)', (iso(at(d, rng)), w, int(w / 115 * 60_000), rng.choice(['Terminal', 'Claude', 'Notes'])))
            n += 1
    con.commit(); con.close()
    return n


def chat_exports(home, rng, dlist):
    """ChatGPT conversations.json, a Claude.ai export zip and a Gemini Takeout MyActivity.json, all invented."""
    import zipfile
    dl = home / 'Downloads'
    dl.mkdir(parents=True, exist_ok=True)
    gpt, cl, gm = [], [], []
    n = dict(chatgpt=0, claude_ai=0, gemini_app=0)
    for i, d in enumerate(dlist):
        t = at(d, rng)
        msgs = {f'm{j}': dict(message=dict(author=dict(role='user' if j % 2 == 0 else 'assistant'), create_time=t + 60 * j,
                                            content=dict(parts=[prompt(rng, 'recipe-box')]))) for j in range(4)}
        gpt.append(dict(id=f'c{i}', create_time=t, mapping=msgs)); n['chatgpt'] += 2
        cl.append(dict(uuid=f'u{i}', created_at=iso(t), chat_messages=[dict(sender='human', created_at=iso(t), text=prompt(rng, 'pixel-zine')),
                                                                     dict(sender='assistant', created_at=iso(t + 30), text='sure')]))
        n['claude_ai'] += 1
        gm.append(dict(time=iso(t), title='Prompted ' + prompt(rng, 'garden-bot'))); gm.append(dict(time=iso(t), title='Used Gemini Apps'))
        n['gemini_app'] += 1
    (dl / 'conversations.json').write_text(json.dumps(gpt))
    with zipfile.ZipFile(dl / 'claude-export.zip', 'w') as z:
        z.writestr('data/conversations.json', json.dumps(cl))
    (dl / 'MyActivity.json').write_text(json.dumps(gm))
    return n


def grok(home, rng, dlist):
    """Grok Build summary.json per session, fields as documented by xAI (invented values)."""
    import urllib.parse
    n = 0
    for d in dlist:
        cwd = str(home / 'Projects' / 'garden-bot')
        sid = str(uuid.UUID(int=rng.getrandbits(128)))
        f = home / '.grok' / 'sessions' / urllib.parse.quote(cwd, safe='') / sid / 'summary.json'
        f.parent.mkdir(parents=True, exist_ok=True)
        t = at(d, rng)
        f.write_text(json.dumps(dict(info=dict(session_id=sid, cwd=cwd), created_at=iso(t), updated_at=iso(t + 1800), current_model_id='grok-code-2',
                                     num_messages=12, num_chat_messages=24, parent_session_id=None)))
        os.utime(f, (t, t))
        n += 1
    (home / '.grok' / 'mcp-oauth-tokens.json').write_text('{"t": "FAKE-CANARY-DO-NOT-READ"}')
    return n


def unknown_tools(home, rng, dlist):
    """Tools no bundled collector knows, for discover.py + generic.py: a JSONL agent (~/.nova), a dictation app with a
    text column that must never be read (EchoVoice), and a messaging app that must be ignored (Telegram)."""
    n_agent = n_voice = 0
    for i, d in enumerate(dlist):
        sid = f'nova-{i}'
        f = home / '.nova' / 'sessions' / 'pixel-zine' / f'{sid}.jsonl'
        f.parent.mkdir(parents=True, exist_ok=True)
        t = at(d, rng)
        lines = []
        for j in range(rng.randint(1, 4)):
            lines.append(dict(type='message', role='user', ts=iso(t + 120 * j), cwd=str(home / 'Projects' / 'pixel-zine'),
                              content=[dict(type='text', text=prompt(rng, 'pixel-zine'))]))
            lines.append(dict(type='message', role='assistant', ts=iso(t + 120 * j + 30), model='nova-1',
                              usage=dict(input_tokens=1200, output_tokens=300), content=[dict(type='text', text='done')]))
            n_agent += 1
        lines.append(dict(type='status', ts=iso(t), state='idle'))
        f.write_text('\n'.join(json.dumps(x) for x in lines))
    db = home / 'Library' / 'Application Support' / 'EchoVoice' / 'echo.sqlite'
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute('create table transcriptions (created_at text, words integer, seconds real, app text, text text)')
    for d in dlist:
        for _ in range(rng.randint(2, 6)):
            w = rng.randint(5, 80)
            con.execute('insert into transcriptions values (?,?,?,?,?)', (iso(at(d, rng)), w, w / 2.0, 'Notes', 'VOICE TEXT CANARY'))
            n_voice += 1
    con.commit(); con.close()
    tg = home / 'Library' / 'Application Support' / 'Telegram Desktop' / 'chats'
    tg.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(tg / 'messages.sqlite')
    con.execute('create table messages (ts text, text text)')
    con.execute("insert into messages values ('2026-01-01', 'MESSAGING CANARY')")
    con.commit(); con.close()
    return n_agent, n_voice


def local_models(home):
    m = home / '.ollama' / 'models'
    (m / 'manifests' / 'registry.ollama.ai' / 'library' / 'llama4').mkdir(parents=True, exist_ok=True)
    (m / 'manifests' / 'registry.ollama.ai' / 'library' / 'llama4' / 'latest').write_text('{}')
    (m / 'blobs').mkdir(parents=True, exist_ok=True)
    with open(m / 'blobs' / 'sha256-fake', 'wb') as fh:
        fh.truncate(50_000_000)  # sparse: 50 MB on paper, ~0 on disk


def git_repo(home, rng, dlist):
    (home / '.gitconfig').write_text('[user]\n\tname = Test Person\n\temail = test@example.invalid\n')
    repo = home / 'Projects' / 'moonbase'
    repo.mkdir(parents=True, exist_ok=True)
    # pin git to this folder: if the fixture folder vanished mid-run (two test runs at once), a plain `git commit`
    # would walk up and commit into the skill's own repo
    env = dict(os.environ, HOME=str(home), GIT_CONFIG_NOSYSTEM='1', GIT_DIR=str(repo / '.git'), GIT_WORK_TREE=str(repo),
               GIT_CEILING_DIRECTORIES=str(home))
    subprocess.run(['git', 'init', '-q', str(repo)], cwd=repo, env={k: v for k, v in env.items() if k not in ('GIT_DIR', 'GIT_WORK_TREE')}, check=True)
    n = 0
    for d in dlist[::3]:
        ts = int(at(d, rng))
        (repo / 'log.txt').write_text(str(ts))
        trailer = rng.choice(['Co-Authored-By: Claude <noreply@anthropic.com>', 'Co-authored-by: Codex <codex@openai.com>', ''])
        e = dict(env, GIT_AUTHOR_DATE=f'@{ts}', GIT_COMMITTER_DATE=f'@{ts}')
        subprocess.run(['git', 'add', '-A'], cwd=repo, env=e, check=True)
        subprocess.run(['git', 'commit', '-q', '-m', f'update {n}' + (f'\n\n{trailer}' if trailer else '')], cwd=repo, env=e, check=True)
        n += 1
    return n


def history_only(home, rng, Y):
    """Fallback readers, each next to a source that must win so nothing is counted twice. Returns the expected counts,
    worked out by construction (not by running a collector)."""
    import gzip
    yday = datetime.date.today() - datetime.timedelta(days=1)
    base = min(datetime.date(Y, 6, 1), yday - datetime.timedelta(days=10))
    base = max(base, datetime.date(Y, 1, 1))

    def T(k, h, m=0):  # day base+k at h:m local -> epoch seconds (clamped to yesterday; hours keep the order)
        d = min(base + datetime.timedelta(days=k), yday)
        return datetime.datetime(d.year, d.month, d.day, h, m).timestamp()
    old = datetime.datetime(Y - 1, 12, 1, 12).timestamp()  # last year: always skipped
    P = lambda proj: prompt(rng, proj, 0)
    jl = lambda f, rows: f.write_text('\n'.join(json.dumps(x) for x in rows) + '\n')
    E = dict(sessions={}, history_prompts={}, wanted_sessions={})

    # ---- Claude: one transcript session (also in history), history-only sessions, sessionless lines, slash commands
    cwd = home / 'Projects' / 'moonbase'
    folder = home / '.claude' / 'projects' / ('-' + str(cwd).strip('/').replace('/', '-').replace('.', '-'))
    folder.mkdir(parents=True)
    tx = [(T(5, 12, i * 5), P('moonbase')) for i in range(2)]
    lines = []
    for i, (t, txt) in enumerate(tx):
        lines.append(dict(type='user', timestamp=iso(t), sessionId='cl-tx', uuid=f'cl-tx-u{i}', cwd=str(cwd), userType='external',
                          message=dict(role='user', content=txt)))
        lines.append(dict(type='assistant', timestamp=iso(t + 30), sessionId='cl-tx', uuid=f'cl-tx-a{i}', cwd=str(cwd), requestId=f'req_{i}',
                          message=dict(id=f'msg_{i}', model='claude-opus-5-5', role='assistant', content=[dict(type='text', text='ok')],
                                       usage=dict(input_tokens=10, output_tokens=200, cache_read_input_tokens=1000, cache_creation_input_tokens=0))))
    jl(folder / 'cl-tx.jsonl', lines)
    rp = str(home / 'Projects' / 'recipe-box')
    H = lambda t, txt, sid, proj=rp, **kw: dict(display=txt, pastedContents=kw.get('paste', {}), timestamp=int(t * 1000), project=proj,
                                                **({'sessionId': sid} if sid else {}))
    hist = [H(t, txt, 'cl-tx', str(cwd)) for t, txt in tx]                                  # transcript was read: skip
    hist.append(H(T(5, 12, 20), '/compact', 'cl-tx', str(cwd)))
    hist.append(H(T(0, 10), P('recipe-box'), None))                                          # sessionless, before the transcripts: count
    hist += [H(T(1, 9, i * 3), P('recipe-box'), 'cl-h1', paste={'1': dict(id=1, type='text', content='PASTED CANARY text')} if i == 0 else {})
             for i in range(3)]
    hist.append(H(T(1, 9, 30), '/clear', 'cl-h1'))                                           # slash command: skip
    hist.append(H(T(1, 9, 31), '   ', 'cl-h1'))                                              # nothing typed: skip
    h2 = [H(T(2, 20, i * 4), P('recipe-box'), 'cl-h2') for i in range(2)]
    hist += h2 + [dict(h2[0])]                                                              # the same line twice: count once
    hist.append(H(T(6, 15), P('recipe-box'), None))                                          # sessionless, after transcripts began: skip
    hist.append(H(old, P('recipe-box'), 'cl-old'))                                           # last year: skip
    jl(home / '.claude' / 'history.jsonl', hist)
    nosid = f"h-recipe-box-{int(T(0, 10) // 86400)}"
    E['claude'] = 2 + 1 + 3 + 2
    E['history_prompts']['claude'] = 6
    E['wanted_sessions']['claude'] = {'cl-tx': 2, 'cl-h1': 3, 'cl-h2': 2, nosid: 1}

    # ---- Codex: a plain and a gzipped rollout (both also in history), a history-only thread, a sub-agent thread
    C = home / '.codex'
    def rollout(tid, k, n, gz=False):
        t = T(k, 11)
        cwd = str(home / 'Projects' / 'tiny-ledger')
        L = [dict(type='session_meta', timestamp=iso(t), payload=dict(id=tid, source='cli', originator='codex_cli_rs', cwd=cwd))]
        said = []
        for i in range(n):
            t += 300
            turn = f'{tid}-turn-{i}'
            txt = P('tiny-ledger')
            said.append((t, txt))
            L.append(dict(type='turn_context', timestamp=iso(t), payload=dict(turn_id=turn, model='gpt-5.5', cwd=cwd)))
            L.append(dict(type='event_msg', timestamp=iso(t), payload=dict(type='task_started', turn_id=turn)))
            L.append(dict(type='event_msg', timestamp=iso(t), payload=dict(type='item_completed', turn_id=turn,
                                                                              item=dict(type='UserMessage', id=f'{turn}-u', content=[dict(type='text', text=txt)]))))
            L.append(dict(type='event_msg', timestamp=iso(t + 60), payload=dict(type='task_complete', turn_id=turn, duration_ms=60000)))
        d = datetime.date.fromtimestamp(t)
        folder = C / 'sessions' / f'{d.year}' / f'{d.month:02d}' / f'{d.day:02d}'
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / f'rollout-{d.isoformat()}T11-00-00-{tid}.jsonl'
        body = '\n'.join(json.dumps(x) for x in L) + '\n'
        if gz:
            with gzip.open(str(f) + '.gz', 'wt') as fh:
                fh.write(body)
        else:
            f.write_text(body)
        return said
    r1, r2 = rollout('cx-plain', 3, 2), rollout('cx-gz', 4, 3, gz=True)
    ch = [dict(session_id=sid, ts=int(t), text=txt) for sid, said in (('cx-plain', r1), ('cx-gz', r2)) for t, txt in said]  # rollouts won: skip
    ch += [dict(session_id='cx-hist', ts=int(T(1, 14, i * 2)), text=P('tiny-ledger')) for i in range(3)]
    ch.append(dict(session_id='cx-hist', ts=int(T(1, 14, 30)), text='/status'))                # slash command: skip
    ch.append(dict(session_id='cx-sub', ts=int(T(1, 15)), text=P('tiny-ledger')))               # a sub-agent thread: skip
    ch.append(dict(session_id='cx-old', ts=int(old), text=P('tiny-ledger')))                     # last year: skip
    jl(C / 'history.jsonl', ch)
    con = sqlite3.connect(C / 'state_5.sqlite')
    con.execute('create table threads (id text primary key, created_at integer, model text, tokens_used integer, source text, cwd text, '
                'first_user_message text, agent_role text, updated_at integer)')
    for tid, k, role in (('cx-plain', 3, None), ('cx-gz', 4, None), ('cx-hist', 1, None), ('cx-sub', 1, 'explorer')):
        con.execute('insert into threads values (?,?,?,?,?,?,?,?,?)', (tid, int(T(k, 11)), 'gpt-5.5', 5000, 'cli', str(home / 'Projects' / 'tiny-ledger'),
                                                                     'SECRET-SHOULD-NEVER-BE-READ', role, int(T(k, 12))))
    con.execute('create table thread_spawn_edges (parent_thread_id text, child_thread_id text)')
    con.execute("insert into thread_spawn_edges values ('cx-hist', 'cx-sub')")
    con.commit(); con.close()
    (C / 'auth.json').write_text('{"tokens": "FAKE-CANARY-DO-NOT-READ"}')
    E['codex'] = 2 + 3 + 3
    E['history_prompts']['codex'] = 3
    E['wanted_sessions']['codex'] = {'cx-plain': 2, 'cx-gz': 3, 'cx-hist': 3}

    # ---- Gemini CLI: one chat file (its session also in logs.json), and sessions known only from logs.json
    G = home / '.gemini' / 'tmp'
    (G / 'pixel-zine' / 'chats').mkdir(parents=True)
    g0 = [(T(2, 10, i * 2), P('pixel-zine')) for i in range(2)]
    msgs = []
    for i, (t, txt) in enumerate(g0):
        msgs.append(dict(id=f'u{i}', type='user', timestamp=iso(t), content=txt))
        msgs.append(dict(id=f'g{i}', type='gemini', timestamp=iso(t + 20), model='gemini-3-pro', content='ok', tokens=dict(input=900, output=90, cached=0)))
    (G / 'pixel-zine' / 'chats' / 'session-chat.json').write_text(json.dumps(dict(sessionId='gm-chat', messages=msgs)))
    LG = lambda sid, i, t, txt, typ='user': dict(sessionId=sid, messageId=i, type=typ, message=txt, timestamp=iso(t))
    logs = [LG('gm-chat', i, t, txt) for i, (t, txt) in enumerate(g0)]                         # chat file won: skip
    logs += [LG('gm-log1', i, T(3, 18, i * 3), P('pixel-zine')) for i in range(3)]
    logs.append(dict(logs[-1]))                                                                # the same entry twice: count once
    logs.append(LG('gm-log1', 9, T(3, 18, 30), '/stats'))                                      # slash command: skip
    logs.append(LG('gm-log1', 10, T(3, 18, 31), 'CANARY not a user message', typ='gemini'))   # not yours: skip
    logs.append(LG('gm-old', 0, old, P('pixel-zine')))                                         # last year: skip
    (G / 'pixel-zine' / 'logs.json').write_text(json.dumps(logs))
    (G / 'garden-bot').mkdir(parents=True)                                                    # a project with no chats folder at all
    (G / 'garden-bot' / 'logs.json').write_text(json.dumps([LG('gm-log2', i, T(4, 8, i * 5), P('garden-bot')) for i in range(2)]))
    E['gemini'] = 2 + 3 + 2
    E['wanted_sessions']['gemini'] = {'gm-chat': 2, 'gm-log1': 3, 'gm-log2': 2}

    # ---- Cursor: an older composer with the messages inline, a composer with only lastUpdatedAt, bubbles with no time
    def cursor_db(db):
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(db)
        con.execute('create table cursorDiskKV (key text unique on conflict replace, value blob)')
        kv = lambda k, v: con.execute('insert into cursorDiskKV values (?,?)', (k, json.dumps(v)))
        kv('composerData:cu-inline', dict(composerId='cu-inline', name='PRIVATE TITLE', createdAt=int(T(2, 14) * 1000), conversation=[
            dict(bubbleId='b1', type=1, text=P('pixel-zine')), dict(bubbleId='b2', type=2, text='sure'),
            dict(bubbleId='b3', type=1, text=P('pixel-zine')), dict(bubbleId='b4', type=1, text='   ')]))
        kv('bubbleId:cu-inline:b1', dict(type=1, text=P('pixel-zine')))                         # same bubble as inline b1: count once
        kv('composerData:cu-updated', dict(composerId='cu-updated', name='PRIVATE TITLE', lastUpdatedAt=int(T(3, 16) * 1000)))
        kv('bubbleId:cu-updated:x1', dict(type=1, text=P('pixel-zine')))                       # no createdAt: the composer's time
        kv('bubbleId:cu-updated:x2', dict(type=1, text=P('pixel-zine'), createdAt=iso(T(3, 16, 10))))
        kv('bubbleId:cu-updated:x3', dict(type=2, text='done'))
        kv('composerData:cu-old', dict(composerId='cu-old', createdAt=int(old * 1000)))
        kv('bubbleId:cu-old:y1', dict(type=1, text=P('pixel-zine')))                            # last year's composer: skip
        kv('bubbleId:cu-orphan:z1', dict(type=1, text=P('pixel-zine')))                         # no time and no composer: skip
        con.commit(); con.close()
    cursor_db(home / 'Library' / 'Application Support' / 'Cursor' / 'User' / 'globalStorage' / 'state.vscdb')  # macOS
    cursor_db(home / '.config' / 'Cursor' / 'User' / 'globalStorage' / 'state.vscdb')                          # Linux
    E['cursor'] = 2 + 2
    E['wanted_sessions']['cursor'] = {'cu-inline': 2, 'cu-updated': 2}

    # ---- OpenCode (JSON storage only, no opencode.db) and Kilo (a kilo.db plus storage it never migrated)
    def legacy(tool, sessions):
        S = home / '.local' / 'share' / tool / 'storage'
        words = 0
        for sid, k, parent, msgs in sessions:
            f = S / 'session' / 'proj0123abcd' / f'{sid}.json'
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(dict(id=sid, title='PRIVATE TITLE', directory=str(home / 'Projects' / 'garden-bot'),
                                         time=dict(created=int(T(k, 9) * 1000), updated=int(T(k, 10) * 1000)), **({'parentID': parent} if parent else {}))))
            for j, (role, parts) in enumerate(msgs):
                mid = f'msg_{sid}_{j}'
                m = S / 'message' / sid / f'{mid}.json'
                m.parent.mkdir(parents=True, exist_ok=True)
                body = dict(id=mid, sessionID=sid, role=role, time=dict(created=int(T(k, 9, j * 4) * 1000)))
                if role == 'assistant':
                    body.update(modelID='kimi-k3', cost=0.05, tokens=dict(input=900, output=120, reasoning=30, cache=dict(read=4000, write=0)))
                m.write_text(json.dumps(body))
                for q, (txt, syn) in enumerate(parts):
                    pf = S / 'part' / mid / f'prt_{q}.json'
                    pf.parent.mkdir(parents=True, exist_ok=True)
                    pf.write_text(json.dumps(dict(id=f'prt_{q}', messageID=mid, type='text', text=txt, **({'synthetic': True} if syn else {}))))
                    if role == 'user' and not syn and not parent:
                        words += len(txt.split())
        return words
    syn = ('Called the Read tool with the following input SYNTHETIC filler words here', True)
    E['opencode_words'] = legacy('opencode', [
        ('ses_oc_main', 5, None, [('user', [(P('garden-bot'), False), syn]), ('assistant', []), ('user', [(P('garden-bot'), False)]),
                                   ('user', [syn])]),                                           # synthetic text only: not a prompt
        ('ses_oc_child', 5, 'ses_oc_main', [('user', [(P('garden-bot'), False)]), ('assistant', [])]),   # sub-agent: no prompts
    ])
    o = home / '.local' / 'share' / 'opencode' / 'storage' / 'session' / 'proj0123abcd' / 'ses_oc_old.json'
    o.write_text(json.dumps(dict(id='ses_oc_old', directory=str(home), time=dict(created=int(old * 1000)))))   # last year: skip
    E['opencode'] = 2
    E['opencode_cost'] = 0.10
    E['wanted_sessions']['opencode'] = {'ses_oc_main': 2, 'ses_oc_child': 0}
    E['kilo_db'] = opencode(home, rng, [base], tool='kilo')
    con = sqlite3.connect(home / '.local' / 'share' / 'kilo' / 'kilo.db')
    kdb = con.execute('select id from session').fetchone()[0]
    con.close()
    legacy('kilo', [(kdb, 5, None, [('user', [(P('garden-bot'), False)])]),                  # already in kilo.db: skip
                    ('ses_kilo_json', 6, None, [('user', [(P('garden-bot'), False)]), ('user', [(P('garden-bot'), False)])])])
    E['kilo'] = E['kilo_db'] + 2
    E['wanted_sessions']['kilo'] = {kdb: E['kilo_db'], 'ses_kilo_json': 2}
    for t, w in E['wanted_sessions'].items():
        E['sessions'][t] = len(w)
    return E


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=str(Path(__file__).resolve().parent / 'fixtures'))
    ap.add_argument('--year', type=int, default=datetime.date.today().year)
    a = ap.parse_args()
    out = Path(a.out)
    shutil.rmtree(out, ignore_errors=True)
    Y = a.year
    today = datetime.date.today()
    last30 = (today - datetime.timedelta(days=30)) if today.year == Y else datetime.date(Y, 12, 1)
    expect = {}
    for name in ['solo-claude', 'solo-codex', 'duel', 'squad', 'extras-only', 'history-only', 'empty']:
        home = out / name
        home.mkdir(parents=True)
        rng = random.Random(name)
        e = dict(claude=0, codex=0, gemini=0, opencode=0, voice=0, commits=0, claude_limit_days=0)
        if name == 'solo-claude':
            cd = days(Y, (last30.month, last30.day), (12, 31), rng)
            e['claude'], e['claude_limit_days'] = claude(home, rng, cd), sum(1 for d in cd if d.day % 10 == 0)
        elif name == 'solo-codex':
            e['codex'] = codex(home, rng, days(Y, (3, 1), (12, 31), rng, 0.5))
        elif name in ('duel', 'squad'):
            e['codex'] = codex(home, rng, days(Y, (2, 1), (8, 31), rng, 0.7))
            cd = days(Y, (6, 1), (12, 31), rng, 0.9)
            e['claude'], e['claude_limit_days'] = claude(home, rng, cd, per_day=(8, 20)), sum(1 for d in cd if d.day % 10 == 0)
            if name == 'squad':
                e['gemini'] = gemini(home, rng, days(Y, (4, 1), (5, 15), rng, 0.4))
                e['opencode'] = opencode(home, rng, days(Y, (9, 1), (10, 31), rng, 0.3))
                e['grok_sessions'] = grok(home, rng, days(Y, (10, 1), (11, 15), rng, 0.3))
                e['voice'] = voice(home, rng, days(Y, (7, 1), (12, 31), rng, 0.8))
                e['nova'], e['echo_voice'] = unknown_tools(home, rng, days(Y, (3, 1), (6, 30), rng, 0.4))
                local_models(home)
                e['commits'] = git_repo(home, rng, days(Y, (6, 1), (12, 31), rng, 0.9))
        elif name == 'extras-only':
            e['voice'] = voice(home, rng, days(Y, (5, 1), (12, 31), rng, 0.6))
            local_models(home)
            e['chat'] = chat_exports(home, rng, days(Y, (1, 1), (12, 31), rng, 0.3))
        elif name == 'history-only':
            e.update(history_only(home, rng, Y))
        expect[name] = e
    (out / 'expect.json').write_text(json.dumps(expect, indent=1))
    print(json.dumps(expect))


if __name__ == '__main__':
    main()
