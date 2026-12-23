"""The export relay: whose file is read, how much of it, and what reaches the chat.

Forms are written out by hand, in the shape a browser sends them, so that a
part can also be malformed in ways no client library would produce.
"""
import asyncio
import gzip
import hashlib
import hmac
import json
import time
import zlib
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from aiohttp import StreamReader
from aiohttp.test_utils import TestClient, TestServer

from zmanim_bot.config import config
from zmanim_bot.miniapp import api
from zmanim_bot.miniapp.export_form import MAX_PART_HEADERS_BYTES, READ_SIZE, ExportForm
from zmanim_bot.web_app import make_web_app

PREFIX = '/zmanim_bot/miniapp'
ORIGIN = 'https://calendar.example'
USER_ID = 42
B = '----WebKitFormBoundary7MA4YWxkTrZu0gW'
# Everything that could be taken for the end of the part, except the real thing.
PDF = b'%PDF-1.7\r\n\r\n--\r\n--' + B[:-1].encode() + b'\r\n\x00\xff' + B.encode() + b'\r\n'


def _init_data(age: int = 0, token: str = config.BOT_TOKEN) -> bytes:
    fields = {'auth_date': str(int(time.time()) - age), 'user': json.dumps({'id': USER_ID, 'first_name': 'Test'})}
    check_string = '\n'.join(f'{key}={value}' for key, value in sorted(fields.items()))
    secret = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    fields['hash'] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields).encode()


def _part(name: str, content: bytes, *headers: str, filename: str = '') -> bytes:
    disposition = f'Content-Disposition: form-data; name="{name}"' + (f'; filename="{filename}"' if filename else '')
    return '\r\n'.join([f'--{B}', disposition, *headers, '', '']).encode() + content + b'\r\n'


def _file(content: bytes = PDF, *headers: str, filename: str = 'calendar.pdf') -> bytes:
    return _part('file', content, *headers, 'Content-Type: application/pdf', filename=filename)


END = f'--{B}--\r\n'.encode()
GOOD = _part('init_data', _init_data())
FORGED = _part('init_data', _init_data(token='123456:another-token'))


@pytest.fixture
def relay(monkeypatch):
    """Posts a body to the endpoint; returns the status, how many bytes it read, and what was sent to whom."""
    sent, taken = [], []
    read = StreamReader.read

    async def counting_read(stream, n=-1):
        data = await read(stream, n)
        taken.append(len(data))
        return data

    async def get_user(tg_user):
        return SimpleNamespace(user_id=tg_user.id)

    async def send_document(user_id, document):
        sent.append((user_id, document.filename, document.file.read()))

    async def track(*_args, **_kwargs):
        pass

    monkeypatch.setattr(api, '_get_or_create_user', get_user)
    monkeypatch.setattr(api, 'bot', SimpleNamespace(send_document=send_document))
    monkeypatch.setattr(api, 'track_miniapp_event', track)

    async def post(body, headers):
        app = make_web_app()
        api.register_miniapp_api(app, PREFIX)
        server = TestServer(app)
        # After a refusal aiohttp drains the rest of the body for 10 s by default.
        await server.start_server(lingering_time=0.1)
        async with TestClient(server) as client:
            monkeypatch.setattr(StreamReader, 'read', counting_read)
            async with client.post(f'{PREFIX}/export', data=body, headers={'Origin': ORIGIN, **headers}) as resp:
                monkeypatch.setattr(StreamReader, 'read', read)
                # The site cannot even see the status of an answer without this header.
                assert resp.headers['Access-Control-Allow-Origin'] == ORIGIN
                return resp.status

    def run(*parts: bytes, content_type: str = f'multipart/form-data; boundary={B}', **headers: str):
        return asyncio.run(post(b''.join(parts), {'Content-Type': content_type, **headers})), sum(taken), sent

    return run


@pytest.mark.parametrize(
    ('sent_as', 'delivered_as'),
    [
        ('calendar.pdf', 'calendar.pdf'),
        ('לוח; תשפ״ז.pdf', 'לוח; תשפ״ז.pdf'),
        ('../../etc/календарь.pdf', 'календарь.pdf'),
        ('x' * 300, 'x' * 120),
        ('', 'export'),
    ],
)
def test_a_signed_upload_reaches_its_own_chat(relay, sent_as, delivered_as):
    status, _read, sent = relay(GOOD, _file(filename=sent_as), END)
    assert (status, sent) == (200, [(USER_ID, delivered_as, PDF)])


@pytest.mark.parametrize(
    ('parts', 'status'),
    [
        ([FORGED], 401),
        ([_part('init_data', _init_data(age=25 * 60 * 60))], 401),
        ([_part('init_data', b'')], 401),
        ([_part('init_data', b'auth_date=1&hash=%C3%A9')], 401),
        # nothing but init_data may come first, even when a good one follows
        ([], 400),
        ([_part('other', b'x'), GOOD], 400),
        ([_part('init_data', b'x' * (api.MAX_INIT_DATA_BYTES + 1))], 413),
        ([f'--{B}\r\n'.encode() + b'X-Header: y\r\n' * 100_000], 413),
        ([b'no form at all'], 400),
    ],
)
def test_a_file_is_not_read_without_a_valid_signature(relay, parts, status):
    got, read, sent = relay(*parts, _file(b'x' * 5_000_000), END)
    assert (got, sent) == (status, [])
    assert read <= MAX_PART_HEADERS_BYTES + api.MAX_INIT_DATA_BYTES + READ_SIZE


@pytest.mark.parametrize(
    'parts',
    [
        [GOOD, END],
        [GOOD, _file(b''), END],
        [GOOD, _part('other', b'x'), _file(), END],
        # the body ends early: in the delimiter, the headers, the signature, the file
        [],
        [f'--{B}'.encode()],
        [GOOD[:60]],
        [GOOD[:-20]],
        [GOOD],
        [GOOD, _file()],
        [GOOD, _file(PDF, 'Content-Length: 1000000')],
    ],
)
def test_an_incomplete_form_is_a_bad_request(relay, parts):
    status, _read, sent = relay(*parts)
    assert (status, sent) == (400, [])


@pytest.mark.parametrize('length', ['-1', '0', '5', '1000000', 'x'])
def test_the_length_a_part_claims_is_ignored(relay, length):
    claim = f'Content-Length: {length}'
    status, _read, sent = relay(_part('init_data', _init_data(), claim), _file(PDF, claim), END)
    assert (status, sent) == (200, [(USER_ID, 'calendar.pdf', PDF)])


@pytest.mark.parametrize(
    'content_type',
    ['application/json', 'multipart/form-data', 'multipart/form-data; boundary=', f'multipart/mixed; boundary={B}',
     'multipart/form-data; boundary=another'],
)
def test_another_content_type_is_a_bad_request(relay, content_type):
    status, _read, sent = relay(GOOD, _file(), END, content_type=content_type)
    assert (status, sent) == (400, [])


@pytest.mark.parametrize(('encoding', 'pack'), [('gzip', gzip.compress), ('deflate', zlib.compress)])
def test_a_compressed_body_is_not_unpacked(relay, encoding, pack):
    # The same form is delivered when it is not compressed, so 400 means it was read as it came.
    status, read, sent = relay(pack(GOOD + _file(b'x' * 500_000) + END), **{'Content-Encoding': encoding})
    assert (status, sent) == (400, [])
    assert read < 100_000


@pytest.mark.parametrize(
    'disposition',
    ['name=', 'name="init_data"; filename=', 'name="init_data"; filename*0="it\'s"',
     'name="init_data"; filename*0*=nope\'\'%41', 'name="init_data"; filename*0*=utf-8\'\'%ff',
     'name="init_data"; name="x"', ''],
)
def test_a_malformed_part_header_is_a_bad_request(relay, disposition):
    part = f'--{B}\r\nContent-Disposition: form-data; {disposition}\r\n\r\n'.encode() + _init_data() + b'\r\n'
    status, _read, sent = relay(part, _file(), END)
    assert (status, sent) == (400, [])


def test_the_boundary_may_be_quoted(relay):
    status, _read, _sent = relay(GOOD, _file(), END, content_type=f'multipart/form-data; charset=utf-8; boundary="{B}"')
    assert status == 200


@pytest.mark.parametrize(('size', 'status'), [(api.MAX_INIT_DATA_BYTES, 401), (api.MAX_INIT_DATA_BYTES + 1, 413)])
def test_init_data_is_read_up_to_its_cap(relay, size, status):
    # At the cap it is still read whole and judged by its signature.
    assert relay(_part('init_data', b'x' * size), _file(), END)[0] == status


@pytest.mark.parametrize(('size', 'status'), [(200_000, 200), (200_001, 413), (5_000_000, 413)])
def test_the_file_is_read_up_to_its_cap(relay, monkeypatch, size, status):
    monkeypatch.setattr(api, 'MAX_EXPORT_BYTES', 200_000)
    got, read, sent = relay(GOOD, _file(b'x' * size), END)
    assert (got, len(sent)) == (status, 1 if status == 200 else 0)
    assert read <= 200_000 + 2 * READ_SIZE


@pytest.mark.parametrize('step', [1, 2, 3, 7, 41, 1000])
def test_the_form_reads_the_same_however_it_is_cut_up(step):
    body = GOOD + _file() + END

    class Stream:
        at = 0

        async def read(self, _n):
            self.at += step
            return body[self.at - step:self.at]

    async def parts():
        content_type = 'multipart/form-data'
        form = ExportForm(SimpleNamespace(
            content_type=content_type, headers={'Content-Type': f'{content_type}; boundary={B}'}, content=Stream(),
        ))
        # Caps that fit exactly: what has not arrived yet must not count as too long.
        return await form.read_part('init_data', len(_init_data())), await form.read_part('file', len(PDF))

    init_data, file = asyncio.run(parts())
    assert init_data[0] is None and init_data[1].startswith(b'auth_date=')
    assert file == ('calendar.pdf', PDF)
