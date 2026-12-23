"""The export relay: whose file is read, how much of it, and what reaches the chat."""
import asyncio
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from aiohttp import BodyPartReader, MultipartWriter, web
from aiohttp.test_utils import TestClient, TestServer

from zmanim_bot.config import config
from zmanim_bot.miniapp import api

PREFIX = '/zmanim_bot/miniapp'
USER_ID = 42
FILE = ('file', b'%PDF-1.7 calendar')


def _init_data(age: int = 0, token: str = config.BOT_TOKEN) -> bytes:
    fields = {'auth_date': str(int(time.time()) - age), 'user': json.dumps({'id': USER_ID, 'first_name': 'Test'})}
    check_string = '\n'.join(f'{key}={value}' for key, value in sorted(fields.items()))
    secret = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    fields['hash'] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields).encode()


GOOD = ('init_data', _init_data())
FORGED = ('init_data', _init_data(token='123456:another-token'))
EXPIRED = ('init_data', _init_data(age=25 * 60 * 60))


@pytest.fixture
def relay(monkeypatch):
    """Posts a form to the endpoint; returns the status, the parts it read, and what was sent to whom."""
    read, sent = [], []
    read_chunk = BodyPartReader.read_chunk

    async def recording_read_chunk(part, *args, **kwargs):
        if part.name not in read:
            read.append(part.name)
        return await read_chunk(part, *args, **kwargs)

    async def get_user(tg_user):
        return SimpleNamespace(user_id=tg_user.id)

    async def send_document(user_id, document):
        sent.append((user_id, document.filename, document.file.read()))

    async def track(*_args, **_kwargs):
        pass

    monkeypatch.setattr(BodyPartReader, 'read_chunk', recording_read_chunk)
    monkeypatch.setattr(api, '_get_or_create_user', get_user)
    monkeypatch.setattr(api, 'bot', SimpleNamespace(send_document=send_document))
    monkeypatch.setattr(api, 'track_miniapp_event', track)

    async def post(parts):
        app = web.Application()
        api.register_miniapp_api(app, PREFIX)
        with MultipartWriter('form-data') as form:
            for name, content in parts:
                part = form.append(content)
                filename = {'filename': 'calendar.pdf'} if name == 'file' else {}
                part.set_content_disposition('form-data', name=name, **filename)
        async with TestClient(TestServer(app)) as client:
            resp = await client.post(f'{PREFIX}/export', data=form)
            return resp.status

    return lambda *parts: (asyncio.run(post(parts)), read, sent)


def test_a_signed_upload_reaches_its_own_chat(relay):
    assert relay(GOOD, FILE) == (200, ['init_data', 'file'], [(USER_ID, 'calendar.pdf', FILE[1])])


@pytest.mark.parametrize(
    ('parts', 'read'),
    [
        ([FORGED, FILE], ['init_data']),
        ([EXPIRED, FILE], ['init_data']),
        ([('init_data', b''), FILE], ['init_data']),
        # a file ahead of the signature is refused even when a good one follows
        ([FILE, GOOD], []),
        ([FILE], []),
        ([('other', b'x'), GOOD, FILE], []),
        ([], []),
    ],
)
def test_a_file_is_never_read_before_a_valid_signature(relay, parts, read):
    assert relay(*parts) == (401, read, [])


@pytest.mark.parametrize('parts', [[GOOD], [GOOD, ('file', b'')], [GOOD, ('other', b'x')]])
def test_a_signed_upload_without_a_file_is_a_bad_request(relay, parts):
    status, _read, sent = relay(*parts)
    assert (status, sent) == (400, [])


@pytest.mark.parametrize(('size', 'status'), [(api.MAX_INIT_DATA_BYTES, 401), (api.MAX_INIT_DATA_BYTES + 1, 413)])
def test_init_data_is_read_only_up_to_its_cap(relay, size, status):
    # At the cap it is still read and judged by its signature.
    assert relay(('init_data', b'x' * size), FILE) == (status, ['init_data'], [])


@pytest.mark.parametrize(('size', 'status'), [(200_000, 200), (200_001, 413)])
def test_the_file_is_read_only_up_to_its_cap(relay, monkeypatch, size, status):
    monkeypatch.setattr(api, 'MAX_EXPORT_BYTES', 200_000)
    got, _read, sent = relay(GOOD, ('file', b'x' * size))
    assert (got, len(sent)) == (status, 1 if status == 200 else 0)
