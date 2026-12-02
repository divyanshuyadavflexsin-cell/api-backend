import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")
django_application = get_asgi_application()  # (must run before anything imports models)

try:
    from channels.routing import ProtocolTypeRouter

    from apps.chat.routing import socket_application

    application = ProtocolTypeRouter({"http": django_application, "websocket": socket_application()})
except ImportError:  # the live chat packages are not installed: plain HTTP only, the chat polls
    application = django_application
