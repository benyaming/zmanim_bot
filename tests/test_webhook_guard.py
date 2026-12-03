"""The webhook guard and secret registration: what must and must not reach the update handler."""
import asyncio
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from zmanim_bot.webhook_guard import SECRET_HEADER, make_webhook_guard, register_webhook_secret

WEBHOOK_PATH = '/zmanim_bot'
SECRET = 'a' * 48


def _app(calls: list[str]) -> web.Application:
    async def webhook(_request):
        calls.append('webhook')
        return web.Response(text='ok')

    async def miniapp(_request):
        calls.append('miniapp')
        return web.Response(text='ok')

    app = web.Application(middlewares=[make_webhook_guard(WEBHOOK_PATH, SECRET)])
    app.router.add_post(WEBHOOK_PATH, webhook)
    app.router.add_get(f'{WEBHOOK_PATH}/miniapp/me', miniapp)
    return app


async def _request(method: str, path: str, headers: dict) -> tuple[int, list[str]]:
    calls: list[str] = []
    async with TestClient(TestServer(_app(calls))) as client:
        resp = await client.request(method, path, headers=headers, json={})
        return resp.status, calls


@pytest.mark.parametrize(
    ('method', 'path', 'headers', 'status', 'calls'),
    [
        # the webhook route: only the exact secret gets through
        ('POST', WEBHOOK_PATH, {}, 401, []),
        ('POST', WEBHOOK_PATH, {SECRET_HEADER: ''}, 401, []),
        ('POST', WEBHOOK_PATH, {SECRET_HEADER: 'wrong'}, 401, []),
        ('POST', WEBHOOK_PATH, {SECRET_HEADER: SECRET[:-1]}, 401, []),
        ('POST', WEBHOOK_PATH, {SECRET_HEADER: SECRET + 'a'}, 401, []),
        ('POST', WEBHOOK_PATH, {SECRET_HEADER: SECRET}, 200, ['webhook']),
        # path variants never reach the update handler
        ('POST', WEBHOOK_PATH + '/', {}, 404, []),
        ('POST', WEBHOOK_PATH.upper(), {}, 404, []),
        # the mini-app API under the same prefix keeps its own auth, no secret needed
        ('GET', f'{WEBHOOK_PATH}/miniapp/me', {}, 200, ['miniapp']),
    ],
)
def test_webhook_guard(method, path, headers, status, calls):
    assert asyncio.run(_request(method, path, headers)) == (status, calls)


def test_empty_secret_is_refused():
    with pytest.raises(ValueError):
        make_webhook_guard(WEBHOOK_PATH, '')


class _FakeBot:
    """Stands in for aiogram's Bot: records set_webhook calls, returns a fixed WebhookInfo."""

    def __init__(self, info: SimpleNamespace, fail: bool = False):
        self.info, self.fail, self.calls = info, fail, []

    async def get_webhook_info(self):
        return self.info

    async def set_webhook(self, url, **kwargs):
        if self.fail:
            raise RuntimeError('Telegram refused')
        self.calls.append((url, kwargs))
        return True


def _info(**overrides) -> SimpleNamespace:
    info = dict(
        url='https://tg.example/zmanim_bot',
        ip_address='203.0.113.7',  # what Telegram resolved; must not be pinned
        max_connections=40,
        allowed_updates=['message', 'callback_query'],
    )
    info.update(overrides)
    return SimpleNamespace(**info)


def test_registration_keeps_settings_adds_secret_and_never_pins_the_ip():
    bot = _FakeBot(_info())
    assert asyncio.run(register_webhook_secret(bot, SECRET)) == 'https://tg.example/zmanim_bot'
    assert bot.calls == [(
        'https://tg.example/zmanim_bot',
        {'max_connections': 40, 'allowed_updates': ['message', 'callback_query'], 'secret_token': SECRET},
    )]


@pytest.mark.parametrize('url', ['', None])
def test_registration_without_a_webhook_fails_loudly(url):
    bot = _FakeBot(_info(url=url))
    with pytest.raises(RuntimeError):
        asyncio.run(register_webhook_secret(bot, SECRET))
    assert bot.calls == []


def test_registration_error_propagates():
    with pytest.raises(RuntimeError):
        asyncio.run(register_webhook_secret(_FakeBot(_info(), fail=True), SECRET))
