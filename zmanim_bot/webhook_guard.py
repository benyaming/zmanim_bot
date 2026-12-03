"""Reject webhook updates that do not carry Telegram's secret token.

Telegram sends the `secret_token` given to setWebhook in the
X-Telegram-Bot-Api-Secret-Token header of every update. Checking it is what
stops anyone who knows the webhook URL from posting forged updates as any user.

Only the webhook route itself is guarded: the mini-app and site-sync API live
under the same path prefix on the same aiohttp app and authenticate with
Telegram initData / their own keys instead.

No app imports here, so the guard is testable without `.env` or a database.
"""
import hmac

from aiohttp import web

SECRET_HEADER = 'X-Telegram-Bot-Api-Secret-Token'


def make_webhook_guard(webhook_path: str, secret: str):
    """aiohttp middleware: 401 for requests to `webhook_path` without `secret`."""
    if not secret:
        raise ValueError('webhook secret must be non-empty')
    expected = secret.encode()

    @web.middleware
    async def webhook_guard(request: web.Request, handler):
        # The route is resolved before middlewares run, so this matches the
        # registered webhook resource exactly (not a prefix of it).
        resource = request.match_info.route.resource
        if resource is not None and resource.canonical == webhook_path:
            given = request.headers.get(SECRET_HEADER, '').encode()
            if not hmac.compare_digest(given, expected):
                raise web.HTTPUnauthorized()
        return await handler(request)

    return webhook_guard
