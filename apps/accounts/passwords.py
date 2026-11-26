"""Password checks. Laravel stored bcrypt hashes as `$2y$...`, which Django's own hashers do not recognise."""

import bcrypt
from django.contrib.auth.hashers import check_password as django_check_password

LEGACY_PREFIXES = ("$2y$", "$2a$", "$2b$")


def check_password(stored: str | None, raw: str) -> bool:
    if not stored or not raw:
        return False
    if stored.startswith(LEGACY_PREFIXES):
        # PHP calls the bcrypt version "2y"; it is identical to "2b" apart from the name.
        try:
            return bcrypt.checkpw(raw.encode(), ("$2b$" + stored[4:]).encode())
        except ValueError:  # a malformed hash must not crash the login
            return False
    return django_check_password(raw, stored)
