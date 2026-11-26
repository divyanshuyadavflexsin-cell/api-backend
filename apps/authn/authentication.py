from rest_framework import authentication, exceptions

from .tokens import read_token


class BearerTokenAuthentication(authentication.BaseAuthentication):
    """`Authorization: Bearer <token>`, the same header the Laravel API used."""

    keyword = "Bearer"

    def authenticate(self, request):
        header = authentication.get_authorization_header(request).split()
        if not header or header[0].lower() != self.keyword.lower().encode():
            return None  # no credentials: let the permission class answer
        if len(header) != 2:
            raise exceptions.AuthenticationFailed("Invalid token header.")
        stored = read_token(header[1].decode())
        if stored is None or stored.user.is_deleted:
            raise exceptions.AuthenticationFailed("Unauthenticated.")
        return stored.user, stored

    def authenticate_header(self, request):
        return self.keyword
