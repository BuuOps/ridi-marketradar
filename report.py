"""Domain report: builds the prompt (prompts/*), fetches context from Data Sources, optionally calls an LLM.

Standard library only, like server.py. Used by server.py routes /api/report and /api/report/config.
"""
import hashlib
import json
import os
import threading
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
PROMPTS = HERE / 'prompts'
LANGUAGES = ('English', 'German')
MAX_TEXT = 1500          # characters of `text` kept per context record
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
            'llm': llm_config(), 'languages': list(LANGUAGES),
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


def fetch_context(domain, focus, top_k, search_raw):
    """Several short queries (Data Sources returns 5 per query), merged by point id, best score first."""
    queries = [domain['retrieval_query'], domain['scope']]
    if focus:
        queries.insert(0, f"{focus}. {domain['retrieval_query']}"[:500])
    seen = {}
    for q in queries:
        for p in search_raw(q[:500]):
            key = p.get('id')
            if key not in seen or (p.get('score') or 0) > (seen[key].get('score') or 0):
                seen[key] = p
    points = sorted(seen.values(), key=lambda p: p.get('score') or 0, reverse=True)[:top_k]
    return {'result': {'points': [_trim(p) for p in points]}, 'status': 'ok'}


def today_long(lang, d=None):
    d = d or date.today()
    return f'{d.day:02d}.{d.month:02d}.{d.year}' if lang == 'German' else f'{d:%b} {d.day}, {d.year}'


def build_prompt(domain, context, focus, lang, author, version, today=None, run_info=None):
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
        'CONTEXT_JSON': json.dumps(context, ensure_ascii=False, indent=1),
    }
    out = []
    for name in ('report_system.txt', 'report_user.txt'):
        text = _read(name)
        for k, v in values.items():
            text = text.replace('{{' + k + '}}', str(v))
        out.append(text.strip())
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
    if req['context'] == 'sample':
        context = sample_context()
    else:
        try:
            context = fetch_context(domain, req['focus'], req['top_k'], search_raw)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError, KeyError, AttributeError):
            raise ReportError(502, 'Context search unavailable (Data Sources / Qdrant)')
    digest = hashlib.sha256(json.dumps(context, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:8]
    run_info = {'model': llm_config()['model'] if req['mode'] == 'report' else '',
                'input_ref': f"{req['context']} context, sha256 {digest}"}
    prompt = build_prompt(domain, context, req['focus'], req['language'], req['author'], req['version'],
                          run_info=run_info)
    points = context['result']['points']
    out = {'domain': domain['code'], 'prompt': prompt, 'prompt_version': prompt_version(),
           'context': {'source': req['context'], 'count': len(points), 'records': [
               {'id': p.get('id'), 'score': p.get('score'), **{k: (p.get('payload') or {}).get(k) for k in ('chunk_id', 'source', 'category', 'source_url')}}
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
