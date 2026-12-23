"""Reads the export upload: a browser's multipart form whose parts come in a known order.

Deliberately not aiohttp's multipart reader. aiogram 2.24 allows nothing newer
than aiohttp 3.8, whose reader trusts what the sender writes into a part: some
part headers make it loop without ever yielding to the event loop, which stops
the whole bot, others make it take the entire body into memory at once. Here
every byte comes through one bounded loop, `ExportForm._find`, and the only
part header that is looked at is Content-Disposition. (The server must not
unpack compressed bodies either, or the bound comes too late: see web_app.py.)
"""
import re
from typing import Optional

from aiohttp import content_disposition_filename, parse_content_disposition, web

READ_SIZE = 64 * 1024

# One part's headers: a Content-Disposition with a file name (255 bytes at most
# on any common file system, three characters each if escaped) and a Content-Type.
MAX_PART_HEADERS_BYTES = 4 * 1024

# RFC 2046: up to 70 of these characters, quoted if need be.
_BOUNDARY_RE = re.compile(r''';\s*boundary="?([0-9A-Za-z'()+_,./:=?-]{1,70})''', re.IGNORECASE)


class ExportForm:
    def __init__(self, request: web.Request):
        boundary = _BOUNDARY_RE.search(request.headers.get('Content-Type', ''))
        if request.content_type != 'multipart/form-data' or not boundary:
            raise web.HTTPBadRequest(reason='multipart/form-data expected')
        self._delimiter = '--' + boundary[1]
        self._stream = request.content
        self._buffer = bytearray()

    async def read_part(self, name: str, max_size: int) -> tuple[Optional[str], bytes]:
        """The next part's file name and content: 400 if it is not the part
        called `name`, 413 if its content is longer than `max_size`. Nothing
        after the part is waited for."""
        headers_end = await self._find(b'\r\n\r\n', MAX_PART_HEADERS_BYTES)
        delimiter, *headers = self._buffer[:headers_end].decode('utf-8', 'replace').split('\r\n')
        del self._buffer[:headers_end + 4]
        disposition = {}
        try:
            for header in headers:
                key, _, value = header.partition(':')
                if key.strip().lower() == 'content-disposition':
                    _, disposition = parse_content_disposition(value.strip())
            filename = content_disposition_filename(disposition, 'filename')
        except (LookupError, ValueError):  # what those two raise on malformed values
            raise web.HTTPBadRequest(reason='Malformed part headers')
        if delimiter != self._delimiter or disposition.get('name') != name:
            raise web.HTTPBadRequest(reason=f'Expected the {name} part')

        end = await self._find(b'\r\n' + self._delimiter.encode(), max_size)
        with memoryview(self._buffer) as view:
            content = bytes(view[:end])
        del self._buffer[:end + 2]  # the delimiter opens the next part
        return filename, content

    async def _find(self, mark: bytes, max_size: int) -> int:
        """Where `mark` starts in the buffer, reading on until it is there: 413
        once it cannot start within `max_size` bytes, 400 if the body ends first."""
        limit = max_size + len(mark)
        searched = 0
        while True:
            at = self._buffer.find(mark, max(0, searched - len(mark)), limit)
            if at >= 0:
                return at
            if len(self._buffer) >= limit:
                raise web.HTTPRequestEntityTooLarge(max_size=max_size, actual_size=len(self._buffer))
            searched = len(self._buffer)
            chunk = await self._stream.read(READ_SIZE)
            if not chunk:
                raise web.HTTPBadRequest(reason='Incomplete form')
            self._buffer += chunk
