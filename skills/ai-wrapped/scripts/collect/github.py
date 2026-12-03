#!/usr/bin/env python3
"""GitHub contributions -> rows/github.json. NETWORK: runs `gh api graphql` only when called with --yes
(the user agreed). Uses the user's existing gh login; never reads or prints the token.

Output: contribution calendar (daily counts), totals (commits, PRs, issues, reviews), restricted (private) count.
"""
import argparse
import datetime
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import empty_source, log, save  # noqa: E402

Q = '''query($from: DateTime!, $to: DateTime!) { viewer { contributionsCollection(from: $from, to: $to) {
  totalCommitContributions totalPullRequestContributions totalIssueContributions totalPullRequestReviewContributions
  restrictedContributionsCount
  contributionCalendar { totalContributions weeks { contributionDays { date contributionCount } } } } } }'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', required=True)
    ap.add_argument('--year', type=int, default=datetime.date.today().year)
    ap.add_argument('--yes', action='store_true', help='the user agreed to one GitHub API call')
    a = ap.parse_args()
    src = empty_source('github', 'GitHub')
    if not a.yes:
        log('github: skipped (needs --yes after the user agrees)')
        save(a.work, 'github', src)
        return
    gh = shutil.which('gh')  # gh.exe on Windows
    if not gh:
        src['notes'].append('gh is not installed; GitHub card skipped')
        save(a.work, 'github', src)
        log('github: gh not installed')
        return
    st = subprocess.run([gh, 'auth', 'status'], capture_output=True, text=True, encoding='utf-8', errors='replace')
    if st.returncode != 0:
        src['notes'].append('gh is not logged in; GitHub card skipped')
        save(a.work, 'github', src)
        log('github: gh not logged in')
        return
    to = min(datetime.datetime(a.year, 12, 31, 23, 59, 59), datetime.datetime.utcnow())
    r = subprocess.run([gh, 'api', 'graphql', '-f', f'query={Q}', '-f', f'from={a.year}-01-01T00:00:00Z', '-f', f'to={to:%Y-%m-%dT%H:%M:%SZ}'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    try:
        c = json.loads(r.stdout)['data']['viewer']['contributionsCollection']
    except (ValueError, KeyError, TypeError):
        src['notes'].append('GitHub API call failed; card skipped')
        save(a.work, 'github', src)
        log('github: API call failed')
        return
    days = [d for w in c['contributionCalendar']['weeks'] for d in w['contributionDays']]
    src['extra']['github'] = dict(total=c['contributionCalendar']['totalContributions'], commits=c['totalCommitContributions'],
                                  prs=c['totalPullRequestContributions'], issues=c['totalIssueContributions'],
                                  reviews=c['totalPullRequestReviewContributions'], private=c['restrictedContributionsCount'],
                                  days=[[d['date'], d['contributionCount']] for d in days if d['date'].startswith(str(a.year))])
    src['found'] = True
    p = save(a.work, 'github', src)
    log(f'github: {src["extra"]["github"]["total"]} contributions -> {p}')


if __name__ == '__main__':
    main()
