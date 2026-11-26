import logging

from django.db import connection
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.policy import PUBLIC

logger = logging.getLogger(__name__)


class HealthView(APIView):
    """Liveness and database check for load balancers and deploys. Public by design."""

    policy = PUBLIC
    authentication_classes: list = []

    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except Exception:
            # Log the detail server-side. Never return exception text to the client
            # (the Laravel API did this in 87 places).
            logger.exception("Health check: database unavailable")
            body = {"status": False, "message": "Database unavailable.", "code": 503}
            return Response(body, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({"status": True, "message": "OK", "code": 200})
