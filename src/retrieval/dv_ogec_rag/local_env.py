"""Repository-local provider settings. No network, environment mutation or logging.

Only two dotenv names are read. Process values (including empty ones) win.
The small fallback accepts KEY=value, export, quotes and inline comments; it
never interpolates variables or executes shell expressions.
"""
from dataclasses import dataclass, field
import os
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
_NAMES = {'OPENAI_API_KEY', 'OPENAI_BASE_URL'}
_SECRET_FIELDS = {'apikey', 'authorization', 'password', 'secret', 'accesstoken',
                  'refreshtoken', 'clientsecret', 'privatekey'}


def sensitive_path(path):
    """Exclude local secrets before hashing, copying or exporting their bytes."""
    for part in Path(str(path).replace('\\', '/')).parts:
        name = part.lower()
        if name == '.env.example':
            continue
        if (name.startswith('.env') or name.endswith('.env') or '.env.' in name
                or name in {'.ssh', '.aws', '.secrets', 'id_rsa', 'id_ed25519'}
                or Path(name).suffix in {'.pem', '.key', '.p12', '.pfx'}
                or re.search(r'(^|[._-])(credentials?|secrets?|api[_-]?keys?|passwords?)([._-]|$)', name)):
            return True
    return False


def tracked_secret_status(*,root=None):
    """Classify tracked filenames without asserting exposure or reading bytes.

    Export exclusion remains deliberately broader (sensitive_path). A report
    about secrets is not proof of tracked credentials, nor proof its contents
    have been scanned. Unknown Git state must remain unknown.
    """
    value={'status':'UNAVAILABLE','credential_paths':[],'suspicious_paths':[],
           'report_paths':[],'credential_exposure':'NOT_ASSESSED'}
    try:
        result=subprocess.run(['git','ls-files','-z'],cwd=ROOT if root is None else root,
                              capture_output=True,timeout=5)
        if result.returncode:
            return value
        for name in result.stdout.decode('utf-8').split('\0'):
            if not name or not sensitive_path(name):continue
            parts=Path(name.replace('\\','/')).parts
            credential=False
            for part in parts:
                lower=part.lower()
                if lower=='.env.example':continue
                if (lower.startswith('.env') or lower.endswith('.env') or '.env.' in lower
                        or lower in {'.ssh','.aws','.secrets','id_rsa','id_ed25519'}
                        or Path(lower).suffix in {'.pem','.key','.p12','.pfx'}
                        or re.sub('[^a-z]','',Path(lower).stem) in
                            {'credential','credentials','secret','secrets','apikey','apikeys','password','passwords'}):
                    credential=True
            report=(len(parts)>=2 and (parts[0].lower()=='docs' or
                tuple(p.lower() for p in parts[:2])==('qualification','reports'))
                and re.fullmatch(r'(?:secret|credential)[-_](?:scan|audit|review|inventory|report)\.(?:json|csv|md)',parts[-1].lower()))
            key='credential_paths' if credential else 'report_paths' if report else 'suspicious_paths'
            value[key].append(name)
        value['status']=('TRACKED_CREDENTIAL_PATH' if value['credential_paths'] else
            'PATH_REVIEW_REQUIRED' if value['suspicious_paths'] else
            'REPORT_PATHS_ONLY' if value['report_paths'] else 'CLEAR')
        return value
    except (OSError,subprocess.TimeoutExpired,UnicodeError):
        return value


def tracked_secret_files(*,root=None):
    """Compatibility predicate for credential/suspicious paths, not scan reports."""
    status=tracked_secret_status(root=root)
    if status['status']=='UNAVAILABLE':return None
    return bool(status['credential_paths'] or status['suspicious_paths'])


def _dotenv(path):
    if not path.exists():
        return {}
    if path.is_symlink() or not path.resolve().is_relative_to(path.parent.resolve()):
        raise ValueError('DOTENV_INVALID')
    text = path.read_text(encoding='utf-8-sig')
    # Validate first, so installed dotenv parsers cannot log malformed lines.
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[7:].lstrip()
        name, sep, value = line.partition('=')
        name = name.strip()
        if name not in _NAMES:
            continue
        if not sep or name in values:
            raise ValueError('DOTENV_INVALID')
        value = value.strip()
        if value[:1] in {'"', "'"}:
            match = re.fullmatch(r'''(["'])(.*?)\1\s*(?:\#.*)?''', value)
            if match is None:
                raise ValueError('DOTENV_INVALID')
            value = match[2]
        else:
            value = re.split(r'\s+#', value, maxsplit=1)[0].strip()
        values[name] = value
    try:
        from dotenv import dotenv_values
    except ImportError:
        return values
    # Reuse python-dotenv when the environment already provides it.
    from io import StringIO
    parsed = dotenv_values(stream=StringIO(text), interpolate=False)
    return {name: parsed.get(name, value) for name, value in values.items()}


def redact(value, *, secret_values=()):
    if isinstance(value, dict):
        return {key: ('[REDACTED]' if re.sub('[^a-z]', '', str(key).lower()) in _SECRET_FIELDS
                      else redact(item, secret_values=secret_values)) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item, secret_values=secret_values) for item in value]
    if isinstance(value, str):
        for secret in sorted(set(secret_values), key=len, reverse=True):
            if secret:
                value = value.replace(secret, '[REDACTED]')
        value = re.sub(r'(?i)Bearer\s+[^\s"\']+', 'Bearer [REDACTED]', value)
        value = re.sub(r'\bsk-[A-Za-z0-9_-]+', '[REDACTED]', value)
    return value


@dataclass(frozen=True)
class LocalEnvironment:
    api_key: str = field(repr=False)
    source: str
    endpoint: str
    error: str | None = None
    shadowed: bool = False
    _secret_values: tuple = field(default=(), repr=False)

    @property
    def configured(self):
        return bool(self.api_key.strip()) and self.api_key.lower() not in {
            'your_api_key', 'your-api-key', 'replace_me', 'changeme'}

    def public(self):
        hint = ('A process OPENAI_API_KEY takes precedence over .env. If authentication fails, '
                'remove the stale process variable or restart the terminal, then retry only after accounting reconciliation.'
                if self.source == 'PROCESS_ENV' else 'Set OPENAI_API_KEY in the repository root .env.')
        return {'configured': self.configured, 'source': self.source, 'endpoint': self.endpoint,
                'dotenv_shadowed': self.shadowed, 'error': self.error, 'hint': hint}

    def require(self):
        if self.endpoint == 'INVALID_ENDPOINT':
            raise ValueError('PROVIDER_ENDPOINT_INVALID')
        if not self.configured:
            raise ValueError('CREDENTIALS_MISSING: ' + self.public()['hint'])
        if self.error:
            raise ValueError(self.error)
        return self

    def redact(self, value):
        return redact(value, secret_values=self._secret_values)


def load_local_environment(*, root=None, environ=None, default_endpoint=None, endpoint=None):
    root = Path(ROOT if root is None else root).resolve()
    env = os.environ if environ is None else environ
    error = None
    if default_endpoint is None:
        default_endpoint='https://api.openai.com/v1'
        provider_config=root/'configs/provider.json'
        if provider_config.is_file():
            try:
                if not provider_config.resolve().is_relative_to(root):
                    raise ValueError('PROVIDER_CONFIG_INVALID')
                default_endpoint=json.loads(provider_config.read_text(encoding='utf-8'))['endpoint']
            except (OSError,UnicodeError,ValueError,KeyError,TypeError):
                error='PROVIDER_CONFIG_INVALID'
    try:
        local = _dotenv(root / '.env')
    except (OSError, UnicodeError, ValueError):
        local, error = {}, 'DOTENV_INVALID'
    source = 'PROCESS_ENV' if 'OPENAI_API_KEY' in env else 'DOTENV' if 'OPENAI_API_KEY' in local else 'MISSING'
    key = env.get('OPENAI_API_KEY', local.get('OPENAI_API_KEY', '')) or ''
    address = endpoint if endpoint is not None else env.get('OPENAI_BASE_URL', local.get('OPENAI_BASE_URL', default_endpoint))
    try:
        from .provider_reproducibility import endpoint_identity
        address = endpoint_identity(address)['normalized_endpoint']
    except ValueError:
        address = 'INVALID_ENDPOINT'
    values = tuple(value for value in (key, local.get('OPENAI_API_KEY')) if value)
    return LocalEnvironment(key, source, address, error,
                            source == 'PROCESS_ENV' and bool(local.get('OPENAI_API_KEY'))
                            and key != local['OPENAI_API_KEY'], values)
