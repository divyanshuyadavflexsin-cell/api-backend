from django.conf import settings
from django.urls import include, path, re_path
from django.views.static import serve

# Same prefix as the Laravel API, so the Next.js admin only changes a base URL.
urlpatterns = [
    path("api/v1/", include("apps.common.urls")),
    path("api/v1/", include("apps.authn.urls")),
    path("api/v1/", include("apps.catalog.urls")),
    path("api/v1/", include("apps.uploads.urls")),
    path("api/v1/", include("apps.accounts.urls")),
    path("api/v1/", include("apps.vendors.urls")),
    path("api/v1/", include("apps.orders.urls")),
    path("api/v1/", include("apps.payments.urls")),
    path("api/v1/", include("apps.subscriptions.urls")),
    path("api/v1/", include("apps.cms.urls")),
    path("api/v1/", include("apps.dashboard.urls")),
    path("api/v1/", include("apps.mailing.urls")),
    path("api/v1/", include("apps.locations.urls")),
    path("api/v1/", include("apps.promotions.urls")),
    path("api/v1/", include("apps.shopping.urls")),
    path("api/v1/", include("apps.chat.urls")),
    path("api/v1/", include("apps.notifications.urls")),
]

if settings.DEBUG:
    from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

    urlpatterns += [
        path("api/schema", SpectacularAPIView.as_view(), name="schema"),
        path("api/docs", SpectacularSwaggerView.as_view(url_name="schema")),
    ]

# Uploaded pictures and papers. A web server (Apache/nginx alias) should serve these in production; where there is none,
# SERVE_UPLOADS=true lets Django do it (always on in development). Django's `serve` refuses paths outside the folder.
if settings.DEBUG or settings.SERVE_UPLOADS:
    for prefix, folder in (
        ("images", settings.UPLOAD_ROOT),
        ("storage/store_documents", settings.UPLOAD_ROOT / "store_documents"),
        ("storage/documents", settings.UPLOAD_ROOT / "documents"),
    ):
        urlpatterns.append(re_path(rf"^{prefix}/(?P<path>.*)$", serve, {"document_root": folder}))
