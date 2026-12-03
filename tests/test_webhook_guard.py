"""The webhook guard: what must and must not reach the update handler."""
import asyncio

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from zmanim_bot.webhook_guard import SECRET_HEADER, make_webhook_guard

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
