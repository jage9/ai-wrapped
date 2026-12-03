#!/usr/bin/env python3
"""Check that every eval case folder loads the way skill-creator's schemas.md ("Test cases") describes.

    python3 dev/check_evals.py [skills/ai-wrapped/evals]

Stdlib only (no PyYAML): it parses the small YAML subset the cases use. Prints one line per case, exit 1 on a problem.
Also checks that scaffold.sh asks dev/eval_scaffold.py for a fixture and flags it knows, and that no grader sets a
card-count floor (the owner's rule: no count target; only more than 25 is wrong).
"""
import re
import sys
from pathlib import Path

EVALS = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / 'skills' / 'ai-wrapped' / 'evals'
PROMPT_KEYS = {'tags', 'max_turns', 'timeout_seconds', 'allowed_tools'}
RESERVED = {'results', 'mocks', 'node_modules', 'files', 'true', 'false', 'null'}
sys.path.insert(0, str(Path(__file__).resolve().parent))
from eval_scaffold import FIXTURES, FLAGS  # noqa: E402
COUNT_FLOOR = re.compile(r'(?i)\b(at least|minimum of|no fewer than)\s+\d+\s+cards|\b\d+\s*(to|-)\s*\d+\s+cards|\b\d+\s+or more cards')


def front(text):
    """('key: value' dict, body) for a file that opens with a --- block; None if it doesn't."""
    m = re.match(r'---\n(.*?)\n---\n(.*)', text, re.S)
    if not m:
        return None, text
    d = {}
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(':')
        if not sep or not re.fullmatch(r'[a-z_]+', k):
            d.setdefault('__bad__', []).append(line)
            continue
        d[k] = v.strip()
    return d, m.group(2).strip()


def case_yaml(text):
    """Top-level keys, the block scalar under expected_outcome, and context.* keys."""
    top, ctx, cur, block = {}, {}, None, []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            if cur == 'expected_outcome':
                block.append('')
            continue
        if line.startswith('  ') and cur == 'expected_outcome':
            block.append(line[2:]); continue
        if line.startswith('  ') and cur == 'context':
            k, _, v = line.strip().partition(':'); ctx[k] = v.strip(); continue
        k, _, v = line.partition(':')
        cur = k
        top[k] = v.strip()
    top['expected_outcome_text'] = '\n'.join(block).strip()
    return top, ctx


def check_case(d):
    errs = []
    if not re.fullmatch(r'[a-z][a-z0-9-]*', d.name) or d.name in RESERVED:
        errs.append('bad case name')
    p = d / 'prompt.md'
    if not p.is_file():
        return ['no prompt.md']
    s, body = front(p.read_text())
    if s is None:
        errs.append('prompt.md: no settings block')
    else:
        extra = set(s) - PROMPT_KEYS
        if extra:
            errs.append(f'prompt.md: unexpected settings {sorted(extra)}')
        for k in ('max_turns', 'timeout_seconds'):
            if k in s and not s[k].isdigit():
                errs.append(f'prompt.md: {k} not an integer')
        for k in ('tags', 'allowed_tools'):
            if k in s and not re.fullmatch(r'\[[^\]]*\]', s[k]):
                errs.append(f'prompt.md: {k} not a [list]')
    if not body:
        errs.append('prompt.md: empty prompt')
    c = d / 'case.yaml'
    if not c.is_file():
        return errs + ['no case.yaml']
    top, ctx = case_yaml(c.read_text())
    if top.get('schema_version') != '"1.1"':
        errs.append(f'case.yaml: schema_version must be "1.1" (quoted), got {top.get("schema_version")}')
    if top.get('name') != d.name:
        errs.append(f'case.yaml: name {top.get("name")!r} != folder {d.name!r}')
    if top.get('expected_outcome') != '|' or not top['expected_outcome_text']:
        errs.append('case.yaml: expected_outcome must be a non-empty | block')
    unknown = set(top) - {'schema_version', 'name', 'expected_outcome', 'expected_outcome_text', 'context'}
    if unknown:
        errs.append(f'case.yaml: unknown keys {sorted(unknown)}')
    if set(ctx) - {'scaffold_script', 'history_file', 'add_dirs'}:
        errs.append(f'case.yaml: unknown context keys {sorted(set(ctx) - {"scaffold_script", "history_file", "add_dirs"})}')
    if 'scaffold_script' in ctx:
        sc = d / ctx['scaffold_script']
        if not sc.is_file():
            errs.append(f'case.yaml: scaffold {sc.name} missing')
        elif not sc.stat().st_mode & 0o111:
            errs.append(f'{sc.name} not executable')
        else:
            m = re.search(r'^exec .*eval_scaffold\.py"?\s+(.*)$', sc.read_text(), re.M)
            args = m.group(1).split() if m else []
            if m and (not args or args[0] not in FIXTURES):
                errs.append(f'{sc.name}: unknown fixture {args[:1]}')
            bad = [x for x in args[1:] if x not in FLAGS]
            if bad:
                errs.append(f'{sc.name}: unknown eval_scaffold flags {bad}')
    g = sorted((d / 'graders').glob('*.md')) if (d / 'graders').is_dir() else []
    if not g:
        errs.append('no graders')
    for f in g:
        if not re.fullmatch(r'\d\d-[a-z0-9-]+\.md', f.name):
            errs.append(f'grader name {f.name}')
        h, stmt = front(f.read_text())
        if h != {'type': 'llm', 'focus': 'trace', 'weight': '1'}:
            errs.append(f'{f.name}: header {h}')
        if not stmt or '\n' in stmt:
            errs.append(f'{f.name}: body must be one statement on one line')
        if re.match(r'(?i)if\b', stmt or ''):
            errs.append(f'{f.name}: conditional grader')
        if re.search(r'review\.md|questions\.md', stmt or ''):
            errs.append(f'{f.name}: names a harness-only file')
        if COUNT_FLOOR.search(stmt or ''):
            errs.append(f'{f.name}: sets a card-count floor (no count target; only more than 25 is wrong)')
    return errs


def main():
    bad = 0
    cases = sorted(x for x in EVALS.iterdir() if x.is_dir() and x.name not in RESERVED)
    for d in cases:
        errs = check_case(d)
        n = len(list((d / 'graders').glob('*.md'))) if (d / 'graders').is_dir() else 0
        print(f"{'ok ' if not errs else 'BAD'} {d.name:28} {n} graders" + ''.join(f'\n    - {e}' for e in errs))
        bad += bool(errs)
    print(f'{len(cases)} cases, {bad} with problems')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
