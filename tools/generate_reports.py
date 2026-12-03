#!/usr/bin/env python3
"""Creates the standard reports in advance. The running Marktradar writes and stores them, so the API key stays there.

Start the Marktradar first (docker compose up), then in the marktradar folder:

  py tools/generate_reports.py                    all domains
  py tools/generate_reports.py --domains T1,L     only these domains

Exit code 0: every report was saved. 1: at least one failed (its previous report stays). 2: nothing could be started.
Standard library only.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request


def call(base, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get('error')
        except Exception:
            msg = ''
        raise RuntimeError(f'HTTP {e.code}: {msg}')
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(f'Server not reachable at {base} ({getattr(e, "reason", e)}). Is the Marktradar running?')


def stop(message):
    print(message, file=sys.stderr)
    sys.exit(2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--domains', default='all')
    ap.add_argument('--base', default='http://127.0.0.1:8000')
    a = ap.parse_args()
    base = a.base.rstrip('/')
    domains = 'all' if a.domains == 'all' else [c.strip() for c in a.domains.split(',') if c.strip()]
    try:
        job = call(base, '/api/reports/generate', {'domains': domains})
    except RuntimeError as e:
        stop(str(e))
    started, shown, errors = job['started'], 0, 0
    print(f"Generating {job['total']} report(s) ...", flush=True)
    while True:
        for row in job['results'][shown:]:
            text = 'saved' if row['ok'] else 'FAILED: ' + str(row['error'])
            records = '-' if row['records'] is None else row['records']
            print(f"  {row['domain']:4} records: {records!s:4} {text}", flush=True)
        shown = len(job['results'])
        if not job['running']:
            break
        time.sleep(3)
        try:
            job = call(base, '/api/reports/job')
            errors = 0
        except RuntimeError as e:
            errors += 1
            if errors >= 5:
                stop(str(e))
            continue
        if job['started'] != started:
            stop('The server was restarted or another run has begun. Check the result in the radar.')
    failed = sum(not r['ok'] for r in job['results'])
    print(f"Done: {len(job['results']) - failed} saved, {failed} failed.")
    sys.exit(1 if failed or shown < job['total'] else 0)


if __name__ == '__main__':
    main()
