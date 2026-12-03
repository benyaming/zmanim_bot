import aiogram_metrics
import sentry_sdk
from aiogram.utils.executor import set_webhook, start_polling
from aiohttp import web
from sentry_sdk.integrations.aiohttp import AioHttpIntegration

from zmanim_bot.config import config
from zmanim_bot.handlers import register_handlers
from zmanim_bot.middlewares import setup_middlewares
from zmanim_bot.miniapp.api import register_miniapp_api
from zmanim_bot.misc import dp, logger, bot
from zmanim_bot.texts.commands import commands
from zmanim_bot.utils import ensure_mongo_index
from zmanim_bot.webhook_guard import make_webhook_guard

sentry_sdk.init(dsn=config.SENTRY_KEY, integrations=[AioHttpIntegration()])

MINIAPP_API_PATH = f'{config.WEBHOOK_PATH}/miniapp'

# Keeps the polling-mode API server alive for the process lifetime.
_dev_api_runner: web.AppRunner | None = None


async def _start_dev_miniapp_api():
    """Serve the mini-app API in polling (dev) mode, which has no webhook server."""
    global _dev_api_runner
    app = web.Application()
    register_miniapp_api(app, MINIAPP_API_PATH)
    _dev_api_runner = web.AppRunner(app)
    await _dev_api_runner.setup()
    await web.TCPSite(_dev_api_runner, port=config.MINIAPP_DEV_API_PORT).start()
    logger.info('Mini-app API (dev) on http://localhost:%s%s', config.MINIAPP_DEV_API_PORT, MINIAPP_API_PATH)


async def _register_webhook_secret():
    """Re-register the existing webhook with Telegram, adding the secret token.

    The webhook URL is managed outside this code, so keep it and its settings
    as Telegram reports them and only add `secret_token`. Pending updates are
    kept. Runs before the server accepts requests, so the guard and Telegram
    agree from the first update.
    """
    info = await bot.get_webhook_info()
    if not info.url:
        logger.warning('No webhook is registered with Telegram; secret token not set')
        return
    await bot.set_webhook(
        info.url,
        ip_address=info.ip_address,
        max_connections=info.max_connections,
        allowed_updates=info.allowed_updates,
        secret_token=config.WEBHOOK_SECRET,
    )
    logger.info('Webhook secret token registered with Telegram')


async def on_start(_):
    if config.IS_PROD:
        await _register_webhook_secret()

    setup_middlewares()
    register_handlers()

    await bot.set_my_commands(commands)

    await ensure_mongo_index()

    if config.METRICS_DSN:
        await aiogram_metrics.register(config.METRICS_DSN, config.METRICS_TABLE_NAME)

    if not config.IS_PROD and config.MINIAPP_URL:
        await _start_dev_miniapp_api()

    logger.info('Starting zmanim bot...')


async def on_close(_):
    await aiogram_metrics.close()


if __name__ == '__main__':
    if config.IS_PROD:
        # The mini-app API rides on the same aiohttp server as the webhook
        # (start_webhook can't take a prebuilt app, so set_webhook + run_app).
        app = web.Application(middlewares=[make_webhook_guard(config.WEBHOOK_PATH, config.WEBHOOK_SECRET)])
        register_miniapp_api(app, MINIAPP_API_PATH)
        executor = set_webhook(dp, config.WEBHOOK_PATH, on_startup=on_start, web_app=app)
        executor.run_app()
    else:
        start_polling(dp, on_startup=on_start, skip_updates=True)
