"""Product review endpoints of the storefront (Phase 5). Signed-in shoppers, about products they received."""

from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.authn.policy import AUTHENTICATED
from apps.common.api import fail
from apps.common.messages import language_of, required, say
from apps.common.storefront import ascii_int, body, clean_text, language_id, positive_int, value

from . import review_selectors as reads
from . import review_services as service


def _text(raw, limit: int) -> str | None:
    text = clean_text(raw).strip() if isinstance(raw, str) else ""
    return text[:limit] if text else None


class _Review(APIView):
    policy = AUTHENTICATED
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "storefront"


class UserProductReviewView(_Review):
    """GET get/user_review/{product_id}?items_per_page=&page= : the shopper's reviews of a product they bought."""

    def get(self, request, product_id: int):
        language = language_of(value(request, "language_code", "en"))
        lang = language_id(request)
        item = reads.bought_item(request.user, product_id)
        if item is None:
            return Response(
                {
                    "status": False,
                    "review_status": False,
                    "message": say("User did not purchase this product", language),
                    "code": 200,
                }
            )
        per_page = positive_int(value(request, "items_per_page"), 10, 100)
        page = positive_int(value(request, "page"), 1, 100_000)
        reviews, total = reads.my_reviews(
            request.user, product_id, lang, per_page=per_page, offset=(page - 1) * per_page
        )
        user = request.user
        return Response(
            {
                "status": True,
                "review_status": True,
                "total_counts": total,
                "username": f"{user.first_name or ''} {user.last_name or ''}".strip(),
                "userimage": user.image_name,
                "category_features": reads.category_features(product_id, lang),
                "order_detail": reads.order_detail(item, lang),
                "reviews": reviews,
                "code": 200,
            }
        )


class AddProductReviewView(_Review):
    """POST product/review/add {product_id, title, description, rating, username, image[], video[], feature_rating[],
    review_id?}: adds the review, or updates the shopper's own one."""

    def post(self, request):
        data, language = body(request), language_of(value(request, "language_code", "en"))
        for field in ("title", "description", "rating", "product_id", "username"):
            if data.get(field) in (None, "", [], {}):
                return fail(required(field.replace("_", " "), language))
        product_id = ascii_int(data.get("product_id"))
        if not product_id:
            return fail(say("The product id must be an integer.", language))
        rating = service.clean_rating(data.get("rating"))
        if rating is None:
            return fail(say("The rating must be a whole number from 1 to 5.", language))
        title = _text(data.get("title"), service.MAX_TITLE + 1)
        description = _text(data.get("description"), service.MAX_TEXT + 1)
        username = _text(data.get("username"), service.MAX_USERNAME + 1)
        if not title or not description or not username:
            return fail(required("title" if not title else "description" if not description else "username", language))
        if len(title) > service.MAX_TITLE:
            return fail(say("The title may not be greater than 255 characters.", language))
        if len(description) > service.MAX_TEXT:
            return fail(say("The description may not be greater than 5000 characters.", language))
        if len(username) > service.MAX_USERNAME:
            return fail(say("The username may not be greater than 100 characters.", language))
        images, videos = service.clean_links(data.get("image")), service.clean_links(data.get("video"))
        features = service.clean_features(data.get("feature_rating"))
        if images is None or videos is None:
            return fail(say("The photo or video links are not valid.", language))
        if features is None:
            return fail(say("The feature ratings are not valid.", language))
        review_id = ascii_int(data.get("review_id")) if data.get("review_id") not in (None, "") else None
        if data.get("review_id") not in (None, "") and not review_id:
            return fail(say("Review not found.", language))
        try:
            added = service.save_review(
                request.user,
                product_id=product_id,
                language_id=language_id(request),
                title=title,
                description=description,
                rating=rating,
                username=username,
                images=images,
                videos=videos,
                features=features,
                review_id=review_id,
            )
        except service.ReviewError as error:
            return fail(say(str(error), language))
        message = "Review has been added successfully." if added else "Review has been updated successfully."
        return Response({"status": True, "message": say(message, language), "code": 200})
