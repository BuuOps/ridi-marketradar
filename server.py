import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

import report
import report_jobs
import report_store

ALLOWED_ORIGINS = (None, 'http://127.0.0.1:8000', 'http://localhost:8000')
GENERATOR = None          # set in main: creates and stores reports
ONTOLOGY_URL = ''         # set in main from ONTOLOGY_URL; empty = no ontology

def standard_language():
    """The one language of the stored standard reports."""
    lang = (os.getenv('REPORT_LANGUAGE') or '').strip()
    return lang if lang in report.LANGUAGES else 'English'

def report_mode():
    """'stored': a click shows the stored report. 'live': a click creates a new one."""
    return 'live' if (os.getenv('REPORT_MODE') or '').strip().lower() == 'live' else 'stored'

def report_config():
    return {**report.public_config(), 'language': standard_language(), 'mode': report_mode(),
            'prompt_version': report.prompt_version()}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def search_raw(q):
    """Raw Qdrant points (id, score, payload) from the Data Sources container."""
    req = Request(
        DATA_SOURCES_URL + '/api/search',
        data=json.dumps({'q': q}).encode(),
        headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
    )
    with build_opener(NoRedirect()).open(req, timeout=25) as response:
        return json.load(response).get('items', [])

def ontology_raw(code):
    """SPARQL JSON result of the ontology's query for one domain (read-only API of the ontology repo).
    The queries come from the ontology itself (/api/v1/examples, tag `domain`), so they are edited there."""
    headers = {'Accept': 'application/json', 'Content-Type': 'application/json'}
    if os.getenv('ONTOLOGY_API_KEY'):
        headers['X-API-Key'] = os.environ['ONTOLOGY_API_KEY']
    opener = build_opener(NoRedirect())
    with opener.open(Request(ONTOLOGY_URL + '/api/v1/examples?tag=domain', headers=headers), timeout=15) as r:
        examples = json.load(r)
    example = next((e for e in examples if code in (e.get('tags') or [])), None)
    if not example:
        return {}
    body = json.dumps({'query': example['query'], 'limit': 100, 'timeout_ms': 10000}).encode()
    with opener.open(Request(ONTOLOGY_URL + '/api/v1/query', data=body, headers=headers), timeout=25) as r:
        return json.load(r)

def search(q):
    points = search_raw(q)
    items = []
    for point in points:
        p = point.get('payload') or {}
        items.append({'title': str(p.get('title') or ''), 'source': str(p.get('source') or ''),
                      'url': str(p.get('source_url') or p.get('url') or ''),
                      'page': p.get('page') or p.get('pdf_page'), 'text': str(p.get('text') or '')[:360]})
    return items

class Handler(BaseHTTPRequestHandler):
    def send_data(self, status, mime, data):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, value):
        self.send_data(status, 'application/json', json.dumps(value).encode())

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ('/', '/index.html'):
            self.send_data(200, 'text/html; charset=utf-8', Path(__file__).with_name('index.html').read_bytes())
        elif path == '/api/health':
            self.send_json(200, {'status': 'ok'})
        elif path == '/api/report/config':
            self.send_json(200, report_config())
        elif path == '/api/reports' or path.startswith('/api/reports/'):
            self.get_reports(path)
        else:
            self.send_json(404, {'error': 'Not found'})

    def get_reports(self, path):
        language, version = standard_language(), report.prompt_version()
        try:
            if path == '/api/reports':
                return self.send_json(200, {'reports': GENERATOR.store.overview(language),
                                            'language': language, 'prompt_version': version})
            if path == '/api/reports/job':
                return self.send_json(200, GENERATOR.status())
            code = path[len('/api/reports/'):]
            if code not in {d['code'] for d in report.domains()}:
                return self.send_json(404, {'error': 'Unknown domain'})
            return self.send_json(200, {'report': GENERATOR.store.latest(code, language), 'prompt_version': version})
        except OSError as exc:
            self.log_error('Report storage failed: %s', type(exc).__name__)
            return self.send_json(500, {'error': 'Stored reports cannot be read'})

    def read_json(self, limit):
        """Checks origin, type and size of a POST. Returns the body, or None after an error answer."""
        if self.headers.get('Origin') not in ALLOWED_ORIGINS:
            self.send_json(403, {'error': 'Invalid origin'})
        elif self.headers.get_content_type() != 'application/json':
            self.send_json(415, {'error': 'Expected JSON'})
        else:
            try:
                n = int(self.headers.get('Content-Length', '0'))
                if not 0 < n <= limit:
                    raise ValueError
                body = json.loads(self.rfile.read(n))
                if not isinstance(body, dict):
                    raise ValueError
                return body
            except ValueError:
                self.send_json(400, {'error': 'Invalid request'})
        return None

    def do_POST(self):
        if self.path == '/api/report':
            return self.post_report()
        if self.path == '/api/reports/generate':
            return self.post_generate()
        if self.path != '/api/qdrant/search':
            return self.send_json(404, {'error': 'Not found'})
        if self.headers.get('Origin') not in ALLOWED_ORIGINS:
            return self.send_json(403, {'error': 'Invalid origin'})
        if self.headers.get_content_type() != 'application/json':
            return self.send_json(415, {'error': 'Expected JSON'})
        try:
            n = int(self.headers.get('Content-Length', '0'))
            if not 0 < n <= 8192:
                raise ValueError
            q = json.loads(self.rfile.read(n)).get('q')
            if not isinstance(q, str) or not 1 <= len(q.strip()) <= 500:
                raise ValueError
        except (ValueError, AttributeError):
            return self.send_json(400, {'error': 'Enter 1–500 characters'})
        try:
            items = search(q.strip())
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            self.log_error('Qdrant request failed: %s %s', type(exc).__name__, getattr(exc, 'code', ''))
            return self.send_json(502, {'error': 'Qdrant search unavailable'})
        self.send_json(200, {'items': items})

    def post_report(self):
        b = self.read_json(4096)
        if b is None:
            return
        try:
            cfg = report.public_config()
            req = {
                'domain': b.get('domain'),
                'focus': str(b.get('focus') or '').strip()[:300],
                'level': str(b.get('level') or '').strip(),
                'ontology': b.get('ontology') is not False,     # False: no ontology rows in the prompt
                'sources': b.get('sources') is not False,       # False: no collection records (no Qdrant search)
                'language': b.get('language') or standard_language(),
                'context': b.get('context') or 'qdrant',
                'mode': b.get('mode') or 'prompt',
                'author': str(b.get('author') or cfg['author']).strip()[:60] or cfg['author'],
                'version': cfg['version'],
                'top_k': int(b.get('top_k') or 10),
            }
            if req['domain'] not in {d['code'] for d in cfg['domains']}: raise ValueError
            if req['language'] not in report.LANGUAGES: raise ValueError
            if req['level'] and req['level'] not in report.LEVELS: raise ValueError
            if req['context'] not in ('qdrant', 'sample') or req['mode'] not in ('prompt', 'report'): raise ValueError
            if not 3 <= req['top_k'] <= 20: raise ValueError
        except (ValueError, TypeError, AttributeError):
            return self.send_json(400, {'error': 'Invalid request'})
        try:
            self.send_json(200, GENERATOR.create(req))
        except report.ReportError as exc:
            self.send_json(exc.status, {'error': exc.message})

    def post_generate(self):
        """Body: {"domains": "all"} or {"domains": ["T1", "L"]}. Starts the background job."""
        b = self.read_json(4096)
        if b is None:
            return
        known = [d['code'] for d in report.domains()]
        wanted = b.get('domains')
        if wanted == 'all':
            wanted = known
        if not isinstance(wanted, list) or not wanted or not all(isinstance(c, str) and c in known for c in wanted):
            return self.send_json(400, {'error': 'Invalid domains'})
        try:
            self.send_json(202, GENERATOR.start(list(dict.fromkeys(wanted))))
        except report.ReportError as exc:
            self.send_json(exc.status, {'error': exc.message})

if __name__ == '__main__':
    DATA_SOURCES_URL = os.environ.get('DATA_SOURCES_URL', 'http://127.0.0.1:8001').strip().rstrip('/')
    parsed = urlsplit(DATA_SOURCES_URL)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise SystemExit('DATA_SOURCES_URL must be a valid HTTP or HTTPS URL.')
    host = os.getenv('HOST', '0.0.0.0')
    port = int(os.getenv('PORT', '8000'))
    reports_dir = os.getenv('REPORTS_DIR') or str(Path(__file__).resolve().parent / 'data' / 'reports')
    ONTOLOGY_URL = (os.environ.get('ONTOLOGY_URL') or '').strip().rstrip('/')
    if ONTOLOGY_URL and (urlsplit(ONTOLOGY_URL).scheme not in ('http', 'https') or not urlsplit(ONTOLOGY_URL).hostname):
        raise SystemExit('ONTOLOGY_URL must be a valid HTTP or HTTPS URL (or empty).')
    GENERATOR = report_jobs.Generator(report_store.FileReportStore(reports_dir), search_raw, standard_language(),
                                      ontology_raw if ONTOLOGY_URL else None)
    print(f'MarktRadar listening on http://{host}:{port}; Data Sources: {DATA_SOURCES_URL}; reports: {reports_dir}; ontology: {ONTOLOGY_URL or "off"}', flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()
