"""The live chat socket: sign in with a ticket, then receive events. The server never takes chat messages over it.

Limits, so one socket cannot be used to hurt the server: a connection that does not sign in within 10 seconds is
closed; a frame over 2 KB is refused; more than 60 frames a minute is refused; a socket that sends nothing for 90
seconds (the page pings every 25) is dropped; and while open, the person is re-checked (still signed in, still able to
chat) at least every 20 seconds, so a revoked session or permission stops receiving news at once."""

import asyncio
import time

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .live import group_name
from .selectors import unread_count
from .tickets import redeem_ticket, still_valid

SIGN_IN_SECONDS = 10
IDLE_SECONDS = 90
RECHECK_SECONDS = 20
MAX_FRAME_CHARS = 2048
MAX_FRAMES_PER_MINUTE = 60
CLOSE_NOT_SIGNED_IN = 4401
CLOSE_TOO_FAST = 4429
CLOSE_IDLE = 4408
CLOSE_TOO_BIG = 1009


class ChatConsumer(AsyncJsonWebsocketConsumer):
    user_id: int | None = None
    jti: str | None = None
    _guard: asyncio.Task | None = None

    async def connect(self):
        self.last_frame = self.checked_at = time.monotonic()
        self.window_start, self.frames = time.monotonic(), 0
        await self.accept()
        self._guard = asyncio.create_task(self._watch())

    async def _watch(self):
        await asyncio.sleep(SIGN_IN_SECONDS)
        if self.user_id is None:
            await self.close(code=CLOSE_NOT_SIGNED_IN)
            return
        while True:
            await asyncio.sleep(min(30, IDLE_SECONDS))
            if time.monotonic() - self.last_frame > IDLE_SECONDS:
                await self.close(code=CLOSE_IDLE)
                return

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        now = time.monotonic()
        self.last_frame = now
        if now - self.window_start > 60:
            self.window_start, self.frames = now, 0
        self.frames += 1
        if bytes_data is not None or len(text_data or "") > MAX_FRAME_CHARS:
            await self.close(code=CLOSE_TOO_BIG)
        elif self.frames > MAX_FRAMES_PER_MINUTE:
            await self.close(code=CLOSE_TOO_FAST)
        else:
            await super().receive(text_data=text_data, bytes_data=bytes_data, **kwargs)

    async def receive_json(self, content, **kwargs):
        kind = content.get("type") if isinstance(content, dict) else None
        if self.user_id is None:
            if kind == "auth":
                await self._sign_in(content.get("ticket"))
            else:
                await self.close(code=CLOSE_NOT_SIGNED_IN)
        elif kind == "ping":  # the page pings every half minute; that is also when a signed-out session is dropped
            if await self._still_allowed():
                await self.send_json({"type": "pong"})

    async def _still_allowed(self) -> bool:
        """Re-checks the person (signed in, switched on, may chat) and closes the socket when not."""
        if await database_sync_to_async(still_valid)(self.jti):
            self.checked_at = time.monotonic()
            return True
        await self.close(code=CLOSE_NOT_SIGNED_IN)
        return False

    async def _sign_in(self, ticket):
        token = await database_sync_to_async(redeem_ticket)(ticket)
        if token is None:
            await self.close(code=CLOSE_NOT_SIGNED_IN)
            return
        self.user_id, self.jti = token.user_id, token.jti
        self.checked_at = time.monotonic()
        await self.channel_layer.group_add(group_name(self.user_id), self.channel_name)
        count = await database_sync_to_async(lambda: unread_count(token.user))()
        await self.send_json({"type": "ready", "unread_count": count})

    async def chat_event(self, message):
        if time.monotonic() - self.checked_at > RECHECK_SECONDS and not await self._still_allowed():
            return  # no longer allowed: nothing more is sent
        await self.send_json(message["event"])

    async def disconnect(self, code):
        if self._guard:
            self._guard.cancel()
        if self.user_id is not None:
            await self.channel_layer.group_discard(group_name(self.user_id), self.channel_name)
