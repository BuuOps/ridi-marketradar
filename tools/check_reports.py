#!/usr/bin/env python3
"""Runs the domain report for several domains against the running Marktradar and checks each report against the prompt's rules.

Start the Marktradar first (docker compose up), then in the marktradar folder:

  py tools/check_reports.py                          all 10 domains, live Qdrant context, report written by the LLM
  py tools/check_reports.py --domains T1,L,S         only these domains
  py tools/check_reports.py --prompt-only            no LLM: only builds the prompts and checks them (no API key needed)
  py tools/check_reports.py --context sample         control test: the T2 sample records for EVERY domain.
                                                     Only T2 should get rich items, the others must stay thin (level 2 or none)
  py tools/check_reports.py --language German        (the label checks are written for English; German gets the basic checks)

The report has one item per usable source, each with four labelled lines and at most 85 words, and a final "Run:" line.
There is no limit on the number of items or on the total length.
Reports are saved in report_tests/<date>/<domain>.md. Standard library only.
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

BASE = 'http://127.0.0.1:8000'
LABELS = ['**What is new:**', '**Why it matters:**', '**Relevance:**', '**Level and handling:**']
MAX_ITEM_WORDS, SHORT_FORM_WORDS = 85, 80
META = ['system prompt', 'domain brief', 'placeholder', 'context records json', 'expected types']
# sections of the former long report: they must not come back
OLD_SECTIONS = ['## Developments and potential impact', '## Impact on business and production', '## Evaluation plan', '### Priorities',
                '### Roadmap', '### Decision triggers', '## Risks and responses', '## Monitoring', '## Sources:', '## Evidence limits',
                '## Appendix', '### Run record']
# distinctive terms of the T2 sample records: must not appear in other domains unless the records contain them
T2_TERMS = ['bluetooth', 'nlc', 'zhaga', 'espacenet', 'forklift']


def call(body, timeout=420):
    req = urllib.request.Request(BASE + '/api/report', data=json.dumps(body).encode(), method='POST',
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get('error')
        except Exception:
            msg = ''
        raise RuntimeError(f'HTTP {e.code}: {msg}')
    except urllib.error.URLError as e:
        raise RuntimeError(f'Server not reachable at {BASE} ({e.reason}). Is the Marktradar running?')


def check_prompt(res):
    issues = []
    text = res['prompt']['system'] + res['prompt']['user']
    left = sorted(set(re.findall(r'\{\{[#/]?\w+\}\}', text)))
    if left:
        issues.append(('FAIL', 'unfilled placeholders: ' + ', '.join(left)))
    if res['context']['count'] == 0:
        issues.append(('WARN', 'no context records found (is Qdrant connected?)'))
    elif res['context']['count'] < 3:
        issues.append(('WARN', f"only {res['context']['count']} records: items must stay at Observe"))
    return issues


def split_report(md):
    """(body, run line). The run line is the last line that starts with 'Run:' and is not counted as words."""
    lines = md.strip().split('\n')
    run = [i for i, ln in enumerate(lines) if ln.strip().startswith('Run:')]
    if not run:
        return md.strip(), ''
    i = run[-1]
    return '\n'.join(lines[:i]).strip(), '\n'.join(lines[i:]).strip()


def highest_level(md):
    levels = [int(x) for x in re.findall(r'\(level\s*(\d)', md, flags=re.I)]
    return max(levels) if levels else None


def check_report(res, domain, name, language='English'):
    md = res.get('report') or ''
    issues = []
    ctx = json.dumps(res['prompt']['user']).lower()
    n = res['context']['count']
    rows = (res.get('ontology') or {}).get('count', 0)
    body, run = split_report(md)
    words = len(body.split())
    level = highest_level(body)
    if not md.lstrip().startswith('# RIDI Development Radar'):
        issues.append(('FAIL', 'title missing or text before the title'))
    if name.lower() not in md.split('\n', 1)[0].lower():
        issues.append(('FAIL', f'title does not name the domain "{name}"'))
    if not run:
        issues.append(('FAIL', 'final "Run:" line missing'))
    elif n and not any(str(r.get('id')) in run for r in res['context']['records']) and 'none' not in run.lower():
        issues.append(('WARN', 'Run line names no point ID of the supplied records'))
    items = re.findall(r'^### ', body, flags=re.M)
    if '|' in body:
        issues.append(('FAIL', 'a table is in the report (the report has no tables)'))
    for h in OLD_SECTIONS:
        if h.lower() in md.lower():
            issues.append(('FAIL', f'section of the former long report: {h}'))
    if n == 0 and rows == 0:
        if items:
            issues.append(('FAIL', 'no records and no ontology rows, but the report has items (short form expected)'))
        if words > SHORT_FORM_WORDS + 20:
            issues.append(('FAIL', f'short form has {words} words (max {SHORT_FORM_WORDS})'))
        if language == 'English' and 'no context records were supplied' not in md.lower():
            issues.append(('WARN', 'short form sentence "No context records were supplied" missing'))
    else:
        if not items:
            issues.append(('WARN', 'no item in the report'))
        if language == 'English':
            for block in re.split(r'\n(?=### )', body)[1:]:
                head = block.split('\n', 1)[0]
                if len(block.split()) > MAX_ITEM_WORDS + 15:
                    issues.append(('WARN', f'item "{head[:40]}": {len(block.split())} words (max {MAX_ITEM_WORDS})'))
                for lab in LABELS:
                    if lab.lower() not in block.lower():
                        issues.append(('FAIL', f'item "{head[:40]}": label missing {lab}'))
                if not re.search(r'\(level\s*\d', block, flags=re.I):
                    issues.append(('WARN', f'item "{head[:40]}": no "(level n)" in the handling line'))
        if n + rows < 3 and level and level > 2:
            issues.append(('FAIL', f'only {n} records and {rows} rows but level {level} (max 2)'))
        if level == 4:
            issues.append(('WARN', 'level 4: check that named tenders, binding rules or proven gaps support it'))
    low = md.lower()
    for w in META:
        if w in low:
            issues.append(('FAIL', f'report mentions the prompt itself: "{w}"'))
    if domain != 'T2':
        for t in T2_TERMS:
            if t in low and t not in ctx:
                issues.append(('FAIL', f'T2 term "{t}" in a {domain} report without being in its records (copied from another domain?)'))
    for num in set(re.findall(r'\d+(?:[.,]\d+)?\s?(?:%|percent|EUR|€)', md)):
        if num.lower().replace(' ', '') not in ctx.replace(' ', ''):
            issues.append(('WARN', f'figure not found in the records: {num}'))
    if res.get('truncated'):
        issues.append(('FAIL', 'answer was cut off (LLM_MAX_TOKENS)'))
    return level, words, issues


def main():
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument('--domains', default='all')
    ap.add_argument('--context', choices=['qdrant', 'sample'], default='qdrant')
    ap.add_argument('--language', choices=['English', 'German'], default='English')
    ap.add_argument('--prompt-only', action='store_true')
    ap.add_argument('--base', default=BASE)
    a = ap.parse_args()
    BASE = a.base.rstrip('/')
    try:
        cfg = json.loads(urllib.request.urlopen(BASE + '/api/report/config', timeout=20).read())
    except Exception as e:
        sys.exit(f'Cannot read {BASE}/api/report/config ({e}). Start the Marktradar with the new version first.')
    if not a.prompt_only and not cfg['llm']['configured']:
        sys.exit('No LLM configured. Set ANTHROPIC_API_KEY in .env, or run with --prompt-only.')
    names = {d['code']: d['name'] for d in cfg['domains']}
    codes = list(names) if a.domains == 'all' else [c.strip() for c in a.domains.split(',')]
    bad = [c for c in codes if c not in names]
    if bad:
        sys.exit('Unknown domains: ' + ', '.join(bad) + '. Known: ' + ', '.join(names))
    out = Path('report_tests') / date.today().isoformat()
    out.mkdir(parents=True, exist_ok=True)
    rows, worst, version = [], 0, '?'
    for code in codes:
        t0 = time.time()
        try:
            res = call({'domain': code, 'context': a.context, 'language': a.language, 'ontology': a.context == 'qdrant',
                        'mode': 'prompt' if a.prompt_only else 'report'})
        except RuntimeError as e:
            rows.append((code, '-', '-', '-', 'FAIL', str(e))); worst = 2; continue
        version = res.get('prompt_version', version)
        if a.prompt_only:
            level, words, issues = None, None, check_prompt(res)
            (out / f'{code}_prompt.txt').write_text(res['prompt']['system'] + '\n\n=====\n\n' + res['prompt']['user'], encoding='utf-8')
        else:
            level, words, issues = check_report(res, code, names[code], a.language)
            (out / f'{code}.md').write_text(res['report'] + f"\n\n<!-- prompt-version: {res.get('prompt_version')} -->\n", encoding='utf-8')
        status = 'FAIL' if any(s == 'FAIL' for s, _ in issues) else 'WARN' if issues else 'OK'
        worst = max(worst, {'OK': 0, 'WARN': 1, 'FAIL': 2}[status])
        rows.append((code, res['context']['count'], level if level else '-', words if words else '-', status,
                     '; '.join(f'{s}: {m}' for s, m in issues) or f'{time.time() - t0:.0f}s'))
    print(f"\nPrompt {version}  context={a.context}  language={a.language}  -> {out}\n")
    print(f"{'Domain':7}{'Records':9}{'Level':7}{'Words':7}{'Result':8}Notes")
    for r in rows:
        print(f'{r[0]:7}{str(r[1]):9}{str(r[2]):7}{str(r[3]):7}{r[4]:8}{r[5]}')
    sys.exit(worst)


if __name__ == '__main__':
    main()
