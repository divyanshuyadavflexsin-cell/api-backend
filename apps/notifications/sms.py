"""Sending a text message (Laravel: Twilio called inline in six controllers, errors swallowed or echoed to the client).

One place, one rule set:
- `send_sms` never raises and never returns the provider's error text (Laravel echoed `$err->getMessage()` to the
  caller, which can contain account details);
- every number is capped per hour, so an anonymous caller cannot use us to text a stranger over and over (SMS pumping
  is paid per message);
- the gateway is configurable: `ConsoleSmsGateway` (logs, for development and tests) or Twilio.
"""

import logging
import re
from typing import Protocol

import requests
from django.conf import settings
from django.utils.module_loading import import_string

from apps.common.attempts import bump

logger = logging.getLogger(__name__)

MAX_PER_NUMBER_PER_HOUR = 5
_DIGITS = re.compile(r"^[0-9]{8,15}$")


class SmsError(Exception):
    """The provider refused or could not be reached."""


class SmsGateway(Protocol):
    def send(self, to: str, body: str) -> None: ...


class ConsoleSmsGateway:
    """The default while no SMS provider is set up: writes the message to the log (number masked), sends nothing.

    It reports the message as NOT delivered, so a code that has to reach a person (the phone proof) goes to their
    e-mail address instead (SMTP) and the answer says "sent to your email", not "sent to your mobile number"."""

    def send(self, to: str, body: str) -> None:
        logger.info("SMS (console gateway) to ***%s: %s", to[-4:], body)
        raise SmsError("no SMS provider is configured")


class TwilioSmsGateway:
    """Twilio's REST API with a timeout. The credentials come from the environment, never from code."""

    def send(self, to: str, body: str) -> None:
        sid, token, sender = settings.TWILIO_SID, settings.TWILIO_TOKEN, settings.TWILIO_NUMBER
        if not (sid and token and sender):
            raise SmsError("Twilio is not configured")
        try:
            response = requests.post(
                f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                data={"To": f"+{to}", "From": sender, "Body": body},
                auth=(sid, token),
                timeout=10,
            )
        except requests.RequestException as error:
            raise SmsError(type(error).__name__) from None
        if response.status_code >= 300:
            raise SmsError(f"HTTP {response.status_code}")


def normalise(calling_code: str | None, mobile: str | None) -> str | None:
    """ "+91" and "98765 43210" give "919876543210". None when it cannot be a real phone number."""
    digits = re.sub(r"\D", "", f"{calling_code or ''}{mobile or ''}")
    return digits if _DIGITS.match(digits) else None


def send_sms(calling_code: str | None, mobile: str | None, body: str) -> bool:
    """True when the message was handed to the gateway. Never raises."""
    number = normalise(calling_code, mobile)
    if number is None:
        return False
    sent = bump(f"sms-sent:{number}", 3600)
    if sent > MAX_PER_NUMBER_PER_HOUR:
        logger.warning("SMS to ***%s refused: hourly cap reached", number[-4:])
        return False
    gateway: SmsGateway = import_string(settings.SMS_GATEWAY)()
    try:
        gateway.send(number, body)
    except SmsError as error:
        logger.warning("SMS to ***%s failed: %s", number[-4:], error)
        return False
    return True
