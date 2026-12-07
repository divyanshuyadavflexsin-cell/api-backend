from rest_framework.views import APIView

from apps.authn.policy import PANEL_USER
from apps.common.api import fail, ok
from apps.common.files import profile_image_url

from .account_profile import ProfileError, parse_profile_input, update_own_profile


class OwnProfileView(APIView):
    """POST account/profile: the signed-in user changes their own name and picture, and nobody else's.

    Any panel user may call it (a role cannot be given or taken away from your own profile); the person changed is
    always `request.user`, so there is no id to tamper with."""

    policy = PANEL_USER

    def post(self, request):
        try:
            saved = update_own_profile(request.user, parse_profile_input(request.data))
        except ProfileError as error:
            return fail(str(error))
        return ok(
            "Profile updated successfully.",
            profile={**saved, "profile_image": profile_image_url(saved["image_name"], saved["dir_name"])},
        )
