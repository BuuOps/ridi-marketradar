"""Storage of finished reports. Only this module knows how and where reports are kept.

To swap the storage (database, triple store, ...), write a class with the same three methods
save(meta, markdown), latest(domain, language) and overview(language) and use it in server.py.

File layout:  <root>/<domain>/<UTC time>_<language>_<kind>.md
Each file starts with a metadata block (YAML front matter, every value written as JSON, which YAML reads too),
followed by the report exactly as the LLM wrote it. Nothing is extracted from the report text.

kind: standard    live Qdrant context, no focus, standard language, complete. Only this kind is shown in the radar.
      focus       written with a focus text
      test        written from the sample context
      language    written in another language than the standard one
      incomplete  cut off at the token limit
"""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

KINDS = ('standard', 'focus', 'test', 'language', 'incomplete')
_CODE = re.compile(r'^[A-Za-z0-9]{1,8}$')
_LANG = {'English': 'en', 'German': 'de'}


class FileReportStore:
    def __init__(self, root):
        self.root = Path(root)

    def _folder(self, domain):
        if not _CODE.match(domain or ''):
            raise ValueError('invalid domain code')
        return self.root / domain

    def save(self, meta, markdown):
        """Stores one report as a new file (older ones are kept). Returns the complete metadata."""
        if meta.get('kind') not in KINDS:
            raise ValueError('invalid report kind')
        folder = self._folder(meta['domain'])
        folder.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        name = f"{now:%Y%m%dT%H%M%S%fZ}_{_LANG[meta['language']]}_{meta['kind']}.md"
        meta = {'id': f"{meta['domain']}/{name[:-3]}", 'created': now.strftime('%Y-%m-%dT%H:%M:%SZ'), **meta}
        head = ''.join(f'{k}: {json.dumps(v, ensure_ascii=False)}\n' for k, v in meta.items())
        tmp = folder / (name + '.tmp')          # write, then rename: readers never see half a file
        tmp.write_text(f'---\n{head}---\n\n{markdown.strip()}\n', encoding='utf-8', newline='\n')
        os.replace(tmp, folder / name)
        return meta

    @staticmethod
    def _load(path):
        text = path.read_text(encoding='utf-8').replace('\r\n', '\n')
        if not text.startswith('---\n'):
            raise ValueError('no metadata block')
        head, body = text[4:].split('\n---\n', 1)
        meta = {}
        for line in head.split('\n'):
            key, value = line.split(': ', 1)
            meta[key] = json.loads(value)
        return meta, body.strip()

    def latest(self, domain, language):
        """Newest standard report of a domain as {'meta':..., 'markdown':...}, or None."""
        folder = self._folder(domain)
        for path in sorted(folder.glob(f'*_{_LANG[language]}_standard.md'), reverse=True):
            try:
                meta, body = self._load(path)
            except (OSError, ValueError):
                continue                        # a damaged file must not hide the older reports
            return {'meta': meta, 'markdown': body}
        return None

    def overview(self, language):
        """{domain code: metadata of its newest standard report}. Domains without a report are missing."""
        out = {}
        if self.root.is_dir():
            for folder in sorted(self.root.iterdir()):
                if folder.is_dir() and _CODE.match(folder.name):
                    found = self.latest(folder.name, language)
                    if found:
                        out[folder.name] = found['meta']
        return out
