from django.contrib.auth.base_user import BaseUserManager


class UserManager(BaseUserManager):
    """Creates users in the `users` table (admins, vendors, staff, sub-admins and customers share it)."""

    def create_user(self, email: str, password: str | None = None, **fields):
        if not email:
            raise ValueError("An email address is required")
        user = self.model(email=self.normalize_email(email), **fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str | None = None, **fields):
        fields.setdefault("user_type", "admin")
        return self.create_user(email, password, **fields)
