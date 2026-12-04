"""Domain report: builds the prompt (prompts/*), fetches context from Data Sources, optionally calls an LLM.

Standard library only, like server.py. Used by server.py routes /api/report and /api/report/config.
"""
import hashlib
import json
import os
import threading
import time
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
PROMPTS = HERE / 'prompts'
LANGUAGES = ('English', 'German')
LEVELS = ('Not rated', 'Observe', 'Evaluate', 'Take action')   # the four radar rings, as named in the prompt
MAX_TEXT = 1500          # characters of `text` kept per context record
FOCUS_SHARE = 60         # percent of the places in the context kept for records found by the focus queries
OPTIONAL_VALUES = ('CLICK_FOCUS', 'EXPECTED_LEVEL')   # a template line with one of these is left out when the value is empty
_lock = threading.Semaphore(1)   # one report at a time: protects cost and the LLM backend


class ReportError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def _read(name):
    return (PROMPTS / name).read_text(encoding='utf-8')


def domains():
    return json.loads(_read('domains.json'))


def domain_by_code(code):
    for d in domains():
        if d['code'] == code:
            return d
    raise ReportError(400, 'Unknown domain')


def llm_config():
    provider = (os.getenv('LLM_PROVIDER') or ('anthropic' if os.getenv('ANTHROPIC_API_KEY') else '')).strip().lower()
    if provider == 'anthropic' and not os.getenv('ANTHROPIC_API_KEY'):
        provider = ''
    default_model = {'anthropic': 'claude-sonnet-5-5', 'ollama': 'qwen2.5:14b'}.get(provider, '')
    return {'configured': provider in ('anthropic', 'ollama'), 'provider': provider or None,
            'model': os.getenv('LLM_MODEL') or default_model}


def public_config():
    return {'domains': [{'code': d['code'], 'name': d['name'], 'label_de': d['label_de']} for d in domains()],
            'llm': llm_config(), 'languages': list(LANGUAGES), 'levels': list(LEVELS),
            'author': os.getenv('REPORT_AUTHOR', 'Marktradar'), 'version': os.getenv('REPORT_VERSION', 'v1')}


def prompt_version():
    """Short fingerprint of the prompt files, so a report can be traced to the prompt that produced it."""
    h = hashlib.sha256()
    for name in ('report_system.txt', 'report_user.txt', 'domains.json'):
        h.update(_read(name).encode('utf-8'))
    return h.hexdigest()[:8]


def sample_context():
    return json.loads(_read('sample_context.json'))


def _trim(point):
    p = dict(point)
    payload = dict(p.get('payload') or {})
    if isinstance(payload.get('text'), str) and len(payload['text']) > MAX_TEXT:
        payload['text'] = payload['text'][:MAX_TEXT] + ' [...]'
    p['payload'] = payload
    p.pop('vector', None)
    return p


def _score(point):
    return point.get('score') or 0


def _search(search_raw, q):
    """One query (the embedding model turns it into a vector in Qdrant).
    A timeout or a server error is tried once more, a client error (HTTP 4xx) is not."""
    for attempt in (1, 2):
        try:
            return search_raw(q[:500])
        except HTTPError as exc:
            if exc.code < 500 or attempt == 2:
                raise
        except (URLError, TimeoutError, OSError):
            if attempt == 2:
                raise
        time.sleep(1)


def focus_queries(domain, focus):
    """Two natural-language queries for the embedding model: the focus terms alone, and the focus within the domain."""
    return [focus, f"{focus} in {domain['name']}: {domain['scope']}"]


def fetch_context(domain, focus, top_k, search_raw):
    """Records for one domain from Qdrant via Data Sources. Returns (context, via).

    Data Sources returns 5 records per query, so several queries are merged by point id (best score kept).
    Domain queries: the domain's retrieval_query and its scope.
    With a focus, two more queries are asked on their own (focus alone, focus within the domain) instead of mixing the
    focus into the long keyword query, where it is diluted. Records found by them keep at least FOCUS_SHARE percent of the
    places, as far as there are any. The rest goes to the best records of all queries.
    via: {point id: ['focus', 'domain']} says which queries found a record. It is not part of the prompt.
    """
    focus = (focus or '').strip()
    groups = [('domain', [domain['retrieval_query'], domain['scope']])]
    if focus:
        groups.insert(0, ('focus', focus_queries(domain, focus)))
    seen, via = {}, {}
    for source, queries in groups:
        for q in queries:
            for p in _search(search_raw, q):
                key = p.get('id')
                if source not in via.setdefault(key, []):
                    via[key].append(source)
                if key not in seen or _score(p) > _score(seen[key]):
                    seen[key] = p
    ranked = sorted(seen.values(), key=_score, reverse=True)
    if focus:
        reserved = -(-top_k * FOCUS_SHARE // 100)
        picked = [p for p in ranked if 'focus' in via[p.get('id')]][:reserved]
        taken = {p.get('id') for p in picked}
        picked += [p for p in ranked if p.get('id') not in taken][:top_k - len(picked)]
        ranked = sorted(picked, key=_score, reverse=True)
    else:
        ranked = ranked[:top_k]
    return {'result': {'points': [_trim(p) for p in ranked]}, 'status': 'ok'}, via


def today_long(lang, d=None):
    d = d or date.today()
    return f'{d.day:02d}.{d.month:02d}.{d.year}' if lang == 'German' else f'{d:%b} {d.day}, {d.year}'


def _fill(text, values):
    """Fills the {{PLACEHOLDERS}}. A line about an optional value (focus, expected level) is left out when it is empty."""
    lines = [ln for ln in text.split('\n')
             if not any('{{' + k + '}}' in ln and not values[k] for k in OPTIONAL_VALUES)]
    text = '\n'.join(lines)
    for k, v in values.items():
        text = text.replace('{{' + k + '}}', str(v))
    return text.strip()


def build_prompt(domain, context, focus, lang, author, version, today=None, run_info=None, level=''):
    today = today or date.today()
    info = run_info or {}
    values = {
        'DOMAIN_CODE': domain['code'], 'DOMAIN_NAME': domain['name'], 'DOMAIN_SCOPE': domain['scope'],
        'DOMAIN_FOCUS': domain['focus'], 'DOMAIN_EVIDENCE_EXPECTED': domain['evidence_expected'],
        'DOMAIN_CATEGORIES': domain['categories'], 'OUTPUT_LANGUAGE': lang, 'REPORT_VERSION': version,
        'TODAY': today.isoformat(), 'TODAY_LONG': today_long(lang, today), 'AUTHOR': author,
        'WEB_SEARCH': 'OFF',   # call_llm sends no tools; set to ON only together with a real search tool
        'MODEL': info.get('model') or 'not supplied',
        'PROMPT_VERSION': prompt_version(),
        'INPUT_REF': info.get('input_ref') or 'not supplied',
        'CLICK_FOCUS': focus or '',
        'EXPECTED_LEVEL': level or '',
        'CONTEXT_JSON': json.dumps(context, ensure_ascii=False, indent=1),
    }
    out = [_fill(_read(name), values) for name in ('report_system.txt', 'report_user.txt')]
    return {'system': out[0], 'user': out[1]}


# ---------------------------------------------------------------- LLM
def _post(url, body, headers, timeout):
    req = Request(url, data=json.dumps(body).encode(), method='POST', headers={'Content-Type': 'application/json', **headers})
    with urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def call_llm(system, user):
    cfg = llm_config()
    if not cfg['configured']:
        raise ReportError(503, 'No LLM configured (set ANTHROPIC_API_KEY or LLM_PROVIDER=ollama)')
    max_tokens = int(os.getenv('LLM_MAX_TOKENS', '8000'))
    try:
        if cfg['provider'] == 'anthropic':
            res = _post('https://api.anthropic.com/v1/messages',
                        {'model': cfg['model'], 'max_tokens': max_tokens, 'system': system,
                         'messages': [{'role': 'user', 'content': user}]},
                        {'x-api-key': os.environ['ANTHROPIC_API_KEY'], 'anthropic-version': '2023-06-01'}, 300)
            text = ''.join(b.get('text', '') for b in res.get('content', []) if b.get('type') == 'text')
            return text.strip(), res.get('stop_reason') == 'max_tokens'
        url = os.getenv('OLLAMA_URL', 'http://host.docker.internal:11434').rstrip('/') + '/api/chat'
        res = _post(url, {'model': cfg['model'], 'stream': False, 'options': {'num_ctx': 24576, 'temperature': 0.2},
                          'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]}, {}, 900)
        return res['message']['content'].strip(), False
    except HTTPError as e:
        raise ReportError(502, f'LLM request failed (HTTP {e.code})')
    except (URLError, TimeoutError, OSError, ValueError, KeyError):
        raise ReportError(502, 'LLM not reachable or returned an invalid answer')


def run(req, search_raw):
    """req: validated dict from server.py. Returns the JSON answer."""
    domain = domain_by_code(req['domain'])
    level = req.get('level') or ''
    via = {}
    if req['context'] == 'sample':
        context = sample_context()
    else:
        try:
            context, via = fetch_context(domain, req['focus'], req['top_k'], search_raw)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError, KeyError, AttributeError):
            raise ReportError(502, 'Context search unavailable (Data Sources / Qdrant)')
    digest = hashlib.sha256(json.dumps(context, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:8]
    run_info = {'model': llm_config()['model'] if req['mode'] == 'report' else '',
                'input_ref': f"{req['context']} context, sha256 {digest}"}
    prompt = build_prompt(domain, context, req['focus'], req['language'], req['author'], req['version'],
                          run_info=run_info, level=level)
    points = context['result']['points']
    out = {'domain': domain['code'], 'prompt': prompt, 'prompt_version': prompt_version(),
           'context': {'source': req['context'], 'count': len(points), 'records': [
               {'id': p.get('id'), 'score': p.get('score'), 'via': via.get(p.get('id'), []),
                **{k: (p.get('payload') or {}).get(k) for k in ('chunk_id', 'source', 'category', 'source_url')}}
               for p in points]},
           'report': None, 'truncated': False, 'model': None}
    if req['mode'] == 'report':
        if not _lock.acquire(blocking=False):
            raise ReportError(429, 'A report is already being created. Try again in a moment.')
        try:
            out['report'], out['truncated'] = call_llm(prompt['system'], prompt['user'])
            out['model'] = llm_config()['model']
        finally:
            _lock.release()
    return out
