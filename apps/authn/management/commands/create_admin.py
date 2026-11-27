from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import User
from apps.locations.models import Country

MIN_PASSWORD = 10


class Command(BaseCommand):
    help = (
        "Creates the first admin of a new installation. The password is typed at a prompt (it is never an argument, "
        "so it stays out of the shell history). An existing user is never changed."
    )

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--first-name", required=True)
        parser.add_argument("--last-name", default="")
        parser.add_argument("--country", type=int, default=2, help="1 India, 2 Panama (needs the reference data)")

    def handle(self, *args, email, first_name, last_name, country, **options):
        email = email.strip().lower()
        if "@" not in email:
            raise CommandError("That does not look like an email address.")
        if User.objects.filter(email__iexact=email).exists():
            raise CommandError("A user with this email already exists; nothing was changed.")
        if not Country.objects.filter(pk=country).exists():
            raise CommandError("That country does not exist. Run: python manage.py loaddata reference_data")
        password = self._password()
        user = User(
            email=email,
            first_name=first_name.strip(),
            last_name=last_name.strip(),
            user_type="admin",
            status=1,
            country_id=country,
        )
        user.set_password(password)
        user.save()
        self.stdout.write(f"Created the admin {email} (country {country}).")

    def _password(self) -> str:
        first = getpass("Password: ")
        if first != getpass("Password (again): "):
            raise CommandError("The two passwords are not the same.")
        if len(first) < MIN_PASSWORD:
            raise CommandError(f"The password needs at least {MIN_PASSWORD} characters.")
        try:
            validate_password(first)
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from None
        return first
