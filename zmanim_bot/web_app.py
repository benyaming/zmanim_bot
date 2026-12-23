from aiohttp import web


def make_web_app(**kwargs) -> web.Application:
    """The aiohttp application behind the bot's HTTP endpoints, webhook and mini-app API alike.

    Request bodies are taken as they come. By default aiohttp 3.8 unpacks a
    compressed one while it arrives, with no limit and before any middleware or
    handler runs, so a few KB from anyone could fill the bot's memory. Neither
    Telegram nor the site compresses what it sends; such a body now simply
    fails to parse.
    """
    return web.Application(handler_args={'auto_decompress': False}, **kwargs)
