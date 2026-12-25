"""HTTP protocol adapters. No translation cleaning or automatic retries."""
import http.client
import json
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit, quote

from .languages import language_label


class TranslationError(RuntimeError):
    pass


class TranslationCancelled(Exception):
    pass


@dataclass(frozen=True)
class GenerationSettings:
    instruction: str
    max_tokens: int = 1024
    temperature: float | None = None
    timeout: int = 90
    disable_reasoning: bool = False

    def validate(self):
        if not isinstance(self.instruction,str) or not self.instruction or self.instruction.isspace():
            raise ValueError('Введите общую инструкцию перевода перед запуском.')
        if type(self.max_tokens) is not int or not 1 <= self.max_tokens <= 1000000:
            raise ValueError('Лимит ответа должен быть положительным целым числом.')
        if self.temperature is not None and (type(self.temperature) not in (int,float) or not 0 <= self.temperature <= 2):
            raise ValueError('Температура должна находиться между 0 и 2.')
        if type(self.timeout) is not int or not 1 <= self.timeout <= 600:
            raise ValueError('Время ожидания запроса должно быть от 1 до 600 секунд.')
        if type(self.disable_reasoning) is not bool:
            raise ValueError('Настройка отключения reasoning должна быть включена или выключена.')
        return self

    def public(self):
        return {'instruction': self.instruction, 'max_tokens': self.max_tokens, 'temperature': self.temperature, 'timeout': self.timeout, 'disable_reasoning': self.disable_reasoning}


def validate_reasoning_control(connection, settings):
    if settings.disable_reasoning and connection.protocol == 'completions':
        raise ValueError('Обычный Completions с текстовым prompt не имеет стандартного параметра отключения reasoning. Выключите переключатель или используйте Chat Completions / Responses API.')


def effective_instruction(instruction, source_language, target_language):
    rendered = instruction.replace('{source_language}', source_language).replace('{target_language}', target_language)
    return f'Source language: {source_language}\nTarget language: {target_language}\n\n{rendered}'


def build_request(connection, source, source_language, target_language, settings, require_secret=True):
    connection.validate(require_secret=require_secret)
    settings.validate()
    validate_reasoning_control(connection, settings)
    instruction = effective_instruction(settings.instruction, source_language, target_language)
    payload = {'model': connection.model, 'stream': False}
    if connection.protocol in ('hf','chat'):
        payload['messages'] = [{'role':'system','content':instruction},{'role':'user','content':source}]
        payload['max_tokens' if connection.protocol == 'hf' else connection.token_field] = settings.max_tokens
    elif connection.protocol == 'completions':
        payload.update(prompt=instruction+'\n\n'+source, max_tokens=settings.max_tokens, echo=False)
    else:
        payload.update(instructions=instruction, input=source, max_output_tokens=settings.max_tokens, store=False)
    if settings.temperature is not None:
        payload['temperature'] = settings.temperature
    if settings.disable_reasoning:
        if connection.protocol in ('hf','chat'):
            payload['reasoning_effort'] = 'none'
        elif connection.protocol == 'responses':
            payload['reasoning'] = {'effort':'none'}
    return payload


def request_headers(connection):
    headers = {'Content-Type':'application/json', 'Accept':'application/json'}
    if connection.auth == 'bearer':
        headers['Authorization'] = 'Bearer '+connection.secret
    elif connection.auth == 'header':
        headers[connection.header] = connection.secret
    return headers


def error_message(status):
    explanations = {400:'Сервер не принял формат или параметры запроса. Проверьте формат API и лимит ответа.',401:'Не принят ключ или токен. Проверьте авторизацию.',403:'Нет прав на эту модель или сервис. Проверьте права ключа.',404:'Метод API или модель не найдены. Проверьте полный URL и идентификатор модели.',408:'Сервер не успел обработать запрос.',413:'Сегмент не помещается в запрос. Текст не был обрезан.',422:'Сервер не принял параметры запроса. Проверьте выбранный формат API.',429:'Превышен лимит запросов или квота. Повторите неудачные запросы позже.',500:'Внутренняя ошибка сервера модели.',502:'Сервис модели временно недоступен.',503:'Модель или сервис пока недоступны.',504:'Сервер модели превысил время ожидания.'}
    message = f'HTTP {status}: '+explanations.get(status, 'Запрос к модели завершился ошибкой.')
    if 300 <= status < 400:
        return f'HTTP {status}: URL перенаправляет запрос. Укажите конечный адрес метода API; перенаправление с ключом не выполнялось.'
    # Remote error bodies may echo authentication headers or input text.
    return message


def http_post(connection, payload, timeout, cancel):
    parsed = urlsplit(connection.url)
    cls = http.client.HTTPSConnection if parsed.scheme == 'https' else http.client.HTTPConnection
    kwargs = {'timeout':timeout}
    if cls is http.client.HTTPSConnection:
        kwargs['context'] = ssl.create_default_context()
    client = cls(parsed.hostname, parsed.port, **kwargs)
    request_socket = [None]
    stopped = threading.Event()
    expired = threading.Event()
    deadline = time.monotonic()+timeout
    def cancel_request():
        while not stopped.wait(0.05):
            if cancel.is_set() or time.monotonic()>deadline:
                if not cancel.is_set():
                    expired.set()
                sock = client.sock or request_socket[0]
                if sock:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    # On Windows shutdown alone may not release an active recv.
                    # Detach prevents a later close from touching a reused handle.
                    try:
                        descriptor = sock.detach()
                        socket.close(descriptor)
                    except OSError:
                        pass
                    return
    watcher = threading.Thread(target=cancel_request, daemon=True)
    watcher.start()
    phase = 'формирование запроса'
    try:
        if cancel.is_set():
            raise TranslationCancelled()
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')
        path = quote(parsed.path or '/',safe="/%:@-._~!$&'()*+,;=")
        if parsed.query:
            path += '?'+quote(parsed.query,safe="%=&:@-._~!$'()*+,;/")
        phase = 'соединение и отправка'
        client.request('POST', path, body=body, headers=request_headers(connection))
        request_socket[0] = client.sock
        phase = 'ожидание заголовков ответа'
        response = client.getresponse()
        phase = 'чтение ответа'
        parts, size = [], 0
        while True:
            if cancel.is_set():
                raise TranslationCancelled()
            if time.monotonic()>deadline:
                raise TimeoutError()
            part = response.read(65536)
            if not part:
                break
            size += len(part)
            if size > 16*1024*1024:
                raise TranslationError('Ответ API превышает 16 МБ. Проверьте настройки сервера.')
            parts.append(part)
        if cancel.is_set():
            raise TranslationCancelled()
        if expired.is_set():
            raise TimeoutError()
        body = b''.join(parts).decode('utf-8')
        if response.status != 200:
            raise TranslationError(error_message(response.status))
        try:
            return json.loads(body)
        except ValueError as exc:
            raise TranslationError('Сервер вернул не JSON. Проверьте URL и формат API.') from exc
    except TranslationError:
        raise
    except (TimeoutError, socket.timeout) as exc:
        if cancel.is_set():
            raise TranslationCancelled() from None
        raise TranslationError('Истекло время ожидания ответа. Запрос автоматически не повторялся; его статус на сервере неизвестен.') from None
    except (OSError, http.client.HTTPException, UnicodeError, ValueError) as exc:
        if cancel.is_set():
            raise TranslationCancelled() from None
        if expired.is_set():
            raise TranslationError('Истекло время ожидания ответа. Запрос автоматически не повторялся; его статус на сервере неизвестен.') from None
        descriptions = {
            'gaierror': 'Не удалось определить адрес сервера через DNS.',
            'ConnectionRefusedError': 'Сервер отказал в соединении.',
            'ConnectionResetError': 'Соединение было сброшено.',
            'ConnectionAbortedError': 'Соединение было прервано.',
            'RemoteDisconnected': 'Соединение закрылось до получения HTTP-ответа.',
            'IncompleteRead': 'Соединение оборвалось до получения полного ответа.',
            'SSLCertVerificationError': 'Не прошла проверка TLS-сертификата.',
            'SSLError': 'Ошибка защищённого TLS-соединения.',
            'SSLEOFError': 'TLS-соединение неожиданно завершилось.',
            'UnicodeEncodeError': 'Не удалось закодировать запрос или заголовки.',
            'UnicodeDecodeError': 'Ответ сервера не читается как UTF-8.',
        }
        kind = type(exc).__name__
        message = descriptions.get(kind, 'Не удалось получить ответ от сервера.')
        diagnostic = f' Этап — {phase}. Тип ошибки — {kind}.'
        for name in ('errno', 'winerror'):
            code = getattr(exc, name, None)
            if type(code) is int:
                diagnostic += f' {name}={code}.'
        raise TranslationError(message + diagnostic + ' Запрос автоматически не повторялся.') from None
    finally:
        stopped.set()
        client.close()
        watcher.join(timeout=1)


def parse_response(protocol, raw, allow_empty=False):
    try:
        if not isinstance(raw, dict):
            raise TranslationError('Ответ API должен быть JSON-объектом.')
        if raw.get('error'):
            raise TranslationError('API вернул объект ошибки вместо перевода.')
        if protocol in ('hf','chat','completions'):
            choices = raw['choices']
            if not isinstance(choices, list) or len(choices)!=1:
                raise TranslationError('Ожидался ровно один вариант ответа API.')
            choice = choices[0]
            if choice.get('finish_reason') != 'stop':
                raise TranslationError('Ответ не завершён обычным образом (finish_reason='+str(choice.get('finish_reason'))+'). Увеличьте лимит, если ответ обрезан; неполный перевод не принят.')
            if protocol == 'completions':
                text = choice['text']
            else:
                message = choice['message']
                if message.get('refusal') or message.get('tool_calls') or message.get('function_call'):
                    raise TranslationError('Модель отказалась отвечать или вернула вызов инструмента вместо перевода.')
                text = message['content']
        else:
            if raw.get('status') != 'completed' or raw.get('incomplete_details'):
                raise TranslationError('Responses API не завершил ответ: '+str(raw.get('status'))+'. Неполный перевод не принят.')
            texts = []
            for item in raw['output']:
                if item.get('type') == 'reasoning':
                    continue
                if item.get('type') != 'message' or item.get('role') != 'assistant' or item.get('status','completed') != 'completed':
                    raise TranslationError('Responses API вернул нетекстовый или незавершённый результат.')
                for content in item['content']:
                    if content.get('type') != 'output_text' or not isinstance(content.get('text'), str):
                        raise TranslationError('Responses API вернул отказ или нетекстовое содержимое.')
                    texts.append(content['text'])
            if not texts:
                raise TranslationError('В ответе Responses API нет текста перевода.')
            text = ''.join(texts)
        if not isinstance(text, str) or (not allow_empty and (not text or text.isspace())):
            raise TranslationError('Модель вернула пустой или нетекстовый перевод.')
        usage = raw.get('usage') or {}
        counts = {'input_tokens': usage.get('input_tokens',usage.get('prompt_tokens')), 'output_tokens':usage.get('output_tokens',usage.get('completion_tokens')), 'total_tokens':usage.get('total_tokens')}
        if any(value is not None and (type(value) is not int or value<0) for value in counts.values()):
            raise TranslationError('API вернул некорректные счётчики токенов.')
        for key in ('model','id'):
            if raw.get(key) is not None and not isinstance(raw[key],str):
                raise TranslationError('API вернул некорректный идентификатор '+key+'.')
        return text, counts
    except (KeyError, TypeError, AttributeError) as exc:
        raise TranslationError('Структура ответа не соответствует выбранному API. Проверьте формат подключения.') from exc


def translate(connection, source, source_language, target_language, settings, cancel):
    payload = build_request(connection, source, source_language, target_language, settings)
    started = time.monotonic()
    raw = http_post(connection, payload, settings.timeout, cancel)
    text, usage = parse_response(connection.protocol, raw, allow_empty=not source or source.isspace())
    if cancel.is_set():
        raise TranslationCancelled()
    return {'text':text, 'seconds':time.monotonic()-started, 'usage':usage, 'response_model':raw.get('model'), 'response_id':raw.get('id')}


def test_connection(connection, settings):
    probe = GenerationSettings('Reply with the word OK.', max_tokens=settings.max_tokens, temperature=settings.temperature, timeout=settings.timeout, disable_reasoning=settings.disable_reasoning)
    return translate(connection, 'Connection test.', 'en', 'en', probe, threading.Event())
