from django.urls import path

from . import store_views as stores
from .vendor_views import (
    VendorCommentStatusView,
    VendorCommentsView,
    VendorDetailView,
    VendorListView,
    VendorMoreInfoView,
    VendorRoleView,
    VendorStatusView,
)

urlpatterns = [
    path("store/list", stores.StoreListView.as_view()),
    path("store/create", stores.StoreCreateView.as_view()),
    path("store/update/<int:store_id>", stores.StoreUpdateView.as_view()),
    path("store/add-in-draft", stores.StoreDraftView.as_view()),
    path("store/delete/<int:store_id>", stores.StoreDeleteView.as_view()),
    path("store/upload-document", stores.StoreDocumentUploadView.as_view()),
    path("store/get-documents", stores.StoreDocumentListView.as_view()),
    path("store/delete-document", stores.StoreDocumentDeleteView.as_view()),
    path("store/reorder-documents", stores.StoreDocumentReorderView.as_view()),
    path("admin/vendors", VendorListView.as_view()),
    path("admin/vendor-details/<int:vendor_id>", VendorDetailView.as_view()),
    path("admin/vendor/updateRole", VendorRoleView.as_view()),
    path("admin/vendor/updateStatus", VendorStatusView.as_view()),
    path("admin/vendor/request-more-info", VendorMoreInfoView.as_view()),
    path("admin/comments", VendorCommentsView.as_view()),
    path("admin/comments/update-status", VendorCommentStatusView.as_view()),
]
