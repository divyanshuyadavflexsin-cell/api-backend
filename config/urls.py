from django.conf import settings
from django.urls import include, path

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
    from django.conf.urls.static import static

    urlpatterns += static("/images/", document_root=settings.UPLOAD_ROOT)
    urlpatterns += static("/storage/store_documents/", document_root=settings.UPLOAD_ROOT / "store_documents")
    urlpatterns += static("/storage/documents/", document_root=settings.UPLOAD_ROOT / "documents")
    from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

    urlpatterns += [
        path("api/schema", SpectacularAPIView.as_view(), name="schema"),
        path("api/docs", SpectacularSwaggerView.as_view(url_name="schema")),
    ]
