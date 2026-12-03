#!/usr/bin/env python3
"""Synthetic decks for the film tests: copies each fixture's stats.json into the eval workspace, writes a profile.json
the way the agent would (copy traced to the stats), and builds wrapped.html. All data is synthetic (dev/make_fixtures.py).

    python3 dev/film_profiles.py [case ...]      # cases: squad duel duel-wall solo-claude solo-codex extras-only ten solo-antigravity

ten: every bundled agent plus two discovered ones (the most a deck has to fit). solo-antigravity: one agent that isn't
Claude or Codex.

Output: skills/ai-wrapped-workspace/film/<case>/out/wrapped.html
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / 'dev' / 'fixtures'
OUT = ROOT / 'skills' / 'ai-wrapped-workspace' / 'film'
BUILD = ROOT / 'skills' / 'ai-wrapped' / 'scripts' / 'build.py'
YEAR = 2026
NAMES = {'p1': ('The Forever Beta', 'shipping next week since March'), 'p2': ('Three Weeks in March', 'it was going to be a weekend'),
         'p3': ('Soup Season', 'a pantry app that became a lifestyle'), 'p4': ('Watering Can', 'watered at 2 am'),
         'p5': ('Print Run', 'paper is not dead, just slow'), 'p6': ('Moving Boxes', 'unpacked in October'),
         'p7': ('The Spreadsheet Years', 'one tab became forty'), 'p8': ('Tiny Desk Bot', 'it says good morning'),
         'p9': ('Borrowed Time', 'a timer for timers'), 'p10': ('Paper Planes', 'they fly, mostly'),
         'p11': ('Second Draft', 'then a third'), 'p12': ('Quiet Hours', 'notifications, off')}


def base(S, lineup, **kw):
    t = S['totals']
    copy = {
        'tally': {'headline': f"{t['hours']} hours. That's a part-time job you never applied for." if t['hours'] >= 200 else f"{t['hours']} hours, and it was only the beginning."},
        'arc': {'headline': 'Number go up.'},
        'prime_time': {'headline': ''},
        'streak': {'headline': 'Longest relationship you had this year.'},
        'on_repeat': {'headline': 'Your top hits'},
        'complicated': {'headline': 'It’s complicated.'},
        'swear_curve': {'headline': 'The swear curve'},
        'tokens': {'headline': f"A human reading it non-stop would need {S['tokens']['read_years']} years."},
        'voice': {'headline': 'You found your voice.'},
        'whew': {'headline': 'Whew, what a year.', 'sub': 'Now go touch grass. After one more prompt.'},
    }
    if S['switch']:
        copy['arc']['switch_note'] = f"Somewhere in {S['switch']['label']}, you caught feelings."
    eras = S['hours'].get('eras') or {}
    if len(eras) >= 2:
        pk = sorted(eras.items(), key=lambda kv: kv[1]['first'])
        a, b = pk[0][1]['peak'], pk[-1][1]['peak']
        h = lambda x: f"{x % 12 or 12} {'am' if x < 12 else 'pm'}"
        copy['prime_time']['headline'] = f'Your prime time moved {h(a)} → {h(b)}.'
    else:
        copy['prime_time']['headline'] = 'Your prime time'
    c = S.get('cost') or {}
    if c.get('total'):
        copy['api_cost'] = {'kicker': 'At API prices, that’s at least' if c.get('at_least') else 'At API prices, that’s about',
                            'sub': f"All that re-reading? Caching took ${c['cache_saved_round']:,} off the bill." if c.get('cache_saved_round') else 'Every token, at list price.'}
        if c.get('subscription'):
            copy['api_cost']['note'] = 'Good thing it was a subscription.'
    p = dict(name='Sam', tone='spicy', lineup=lineup, codenames={pj['id']: dict(title=NAMES[pj['id']][0], hint=NAMES[pj['id']][1]) for pj in S['projects'][:5]},
             archetype=dict(title='Professional Hype Man' if (S.get('habit_rank') or [''])[0] == 'bro' else 'Head of Night Shift',
                            line=f"You said “dude” to your agents {S['bro']['said']:,} times." if (S.get('habit_rank') or [''])[0] == 'bro' else 'Your agents work nights because you do.',
                            habit=(S.get('habit_rank') or ['late'])[0]),
             copy=copy)
    p.update(kw)
    wild = {w['id'] for w in p.get('wildcards', [])}
    p['lineup'] = [c for c in lineup if c in S.get('eligible', []) or c in wild]  # as the agent would: only eligible cards
    p['copy'] = {k: v for k, v in p['copy'].items() if k in p['lineup']}
    return p


def profile(case, S):
    if case == 'squad':
        return base(S, ['cover', 'tally', 'arc', 'prime_time', 'streak', 'projects', 'on_repeat', 'swear_curve', 'tokens', 'api_cost',
                        'voice', 'complicated', 'archetype', 'busiest', 'whew', 'summary'],
                    wildcards=[dict(id='busiest', primitive='big_number', data_ref='busiest.prompts', kicker='Your busiest day', unit='prompts in one day',
                                    headline=f"{S['busiest']['weekday']}, {S['busiest']['label']}. {S['standout']['busiest_vs_median']}× a normal day.")])
    if case in ('duel', 'duel-wall'):
        p = base(S, ['cover', 'tally', 'arc', 'projects', 'top_models', 'wall', 'open_relationship', 'screenshots', 'agents', 'time_machine',
                     'weekdays', 'letter', 'whew', 'summary'] if case == 'duel' else
                 ['cover', 'tally', 'arc', 'prime_time', 'projects', 'tokens', 'api_cost', 'archetype', 'whew', 'summary'],
                 wildcards=[dict(id='weekdays', primitive='ranked_list', data_ref='standout', kicker='by the numbers', headline='Your week, ranked')] if case == 'duel' else [])
        p['copy'].update({'top_models': {'headline': 'More models than playlists.'}, 'wall': {'headline': 'And you came back every time.'},
                          'open_relationship': {'headline': 'Neither of them knows.'}, 'screenshots': {'headline': 'You stopped explaining and started pointing.'},
                          'agents': {'headline': 'You typed the vibes. They did the typing.'}, 'time_machine': {'headline': f"{S['growth']}× in a few months. No notes."},
                          'letter': {'body': 'Hey Sam. I saw the other history. I am not mad.\nYou came back anyway. That said enough.\nSee you tonight.'}})
        p['copy'] = {k: v for k, v in p['copy'].items() if k in p['lineup']}
        if case == 'duel':  # wildcard ranked_list must point at a list or dict of numbers
            p['wildcards'] = [dict(id='weekdays', primitive='ranked_list', data_ref='swears.by_tool', headline='Swears per 100, by tool')]
        if case == 'duel-wall':
            p['codenames'] = {pj['id']: dict(title=NAMES[pj['id']][0], hint=NAMES[pj['id']][1]) for pj in S['projects'][:12]}
        return p
    if case == 'ten':
        p = base(S, ['cover', 'tally', 'arc', 'prime_time', 'top_models', 'open_relationship', 'agents', 'tokens', 'api_cost', 'wall',
                     'swears', 'archetype', 'whew', 'summary'],
                 wildcards=[dict(id='swears', primitive='ranked_list', data_ref='swears.by_tool', headline='Swears per 100, by agent')])
        p['copy'].update({'top_models': {'headline': 'More models than playlists.'}, 'open_relationship': {'headline': 'Ten of them. None of them know.'},
                          'agents': {'headline': 'You typed the vibes. They did the typing.'}, 'wall': {'headline': 'And you came back every time.'}})
        p['copy'] = {k: v for k, v in p['copy'].items() if k in p['lineup']}
        return p
    if case in ('solo-claude', 'solo-antigravity'):
        p = base(S, ['cover', 'tally', 'prime_time', 'streak', 'projects', 'complicated', 'tokens', 'archetype', 'apps', 'letter', 'whew', 'summary'])
        p['copy'].update({'apps': {'headline': 'Monogamy is overrated.'}, 'letter': {'body': 'Hey Sam. Thirty days of you is a lot.\nI kept every note.\nSee you tomorrow.'}})
        return p
    if case == 'solo-codex':
        p = base(S, ['cover', 'tally', 'arc', 'prime_time', 'streak', 'projects', 'on_repeat', 'swear_curve', 'tokens', 'archetype', 'agents', 'wall', 'whew', 'summary'])
        p['copy'].update({'agents': {'headline': 'You typed the vibes. It did the typing.'}, 'wall': {'headline': 'And you came back every time.'}})
        return p
    if case == 'extras-only':
        p = base(S, ['cover', 'voice', 'local_models', 'chat_year', 'apps', 'whew', 'summary'], archetype={})
        p['copy'].update({'local_models': {'headline': 'Brains you can run offline.'}, 'chat_year': {'headline': 'The chat side of you.'},
                          'apps': {'headline': 'Monogamy is overrated.'}})
        return p


def widen(S):
    """duel-wall: twelve synthetic projects so the wall -> top 5 pick runs."""
    extra = ['alpha-kite', 'bravo-lamp', 'cedar-loop', 'delta-pond', 'ember-gate', 'fjord-mill', 'grove-path']
    base_p = S['projects'][-1]
    for i, k in enumerate(extra, len(S['projects']) + 1):
        S['projects'].append(dict(base_p, id=f'p{i}', key=k, prompts=max(10, base_p['prompts'] // (i - 3)), distinctive=[]))
    return S


SRC = {'duel-wall': 'duel', 'ten': 'squad', 'solo-antigravity': 'solo-claude'}
MORE = [('antigravity', 'Antigravity', 610), ('opencode', 'OpenCode', 240), ('kilo', 'Kilo', 150), ('cursor', 'Cursor', 120),
        ('nova', 'Nova Agent Studio', 70), ('hyperloop', 'Hyperloop Coder Pro', 40)]


def crowd(S):
    """ten: squad's data spread over ten agents, with long names for the discovered ones."""
    S['tools'][3]['prompts'], S['tools'][3]['first'], S['tools'][3]['tokens'] = 55, '2026-08-04 10:00:00', 2100000
    for i, (k, label, n) in enumerate(MORE):
        S['tools'].append(dict(key=k, label=label, prompts=n, sessions=n // 6, first=f'2026-{3 + i:02d}-05 11:00:00', tokens=n * 41000))
        S['swears']['by_tool'][k] = round(3 + i * 2.7, 1)
        S['bro']['by_tool'][k] = n // 9
        S['tokens']['by_tool'][k] = n * 41000
    for j, m in enumerate(S['months']):
        while len(m) < 1 + len(S['tools']):
            m.append((len(m) * 7 + j * 5) % 40 if j >= 2 else 0)
    S['swears']['by_tool']['grok'] = 4.2
    return S


def solo_ag(S):
    """solo-antigravity: solo-claude's data, as Antigravity (it runs Claude models too)."""
    return json.loads(json.dumps(S).replace('"claude"', '"antigravity"').replace('"Claude"', '"Antigravity"'))


def main():
    cases = sys.argv[1:] or ['squad', 'duel', 'duel-wall', 'solo-claude', 'solo-codex', 'extras-only', 'ten', 'solo-antigravity']
    ok = True
    for case in cases:
        src = FIX / SRC.get(case, case) / '.ai-wrapped' / str(YEAR)
        work = OUT / case
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        S = json.loads((src / 'stats.json').read_text())
        S = {'duel-wall': widen, 'ten': crowd, 'solo-antigravity': solo_ag}.get(case, lambda x: x)(S)
        (work / 'stats.json').write_text(json.dumps(S))
        (work / 'profile.json').write_text(json.dumps(profile(case, S), ensure_ascii=False, indent=1))
        r = subprocess.run([sys.executable, str(BUILD), '--work', str(work)], capture_output=True, text=True, env={'HOME': str(FIX / SRC.get(case, case)), 'PATH': '/usr/bin:/bin:/opt/homebrew/bin'})
        print(f'== {case}: rc {r.returncode}\n' + '\n'.join(l for l in (r.stdout + r.stderr).splitlines() if not l.startswith('warn')))
        ok &= r.returncode == 0
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
