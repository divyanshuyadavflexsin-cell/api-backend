from channels.routing import URLRouter
from channels.security.websocket import OriginValidator
from django.conf import settings
from django.urls import path

from .consumers import ChatConsumer

websocket_urlpatterns = [path("ws/chat/", ChatConsumer.as_asgi())]


def socket_application():
    """The socket's routes behind the origin check. Sign-in is the ticket (see tickets.py), not a cookie, so a foreign
    page gains nothing from opening the socket; the origin list is a second fence. The admin and the API are on
    different hosts, hence the setting. Read when called, so a test can change it."""
    return OriginValidator(URLRouter(websocket_urlpatterns), settings.CHAT_WS_ALLOWED_ORIGINS)
