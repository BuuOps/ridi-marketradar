"""Generation of reports: one at once (click) or several in the background (in advance).

Connects report.py (creates a report) with a report store (keeps it). Display lives in index.html.
"""
import threading
import time
from datetime import datetime, timezone

import report

BUSY_WAIT = 5            # seconds between tries while another report is being written
BUSY_TRIES = 200


def _now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def kind_of(req, truncated, standard_language):
    if truncated:
        return 'incomplete'
    if req['context'] != 'qdrant':
        return 'test'
    # a focus, an expected level, or the ontology / the collection records switched off: an additional report
    if req['focus'] or req.get('level') or req.get('sources') is False or req.get('ontology') is False:
        return 'focus'
    if req['language'] != standard_language:
        return 'language'
    return 'standard'


class Generator:
    def __init__(self, store, search_raw, standard_language, ontology_raw=None):
        self.store, self.search_raw, self.language = store, search_raw, standard_language
        self.ontology_raw = ontology_raw      # None: no ontology configured
        self._guard = threading.Lock()
        self._job = {'running': False, 'total': 0, 'done': 0, 'current': None, 'results': [],
                     'started': None, 'finished': None}

    def create(self, req):
        """Runs report.run and stores a finished report. Prompt-only requests are not stored."""
        res = report.run(req, self.search_raw, self.ontology_raw)
        res['saved'], res['save_error'] = None, None
        if req['mode'] != 'report':
            return res
        if not (res['report'] or '').strip():
            raise report.ReportError(502, 'The LLM returned an empty answer')
        records = res['context']['records']
        meta = {
            'domain': req['domain'], 'domain_name': report.domain_by_code(req['domain'])['name'],
            'kind': kind_of(req, res['truncated'], self.language), 'language': req['language'],
            'prompt_version': res['prompt_version'], 'report_version': req['version'], 'model': res['model'],
            'context_source': res['context']['source'], 'focus': req['focus'], 'level': req.get('level') or '',
            'truncated': res['truncated'],
            'record_count': res['context']['count'],
            'ontology_rows': res['ontology']['count'],
            # which optional sources were asked for (false: switched off in the dialog)
            'sources_requested': req.get('sources', True), 'ontology_requested': req.get('ontology', True),
            # all records that were sent to the LLM (the report text says which of them it used)
            'chunk_ids': [r['chunk_id'] for r in records if r.get('chunk_id')],
            # the records that the focus queries found (all of them, including those that were also found by the domain queries)
            'focus_chunk_ids': [r['chunk_id'] for r in records if r.get('chunk_id') and 'focus' in r.get('via', [])],
            'point_ids': [r['id'] for r in records],
        }
        try:
            res['saved'] = self.store.save(meta, res['report'])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            res['save_error'] = f'Report could not be saved ({type(exc).__name__})'
        return res

    def status(self):
        with self._guard:
            return {**self._job, 'results': list(self._job['results'])}

    def start(self, codes):
        """Starts the background job: standard reports (Qdrant, no focus) for the given domains."""
        if not report.llm_config()['configured']:
            raise report.ReportError(503, 'No LLM configured (set ANTHROPIC_API_KEY or LLM_PROVIDER=ollama)')
        with self._guard:
            if self._job['running']:
                raise report.ReportError(409, 'Reports are already being generated')
            self._job = {'running': True, 'total': len(codes), 'done': 0, 'current': codes[0], 'results': [],
                         'started': _now(), 'finished': None}
        threading.Thread(target=self._work, args=(codes,), daemon=True).start()
        return self.status()

    def _one(self, code):
        cfg = report.public_config()
        req = {'domain': code, 'focus': '', 'level': '', 'language': self.language, 'context': 'qdrant', 'mode': 'report',
               'ontology': True, 'sources': True,
               'author': cfg['author'], 'version': cfg['version'], 'top_k': 10}
        for _ in range(BUSY_TRIES):
            try:
                return self.create(req)
            except report.ReportError as exc:
                if exc.status != 429:
                    raise
                time.sleep(BUSY_WAIT)
        raise report.ReportError(429, 'Timed out while waiting for another report')

    def _work(self, codes):
        try:
            for code in codes:
                with self._guard:
                    self._job['current'] = code
                row = {'domain': code, 'ok': False, 'kind': None, 'records': None, 'error': None}
                try:
                    res = self._one(code)
                    row['records'] = res['context']['count']
                    if res['save_error']:
                        row['error'] = res['save_error']
                    else:
                        row['kind'] = res['saved']['kind']
                        row['ok'] = row['kind'] == 'standard'
                        if not row['ok']:
                            row['error'] = 'Answer was cut off (raise LLM_MAX_TOKENS). The previous report stays.'
                except report.ReportError as exc:
                    row['error'] = exc.message
                except Exception as exc:        # one broken domain must not stop the others
                    row['error'] = f'Unexpected error ({type(exc).__name__})'
                print(f"Report {code}: {'saved' if row['ok'] else 'failed: ' + row['error']}", flush=True)
                with self._guard:
                    self._job['results'].append(row)
                    self._job['done'] += 1
        finally:
            with self._guard:
                self._job.update(running=False, current=None, finished=_now())
