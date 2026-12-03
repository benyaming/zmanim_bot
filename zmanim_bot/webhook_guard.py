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


async def register_webhook_secret(bot, secret: str) -> str:
    """Re-register the existing webhook with Telegram, adding `secret` as secret_token.

    The webhook URL is managed outside this code, so keep it, max_connections and
    allowed_updates as Telegram reports them; pending updates are kept. Deliberately
    not `ip_address`: getWebhookInfo reports the address Telegram currently resolved,
    and passing it back would pin a DNS-managed webhook to that IP.

    Fails loudly (no webhook registered, or Telegram refuses): a bot that keeps
    running while Telegram does not send the secret would answer 401 to every update.
    Returns the URL it registered.
    """
    info = await bot.get_webhook_info()
    if not info.url:
        raise RuntimeError('No webhook is registered with Telegram; set it before starting in prod')
    await bot.set_webhook(
        info.url,
        max_connections=info.max_connections,
        allowed_updates=info.allowed_updates,
        secret_token=secret,
    )
    return info.url
