from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.views import APIView

from apps.authn.policy import PANEL_USER
from apps.common.api import fail, ok
from apps.common.files import stored_file_url

from .storage import UploadError, save_image


class ImageUploadView(APIView):
    """POST upload/image (multipart, field `document`): stores a picture and returns its name, folder and URL."""

    # Any signed-in panel user: pictures are uploaded from many forms, each saved under its own permission.
    policy = PANEL_USER
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        upload = request.FILES.get("document")
        if upload is None:
            return fail("The document field is required.")
        try:
            saved = save_image(upload)
        except UploadError as error:
            return fail(str(error))
        return ok("Image uploaded successfully.", url=stored_file_url(saved["image_name"], saved["dir_name"]), **saved)
