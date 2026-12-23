"""Settings for tests that import the bot: importing zmanim_bot.config reads them at once.

Dummy values, and set over whatever the shell or a local `.env` carries, so a
test can never reach a real bot, database or cache.
"""
import os

os.environ.update({
    'BOT_TOKEN': '123456:test-token',
    'IS_PROD': 'false',
    'DB_URL': 'mongodb://127.0.0.1:1',
    'DB_NAME': 'test',
    'DB_COLLECTION_NAME': 'test',
    'REDIS_HOST': '127.0.0.1',
    'REDIS_PORT': '1',
    'REDIS_DB': '0',
    'ZMANIM_API_URL': 'http://127.0.0.1:1',
    'GEO_API_URL': 'http://127.0.0.1:1',
    'MAPBOX_API_KEY': 'test',
    'REPORT_ADMIN_LIST': '1',
    'PAYMENTS_PROVIDER_TOKEN': 'test',
    'OPEN_TOPO_DATA_DB': 'test',
    'SENTRY_PUBLIC_KEY': '',
    'METRICS_DSN': '',
})
