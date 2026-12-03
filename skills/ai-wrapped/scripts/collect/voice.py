#!/usr/bin/env python3
"""Voice dictation -> rows/voice.json. Numbers only: durations, word counts, app names. Never transcript text.

- superwhisper: database/superwhisper.sqlite recording_stat_lines (wordCount, duration ms, appName, datetime), else
  recording (rawWordCount, duration, modelName), else recordings/*/meta.json durations.
- Wispr Flow: flow.sqlite History (numWords, duration s, app, timestamp). Its other columns hold transcripts,
  audio and screenshots: they are never selected.
- MacWhisper / VoiceInk: presence only (schema undocumented).
- Codex dictation is counted by the Codex collector.
"""
import datetime
import glob
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import HOME, cli, columns, empty_source, log, parse_ts, read_text, ro, save, window  # noqa: E402

APPSUP = HOME / 'Library' / 'Application Support'


def sw_paths():
    out = [APPSUP / 'superwhisper' / 'database' / 'superwhisper.sqlite']
    if sys.platform.startswith('win'):
        out.append(Path(os.environ.get('LOCALAPPDATA', '')) / 'com.superwhisper.app' / 'database' / 'superwhisper.sqlite')
    return [p for p in out if p.exists()]


def collect_rows(start, end):
    """-> list of (app_source, ts, words, seconds, target_app)"""
    rows, found = [], []
    for db in sw_paths():
        con = ro(db)
        tabs = [t for (t,) in con.execute("select name from sqlite_master where type='table'")]
        if 'recording_stat_lines' in tabs:
            q = 'select datetime, wordCount, duration, appName from recording_stat_lines'
        elif 'recording' in tabs:
            q = 'select datetime, rawWordCount, duration, null from recording'
        else:
            continue
        found.append('superwhisper')
        for d, w, du, app in con.execute(q):
            ts = parse_ts(d)
            if ts and start <= ts < end:
                rows.append(('superwhisper', ts, int(w or 0), (du or 0) / 1000, app))
    if 'superwhisper' not in found:
        for base in (HOME / 'superwhisper', HOME / 'Documents' / 'superwhisper'):
            for f in glob.glob(str(base / 'recordings' / '*' / 'meta.json')):
                try:
                    j = json.load(read_text(f))
                except (OSError, ValueError):
                    continue
                ts = parse_ts(j.get('datetime')) or os.path.getmtime(f)
                if start <= ts < end:
                    found.append('superwhisper')
                    rows.append(('superwhisper', ts, len(str(j.get('result') or '').split()), (j.get('duration') or 0) / 1000, None))
    wf = APPSUP / 'Wispr Flow' / 'flow.sqlite'
    if sys.platform.startswith('win'):
        wf = Path(os.environ.get('APPDATA', '')) / 'Wispr Flow' / 'flow.sqlite'
    if wf.exists():
        con = ro(wf)
        cols = columns(con, 'History')
        if {'timestamp', 'numWords'} <= set(cols):
            found.append('wispr')
            dur = 'duration' if 'duration' in cols else 'null'
            app = 'app' if 'app' in cols else 'null'
            for t, w, du, a in con.execute(f'select timestamp, numWords, {dur}, {app} from History'):
                ts = parse_ts(t)
                if ts and start <= ts < end:
                    rows.append(('wispr', ts, int(w or 0), float(du or 0), a))
    return rows, sorted({r[0] for r in rows})


def main():
    a = cli()
    start, end = window(a.year)
    src = empty_source('voice', 'Voice dictation')
    rows, found = collect_rows(start, end)
    present = [n for n, p in (('MacWhisper', APPSUP / 'MacWhisper'), ('VoiceInk', APPSUP / 'com.prakashjoshipax.VoiceInk')) if p.exists()]
    if rows:
        days = {}
        months, hours, apps = {}, [0] * 24, {}
        for s, ts, w, sec, app in rows:
            d = datetime.datetime.fromtimestamp(ts)
            days[d.date().isoformat()] = days.get(d.date().isoformat(), 0) + w
            months[d.strftime('%Y-%m')] = months.get(d.strftime('%Y-%m'), 0) + w
            hours[d.hour] += w
            if app:
                apps[app] = apps.get(app, 0) + w
        secs = sum(r[3] for r in rows)
        words = sum(r[2] for r in rows)
        timed = [r for r in rows if r[3] > 2]
        wpm = round(sum(r[2] for r in timed) / (sum(r[3] for r in timed) / 60)) if timed else None
        ds = sorted(days)
        best = cur = 0
        prev = None
        for x in ds:
            dd = datetime.date.fromisoformat(x)
            cur = cur + 1 if prev and (dd - prev).days == 1 else 1
            best = max(best, cur); prev = dd
        src['extra']['voice'] = dict(apps=found, dictations=len(rows), words=words, hours=round(secs / 3600, 1), wpm=wpm,
                                     first=ds[0], last=ds[-1], days=len(ds), streak=best, by_month=dict(sorted(months.items())),
                                     by_hour=hours, daily=[days[x] for x in ds], daily_from=ds[0],
                                     top_apps=sorted(apps.items(), key=lambda x: -x[1])[:8],
                                     by_source={s: sum(r[2] for r in rows if r[0] == s) for s in found})
    if present:
        src['extra']['installed_only'] = present
    src['found'] = bool(rows)
    p = save(a.work, 'voice', src)
    log(f'voice: {len(rows)} dictations from {found or "nothing"} -> {p}')


if __name__ == '__main__':
    main()
