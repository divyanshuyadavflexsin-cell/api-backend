"""The live chat socket itself. Needs the `channels` package; skipped where it is not installed."""

import pytest

pytest.importorskip("channels")

from asgiref.sync import async_to_sync, sync_to_async  # noqa: E402
from channels.layers import get_channel_layer  # noqa: E402
from channels.routing import URLRouter  # noqa: E402
from channels.testing import WebsocketCommunicator  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.authn.models import AccessToken  # noqa: E402
from apps.authn.tokens import issue_token, read_token  # noqa: E402
from apps.chat import live, tickets  # noqa: E402
from apps.chat.routing import websocket_urlpatterns  # noqa: E402
from apps.chat.tests.test_chat import make, world  # noqa: E402,F401  (the same people and countries: `world` is autouse)

pytestmark = pytest.mark.django_db(transaction=True)  # the socket's own thread must see the rows
application = URLRouter(websocket_urlpatterns)


def ticket_for(user) -> str:
    return tickets.issue_ticket(read_token(issue_token(user)[0]))


async def open_socket(ticket: str) -> WebsocketCommunicator:
    socket = WebsocketCommunicator(application, "/ws/chat/")
    assert (await socket.connect())[0] is True
    await socket.send_json_to({"type": "auth", "ticket": ticket})
    return socket


def push(user, event):
    return get_channel_layer().group_send(live.group_name(user.pk), {"type": "chat.event", "event": event})


def test_a_ticket_opens_the_socket_and_an_event_for_that_person_arrives():
    vendor = make("vendor", "v@example.com")
    ticket = ticket_for(vendor)

    async def scenario():
        socket = await open_socket(ticket)
        assert (await socket.receive_json_from())["type"] == "ready"
        await push(vendor, {"type": "x"})
        assert await socket.receive_json_from() == {"type": "x"}
        await socket.disconnect()

    async_to_sync(scenario)()


def test_someone_else_does_not_receive_it():
    a, b = make("vendor", "a@example.com"), make("vendor", "b@example.com")
    ticket = ticket_for(b)

    async def scenario():
        socket = await open_socket(ticket)
        await socket.receive_json_from()
        await push(a, {"type": "x"})
        assert await socket.receive_nothing(timeout=0.3)
        await socket.disconnect()

    async_to_sync(scenario)()


def test_a_bad_used_or_missing_sign_in_is_refused():
    ticket = ticket_for(make("vendor", "u@example.com"))

    async def scenario():
        bad = await open_socket("not-a-real-ticket-0000000000000000")
        assert (await bad.receive_output())["code"] == 4401
        first = await open_socket(ticket)
        assert (await first.receive_json_from())["type"] == "ready"
        again = await open_socket(ticket)  # the same ticket a second time
        assert (await again.receive_output())["code"] == 4401
        unsigned = WebsocketCommunicator(application, "/ws/chat/")
        await unsigned.connect()
        await unsigned.send_json_to({"type": "ping"})  # anything but signing in first
        assert (await unsigned.receive_output())["code"] == 4401
        await first.disconnect()

    async_to_sync(scenario)()


def test_a_ping_is_answered_and_a_signed_out_session_is_dropped():
    vendor = make("vendor", "p@example.com")
    ticket = ticket_for(vendor)

    async def scenario():
        socket = await open_socket(ticket)
        await socket.receive_json_from()
        await socket.send_json_to({"type": "ping"})
        assert (await socket.receive_json_from())["type"] == "pong"
        await sync_to_async(lambda: AccessToken.objects.filter(user=vendor).update(revoked_at=timezone.now()))()
        await socket.send_json_to({"type": "ping"})
        assert (await socket.receive_output())["code"] == 4401

    async_to_sync(scenario)()


# ------------------------------------------------------------------------------------------------------- security
def test_only_the_listed_origins_may_open_the_socket(settings):
    from apps.chat.routing import socket_application

    settings.CHAT_WS_ALLOWED_ORIGINS = ["https://admin.example.com"]

    async def connects(origin: bytes | None) -> bool:
        headers = [(b"origin", origin)] if origin else []
        socket = WebsocketCommunicator(socket_application(), "/ws/chat/", headers=headers)
        ok, _ = await socket.connect()
        if ok:
            await socket.disconnect()
        return ok

    assert async_to_sync(connects)(b"https://admin.example.com") is True
    assert async_to_sync(connects)(b"https://evil.example.com") is False
    assert async_to_sync(connects)(b"http://admin.example.com") is False  # not the same scheme
    assert async_to_sync(connects)(None) is False  # no origin at all

    settings.CHAT_WS_ALLOWED_ORIGINS = []  # the production default when nothing is set: closed
    assert async_to_sync(connects)(b"https://admin.example.com") is False


def test_an_oversized_or_binary_frame_and_a_flood_close_the_socket(monkeypatch):
    from apps.chat import consumers

    ticket = ticket_for(make("vendor", "big@example.com"))

    async def scenario():
        big = await open_socket(ticket)
        await big.receive_json_from()
        await big.send_to(text_data="x" * (consumers.MAX_FRAME_CHARS + 1))
        assert (await big.receive_output())["code"] == consumers.CLOSE_TOO_BIG
        binary = await open_socket(ticket_for_second)
        await binary.receive_json_from()
        await binary.send_to(bytes_data=b"\x00\x01")
        assert (await binary.receive_output())["code"] == consumers.CLOSE_TOO_BIG

        monkeypatch.setattr(consumers, "MAX_FRAMES_PER_MINUTE", 4)  # the sign-in frame counts
        flood = await open_socket(ticket_for_third)
        await flood.receive_json_from()
        for _ in range(3):
            await flood.send_json_to({"type": "ping"})
            await flood.receive_json_from()
        await flood.send_json_to({"type": "ping"})
        assert (await flood.receive_output())["code"] == consumers.CLOSE_TOO_FAST

    ticket_for_second = ticket_for(make("vendor", "bin@example.com"))
    ticket_for_third = ticket_for(make("vendor", "flood@example.com"))
    async_to_sync(scenario)()


def test_a_silent_connection_is_dropped_and_one_that_never_signs_in_too(monkeypatch):
    from apps.chat import consumers

    monkeypatch.setattr(consumers, "SIGN_IN_SECONDS", 0.2)
    monkeypatch.setattr(consumers, "IDLE_SECONDS", 0.3)
    ticket = ticket_for(make("vendor", "idle@example.com"))

    async def scenario():
        never = WebsocketCommunicator(application, "/ws/chat/")
        await never.connect()
        assert (await never.receive_output(timeout=2))["code"] == consumers.CLOSE_NOT_SIGNED_IN
        silent = await open_socket(ticket)
        await silent.receive_json_from()
        assert (await silent.receive_output(timeout=40))["code"] == consumers.CLOSE_IDLE

    async_to_sync(scenario)()


def test_losing_the_chat_permission_stops_the_news_at_once(monkeypatch):
    from apps.accounts.models import Role
    from apps.chat import consumers

    monkeypatch.setattr(consumers, "RECHECK_SECONDS", 0)  # check on every event
    sub = make("sub_admin", "sub-sec@example.com")
    ticket = ticket_for(sub)

    async def scenario():
        socket = await open_socket(ticket)
        assert (await socket.receive_json_from())["type"] == "ready"
        await push(sub, {"type": "x"})
        assert await socket.receive_json_from() == {"type": "x"}  # allowed: it arrives
        await sync_to_async(lambda: Role.objects.filter(pk=int(sub.role)).update(permission="[]"))()
        await push(sub, {"type": "secret"})
        assert (await socket.receive_output())["code"] == consumers.CLOSE_NOT_SIGNED_IN  # not sent, and dropped

    async_to_sync(scenario)()
