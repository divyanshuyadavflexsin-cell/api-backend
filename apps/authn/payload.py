"""The login response, as the Laravel `ApiController@login` built it. The admin reads these exact keys."""

import json
from datetime import datetime

from apps.accounts.models import Role, StaffMember, Subadmin, User
from apps.common.files import profile_image_url
from apps.vendors.models import AccountHolderInformation, UserBusinessDetail


def role_permissions(user: User) -> list:
    """The permission list of the user's role (stored as JSON text). Empty when there is no role."""
    if not user.role:
        return []
    role = Role.objects.filter(pk=user.role).only("permission").first()
    try:
        return json.loads(role.permission) if role and role.permission else []
    except ValueError:
        return []


def _profile(user: User) -> dict:
    """Name, picture and so on come from different tables depending on the kind of user."""
    out = {
        "first_name": user.first_name,
        "last_name": user.last_name,
        "dob": None,
        "gender": None,
        "mobile": None,
        "image_name": None,
        "dir_name": None,
        "employee_position": None,
        "employee_position_name": None,
    }
    if user.user_type == "staff":
        staff = StaffMember.objects.filter(user=user, is_deleted=False).order_by("id").first()
        if staff:
            for key in out:
                out[key] = getattr(staff, key)
    elif user.user_type == "supplier":
        out.update(
            gender=user.gender,
            dob=user.dob,
            mobile=user.mobile,
            image_name=user.image_name,
            dir_name=user.dir_name,
        )
        verification = AccountHolderInformation.objects.filter(user=user).order_by("id").first()
        business = UserBusinessDetail.objects.filter(user=user).order_by("id").first()
        if verification:
            out["dob"] = out["dob"] or verification.dob
            out["mobile"] = out["mobile"] or verification.mobile
        if business:
            out["mobile"] = out["mobile"] or business.mobile
    elif user.user_type == "sub_admin":
        sub = Subadmin.objects.filter(user=user, is_deleted=False).order_by("id").first()
        if sub:
            out.update(image_name=sub.image_name, dir_name=sub.dir_name)
    else:
        out.update(image_name=user.image_name, dir_name=user.dir_name)
    return out


def login_payload(user: User, token: str, expires_at: datetime) -> dict:
    profile = _profile(user)
    data = {
        "status": True,
        "user_id": user.pk,
        "first_name": profile["first_name"],
        "last_name": profile["last_name"],
        "email": user.email,
        "country_id": user.country_id,
        "is_account_activate": "1" if user.is_account_activate else "0",  # was enum('1','0'): kept as the text it was
        "user_type": user.user_type,
        "role": user.role,
        "permissions": role_permissions(user),
        "image_name": profile["image_name"],
        "dir_name": profile["dir_name"],
        "profile_image": profile_image_url(profile["image_name"], profile["dir_name"]),
        "access_token": token,
        "token_type": "Bearer",
        "expires_at": expires_at.strftime("%Y-%m-%d %H:%M:%S"),
        "code": 200,
    }
    if user.user_type in ("staff", "supplier"):
        data.update(dob=profile["dob"], gender=profile["gender"], mobile=profile["mobile"])
    if user.user_type == "staff":
        data.update(
            employee_position=profile["employee_position"],
            employee_position_name=profile["employee_position_name"],
        )
    return data
