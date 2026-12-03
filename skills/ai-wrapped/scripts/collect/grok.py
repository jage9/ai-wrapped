#!/usr/bin/env python3
"""xAI Grok Build -> rows/grok.json. Session level, from the documented summary.json only.

Source: $GROK_HOME/sessions or ~/.grok/sessions/<url-encoded cwd>/<session id>/summary.json
  fields used: info.cwd (or the group's .cwd file / folder name), created_at, updated_at, current_model_id,
  num_messages, num_chat_messages, parent_session_id (a sub-agent session).
Prompt text lives in updates.jsonl / chat_history.jsonl, whose record format is not documented: this collector does
not read them. To add prompt-level stats, probe one updates.jsonl with probe.py and extend scan() (see sources.md).
Never opened: anything else under ~/.grok (config, MCP OAuth tokens).
"""
import glob
import json
import os
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import HOME, bump, cli, empty_source, log, parse_ts, project_key, read_text, save, window  # noqa: E402


def root():
    return Path(os.environ.get('GROK_HOME') or HOME / '.grok') / 'sessions'


def main():
    a = cli()
    start, end = window(a.year)
    src = empty_source('grok', 'Grok Build')
    R = root()
    if not R.is_dir():
        save(a.work, 'grok', src)
        log('grok: not found')
        return
    msgs = 0
    for f in glob.glob(str(R / '*' / '*' / 'summary.json')):
        if os.path.getmtime(f) < start:
            continue
        try:
            j = json.load(read_text(f))
        except (OSError, ValueError):
            continue
        if not isinstance(j, dict):
            continue
        ts = parse_ts(j.get('created_at'))
        if ts is None or not (start <= ts < end):
            continue
        group = Path(f).parent.parent
        info = j.get('info') if isinstance(j.get('info'), dict) else {}
        cwd = info.get('cwd') or info.get('working_directory')
        if not cwd and (group / '.cwd').exists():
            cwd = read_text(group / '.cwd').read().strip()
        cwd = cwd or urllib.parse.unquote(group.name)
        sub = bool(j.get('parent_session_id'))
        upd = parse_ts(j.get('updated_at')) or ts
        n = int(j.get('num_messages') or 0)
        src['sessions'].append(dict(s=info.get('session_id') or Path(f).parent.name, proj=project_key(cwd), start=ts, end=upd,
                                    active=None, sub=int(sub), turns=n))
        if sub:
            bump(src['events'], 'subagent_sessions')
        else:
            msgs += n
        model = j.get('current_model_id')
        if model:
            bump(src['extra'].setdefault('models', {}), model)
    src['extra']['messages'] = msgs
    if src['sessions']:
        src['notes'].append('Grok Build: session counts and models only (prompt text format undocumented).')
    src['found'] = bool(src['sessions'])
    p = save(a.work, 'grok', src)
    log(f'grok: {len(src["sessions"])} sessions -> {p}')


if __name__ == '__main__':
    main()
