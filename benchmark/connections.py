"""Connection settings contain no credentials on disk."""
import json
import re
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl

from .config import ROOT
from .languages import LANGUAGES

HF_CHAT_URL = 'https://router.huggingface.co/v1/chat/completions'
PROTOCOLS = {'hf', 'chat', 'completions', 'responses'}
AUTH_MODES = {'none', 'bearer', 'header'}


@dataclass(frozen=True)
class Connection:
    id: str
    name: str
    protocol: str
    url: str
    model: str
    auth: str = 'bearer'
    header: str = 'X-API-Key'
    token_field: str = 'max_tokens'
    languages: tuple[str, ...] = ()
    secret: str = field(default='', repr=False, compare=False)

    def validate(self, require_secret=True):
        if any(not isinstance(value,str) for value in (self.id,self.name,self.protocol,self.url,self.model,self.auth,self.header,self.token_field,self.secret)):
            raise ValueError('Поля подключения должны содержать текстовые значения.')
        if not self.id or not self.name or self.name.isspace() or not self.model or self.model.isspace():
            raise ValueError('Укажите название подключения и идентификатор модели.')
        if self.name == 'source':
            raise ValueError('Название source зарезервировано для исходного текста. Выберите другое название модели.')
        if self.protocol not in PROTOCOLS or self.auth not in AUTH_MODES:
            raise ValueError('Неизвестный формат API или способ авторизации.')
        parsed = urlsplit(self.url)
        credential_parameters = {'api_key','api-key','apikey','access_token','token','key','authorization','password','secret','signature','sig','x-api-key','client_secret','auth','x-amz-signature'}
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.fragment or any(key.lower() in credential_parameters for key,_ in parse_qsl(parsed.query,keep_blank_values=True)):
            raise ValueError('Нужен полный HTTP(S) URL метода API без логина, ключа или фрагмента. Ключ указывается отдельно; обычные параметры URL, например api-version, допускаются.')
        try:
            parsed.port
        except ValueError as exc:
            raise ValueError('В URL указан некорректный порт.') from exc
        if any(ord(c) < 33 for c in self.url):
            raise ValueError('В URL не должно быть пробелов или управляющих символов.')
        if self.protocol == 'hf' and self.url == HF_CHAT_URL and self.auth != 'bearer':
            raise ValueError('Для Hugging Face Inference Providers выберите Bearer и укажите HF-токен.')
        if self.auth == 'header':
            if not re.fullmatch(r'[A-Za-z0-9!#$%&\'*+.^_`|~-]+', self.header) or self.header.lower() in {'host','content-length','content-type','transfer-encoding','connection','accept'}:
                raise ValueError('Укажите корректное имя заголовка API-ключа, например X-API-Key.')
        if '\r' in self.secret or '\n' in self.secret:
            raise ValueError('Ключ не должен содержать переносы строк.')
        if self.auth != 'none' and require_secret and not self.secret:
            raise ValueError(f'{self.name}: укажите API-ключ / токен либо выберите «Без авторизации», если это допускает сервер.')
        if self.token_field not in {'max_tokens','max_completion_tokens'}:
            raise ValueError('Некорректное поле ограничения ответа Chat Completions.')
        if any(code not in LANGUAGES for code in self.languages):
            raise ValueError('В настройках подключения указан неизвестный язык.')
        return self

    def public(self):
        return {'id': self.id, 'name': self.name, 'protocol': self.protocol, 'url': self.url, 'model': self.model, 'auth': self.auth, 'header': self.header, 'token_field': self.token_field, 'languages': list(self.languages)}

    def with_secret(self, secret):
        return replace(self, secret=secret)


def load_connections(path=None):
    path = Path(path or ROOT/'connections.json')
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        if raw['version'] != 1:
            raise ValueError('Неподдерживаемая версия настроек подключений.')
        if any('secret' in item for item in raw['connections']):
            raise ValueError('Удалите поле secret из файла. Ключи вводятся отдельно.')
        result = [Connection(**{**item, 'languages': tuple(item.get('languages', ()))}) for item in raw['connections']]
        for connection in result:
            connection.validate(require_secret=False)
        if len({c.id for c in result}) != len(result) or len({c.name for c in result}) != len(result):
            raise ValueError('Повторяются идентификаторы или названия подключений.')
        return result
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f'Не удалось прочитать настройки подключений: {exc}') from exc


def save_connections(connections, path=None):
    path = Path(path or ROOT/'connections.json')
    for connection in connections:
        connection.validate(require_secret=False)
    if len({c.id for c in connections}) != len(connections) or len({c.name for c in connections}) != len(connections):
        raise ValueError('Названия подключений должны быть уникальными.')
    raw = {'version': 1, 'connections': [c.public() for c in connections]}
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)
