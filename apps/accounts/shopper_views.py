# ruff: noqa: E501
"""Customer account endpoints of the storefront (Phase 2): sign up, sign in, profile, phone and e-mail proof.

Who may call what:
- `user_login`, `user_signup`, `verify_email`, `send_otp`, `verify_mobile_otp`, `profile-edit-status` are used before a
  shopper is signed in, so they are public, rate limited, and (for the phone ones) restricted in `mobile_otp`;
- `my_profile`, `edit_profile`, `upload/profile-image` need a signed-in account and only ever touch THAT account.
"""

import hmac

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.authn import password_reset
from apps.authn.policy import AUTHENTICATED, PUBLIC, can
from apps.common.api import fail, ok
from apps.common.messages import language_of, required, say
from apps.common.storefront import PublicStorefrontView, ascii_int, body, clean_text, country_id, language_id, value

from . import customer_email, mobile_otp
from . import shopper_services as service
from .models import User
from .people import PersonError
from .shopper_input import (
    InputError,
    parse_email_only,
    parse_phone,
    parse_profile,
    parse_signup,
)


def _lang(request) -> str:
    return language_of(value(request, "language_code", "en"))


def _said(error: Exception, language: str) -> Response:
    return fail(say(str(error), language))


class _Public(APIView):
    """Used before sign-in: no account is needed, so it is rate limited per client address instead."""

    policy = PUBLIC
    authentication_classes: list = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"


class ShopperLoginView(_Public):
    """POST user_login {email, password, unique_id?, device_type?, device_token?}."""

    def post(self, request):
        data, language = body(request), _lang(request)
        email, password = data.get("email"), data.get("password")
        if not isinstance(email, str) or not email.strip():
            return Response({"success": False, "message": required("email", language), "code": 200})
        try:
            validate_email(email.strip())
        except DjangoValidationError:
            msg = (
                "The email must be a valid email address."
                if language == "en"
                else "El correo electrónico debe ser válido."
            )
            return Response({"success": False, "message": msg, "code": 200})
        if not isinstance(password, str) or not password:
            return Response({"success": False, "message": required("password", language), "code": 200})
        if len(password) > 256 or clean_text(password) != password or clean_text(email) != email:
            return fail(say(service.BAD_LOGIN, language))  # cannot be a real password (or hashed): same answer as wrong
        try:
            user = service.check_credentials(email.strip(), password, request.META.get("REMOTE_ADDR", ""))
        except service.AccountError as error:
            return _said(error, language)
        if user.status == 0:
            return Response(
                {
                    "status": False,
                    "message": say(service.NOT_ACTIVE, language),
                    "is_account_activate": "1" if user.is_account_activate else "0",
                    "code": 200,
                }
            )
        token, expires_at = service.sign_in(user, request, {**data, "unique_id": clean_text(data.get("unique_id"))})
        return Response(service.login_payload(user, token, expires_at))


class ShopperSignupView(_Public):
    """POST user_signup: creates an inactive customer and sends the confirmation code."""

    throttle_scope = "signup"

    def post(self, request):
        language = _lang(request)
        try:
            parsed = parse_signup(body(request), language)
            service.sign_up(parsed, country_id=country_id(request), language_id=language_id(request), language=language)
        except (InputError, service.AccountError) as error:
            return _said(error, language)
        return ok(
            say("User has been created successfully. Please check you email for the verification code.", language)
        )


class VerifyEmailView(_Public):
    """POST verify_email {email}: tells whether the address is registered and, if so, e-mails a code.

    The app's sign-up and vendor flows are built on the `mail_exists` answer, so it is kept; the cost of that (anyone
    can ask whether an address is registered) is limited with a strict rate limit and one code a minute per address."""

    throttle_scope = "mail"

    def post(self, request):
        language = _lang(request)
        raw = clean_text(body(request).get("email"))
        email = raw.strip() if isinstance(raw, str) else ""
        try:
            validate_email(email)
        except DjangoValidationError:
            message = (
                required("email", language) if not email else say("The email must be a valid email address.", language)
            )
            return Response({"success": False, "message": message}, status=400)  # as Laravel: this one used HTTP 400

        user = User.objects.filter(email__iexact=email, is_deleted=False).first()
        if user is None:
            return Response(
                {"success": True, "mail_exists": 0, "message": say("Email does not exist!", language)}, status=200
            )
        if user.vendor_application_status != "0":
            return Response(
                {
                    "success": True,
                    "mail_exists": 2,
                    "message": say(
                        "Your application to become a Vendor has already been submitted successfully!", language
                    ),
                }
            )
        try:
            password_reset.request_code(user.email, language, purpose="verify")  # also holds the one-a-minute rule
        except password_reset.ResetError as error:
            return _said(error, language)
        return Response(
            {
                "status": True,
                "message": say("Verification OTP has been sent to your email.", language),
                "mail_exists": 1,
                "user_id": user.pk,
                "email": user.email,
                "code": 200,
            }
        )


# ---- the signed-in shopper ----------------------------------------------------------------------------------------


class MyProfileView(APIView):
    """GET or POST my_profile: the signed-in customer's own details."""

    policy = AUTHENTICATED

    def _answer(self, request):
        language = _lang(request)
        return Response(
            {
                "status": True,
                "message": say("User profile get successfully", language),
                "record": service.profile_record(request.user),
                "code": 200,
            }
        )

    def get(self, request):
        return self._answer(request)

    def post(self, request):
        return self._answer(request)


class EditProfileView(APIView):
    """POST edit_profile. One URL, four jobs, chosen by what the page sends (as Laravel):

    only `email` -> a code goes to the new address; only `mobile` -> a code goes to the new number;
    only `profile_image` -> the picture changes; otherwise -> names, birthday, gender (and picture) change."""

    policy = AUTHENTICATED
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "profile"

    def post(self, request):
        user, data, language = request.user, body(request), _lang(request)
        names = "first_name" in data or "last_name" in data
        has_file = "profile_image" in request.FILES
        picture_key = has_file or "profile_image" in data  # which of the four jobs this is (as Laravel: key present)
        changed = has_file or ("profile_image" in data and not self._is_current_picture(user, data["profile_image"]))
        try:
            if "email" in data and not names and not picture_key:
                return self._start_email_change(user, data, language)
            if "mobile" in data and not names and not picture_key:
                return self._start_mobile_change(user, data, language)
            if picture_key and not names:
                if changed:
                    service.set_picture(user, self._picture(request, language))
                return Response(
                    {
                        "status": True,
                        "message": say("Profile picture has been updated successfully.", language),
                        "image_name": user.image_name,
                        "dir_name": user.dir_name or "",
                        "profile_image": service.avatar_url(user),
                        "code": 200,
                    }
                )
            parsed = parse_profile(data, language)
            picture = self._picture(request, language) if changed else None
        except (InputError, service.AccountError, PersonError) as error:
            return _said(error, language)
        service.update_profile(user, parsed, picture)
        service.mail_profile_updated(user, language)
        return Response(
            {
                "status": True,
                "message": say("Profile has been updated successfully.", language),
                "record": service.profile_record(user),
                "code": 200,
            }
        )

    @staticmethod
    def _is_current_picture(user, sent) -> bool:
        """The page posts back what `my_profile` gave it (the current picture, or the default icon, or nothing) on every
        save of the form. That is "no change", not a new picture to validate."""
        if sent in (None, ""):
            return True
        text = str(sent).strip()
        default_icon = f"{settings.PUBLIC_FILES_BASE_URL.rstrip('/')}/images/default-user-icon.jpg"
        return text in (service.avatar_url(user), default_icon)

    def _picture(self, request, language: str):
        upload = request.FILES.get("profile_image")
        if upload is not None:
            saved = service.save_picture(upload)
            return saved["image_name"], saved["dir_name"]
        picture = service.own_picture(body(request).get("profile_image"))
        if picture is None:
            raise InputError(say("Invalid profile image URL.", language))
        return picture

    def _start_email_change(self, user, data, language):
        email = parse_email_only(data, language)
        customer_email.request_own_change(user, email, language)
        return Response(
            {
                "status": True,
                "message": say("OTP has been sent to your requested email address.", language),
                "user_id": user.pk,
                "change_email": True,
                "code": 200,
            }
        )

    def _start_mobile_change(self, user, data, language):
        calling_code, mobile = parse_phone(data, language)
        row_id, channel = mobile_otp.send_code(target=user, calling_code=calling_code, mobile=mobile, language=language)
        return Response(
            {
                "status": True,
                "id": row_id,
                "change_mobile": True,
                "message": say(
                    "OTP has been sent to your requested mobile number."
                    if channel == "sms"
                    else "Your otp has been sent to your email.",
                    language,
                ),
                "code": 200,
            }
        )


class ProfileImageUploadView(APIView):
    """POST upload/profile-image (multipart `document`): stores a profile picture for the signed-in shopper.

    The storefront used the store-document upload for this, which is for vendors and needs a store permission."""

    policy = AUTHENTICATED
    parser_classes = [MultiPartParser, FormParser]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "upload"

    def post(self, request):
        upload = request.FILES.get("document") or request.FILES.get("profile_image")
        if upload is None:
            return fail(required("document", _lang(request)))
        try:
            saved = service.save_picture(upload)
        except service.AccountError as error:
            return _said(error, _lang(request))
        return ok(
            "Image uploaded successfully.",
            image_name=saved["image_name"],
            dir_name=saved["dir_name"],
            url=service.profile_image_url(saved["image_name"], saved["dir_name"]),
        )


class OwnEmailConfirmView(APIView):
    """POST user/verify/otp {id, email, otp}.

    One URL for two people: a CUSTOMER confirms the new email of their own account (the `id` the page sends is not
    used: Laravel took it from the request, so any signed-in user could aim it at somebody else); an administrator
    confirms it for a customer they manage, and needs the `User Management: EDIT` permission as before."""

    policy = AUTHENTICATED
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "otp"

    def post(self, request):
        data, language = body(request), _lang(request)
        if request.user.user_type == "user":
            if not isinstance(data.get("email"), str) or not data.get("email").strip():
                return fail(required("email", language))
            if not str(data.get("otp") or "").strip():
                return fail(required("otp", language))
            try:
                customer_email.confirm_own_change(
                    request.user, clean_text(data["email"]), clean_text(str(data["otp"])), language, request.auth
                )
            except PersonError as error:
                return _said(error, language)
            return ok(say("Email has been updated Succesfully. Thanks!", language))
        if not can(request.user, "User Management", "EDIT"):
            raise PermissionDenied
        from .customer_views import CustomerEmailConfirmView

        return CustomerEmailConfirmView().post(request)


# ---- phone proof (shopper profile and vendor sign-up) ---------------------------------------------------------------


def _phone_target(view: PublicStorefrontView, data) -> User | None:
    """The account a phone code is for: the signed-in shopper themself; a guest may only name a never-activated one."""
    if view.shopper is not None:
        return view.shopper
    user_id, email = ascii_int(data.get("user_id")), clean_text(data.get("email"))
    found = None
    if user_id:
        found = User.objects.filter(pk=user_id).first()
    elif isinstance(email, str) and email.strip():
        found = User.objects.filter(email__iexact=email.strip()).first()
    return found if found is not None and mobile_otp.may_act_without_login(found) else None


class SendOtpView(PublicStorefrontView):
    """POST send_otp {calling_code, mobile, user_id? | email?}: texts a code to the number."""

    throttle_scope = "otp"

    def post(self, request):
        data, language = body(request), _lang(request)
        try:
            calling_code, mobile = parse_phone(data, language)
        except InputError as error:
            return _said(error, language)
        target = _phone_target(self, data)
        if target is None:
            return fail(say("Something went wrong.", language))
        try:
            row_id, channel = mobile_otp.send_code(
                target=target, calling_code=calling_code, mobile=mobile, language=language
            )
        except PersonError as error:
            return _said(error, language)
        message = (
            "Your otp has been sent to your mobile number."
            if channel == "sms"
            else "Your otp has been sent to your email."
        )
        return Response({"status": True, "id": row_id, "message": say(message, language), "code": 200})


class VerifyMobileOtpView(PublicStorefrontView):
    """POST verify_mobile_otp {id, otp}: confirms the number and makes it the account's number."""

    throttle_scope = "otp"

    def post(self, request):
        data, language = body(request), _lang(request)
        if data.get("id") in (None, ""):
            return fail(required("id", language))
        if data.get("otp") in (None, ""):
            return fail(required("otp", language))
        try:
            mobile_otp.confirm_code(row_id=data["id"], code=clean_text(str(data["otp"])), actor=self.shopper)
        except PersonError as error:
            return _said(error, language)
        return ok(say("Your otp has been verified  successfully.", language))


class ProfileEditStatusView(PublicStorefrontView):
    """POST profile-edit-status {email, tkn, profile_update_status}: the one-time "edit your profile" link of a vendor.

    The link holds a token. Checking it against an EMPTY token (a vendor who never got one) used to pass; it is now
    refused, and the comparison no longer leaks the token through timing."""

    throttle_scope = "otp"

    def post(self, request):
        data, language = body(request), _lang(request)
        email, token = clean_text(data.get("email")), clean_text(data.get("tkn"))
        status = str(data.get("profile_update_status", ""))
        user = (
            User.objects.filter(email__iexact=email.strip()).first()
            if isinstance(email, str) and email.strip()
            else None
        )
        valid = (
            user is not None
            and isinstance(token, str)
            and bool(token)
            and bool(user.prfl_edit_tkn)
            and hmac.compare_digest(user.prfl_edit_tkn.encode(), token.encode())
        )
        base = {"code": 200, "language_code": language}
        if valid and status == "0":
            User.objects.filter(pk=user.pk).update(prfl_edit_tkn_sts=False)  # block further editing with this link
            return Response(
                {"status": True, "message": "Token status changed successfully!", "profile_status": "0", **base}
            )
        if valid and status == "1":
            return Response(
                {
                    "status": True,
                    "message": "Profile is editable!",
                    "profile_status": "1" if user.prfl_edit_tkn_sts else "0",
                    **base,
                }
            )
        return Response(
            {
                "status": False,
                "message": "Authentication failed, please check and try again later!",
                "profile_status": "0",
                **base,
            }
        )
