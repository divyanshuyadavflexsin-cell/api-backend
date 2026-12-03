from django.urls import path

from . import follow_views as follows
from . import onboarding_views as onboarding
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
    # Vendor onboarding (storefront Phase 6)
    path("vendor-signup-panama-web", onboarding.PanamaWebSignupView.as_view()),
    path("vendor-signup-india-web", onboarding.IndiaWebSignupView.as_view()),
    path("vendor/signup", onboarding.VendorSignupView.as_view()),
    path("vendor/panama_signup", onboarding.PanamaSignupView.as_view()),
    path("vendor-signup-details", onboarding.SignupDetailsView.as_view()),
    path("vendor-legal-name/verify", onboarding.LegalNameView.as_view()),
    path("verify/ifsc", onboarding.VerifyIfscView.as_view()),
    path("vendor-document-upload", onboarding.DocumentUploadView.as_view()),
    path("get-documents", onboarding.DocumentListView.as_view()),
    path("delete-document", onboarding.DocumentDeleteView.as_view()),
    path("vendor/save_user_details", onboarding.SavePanamaDetailsView.as_view()),
    path("vendor/india/save_user_details", onboarding.SaveIndiaDetailsView.as_view()),
    path("vendor/panama/user_details", onboarding.PanamaDetailsView.as_view()),
    path("vendor/india/user_details", onboarding.IndiaDetailsView.as_view()),
    # Storefront: follow a store (Phase 5)
    path("store/follow", follows.StoreFollowView.as_view()),
    path("store/unfollow", follows.StoreUnfollowView.as_view()),
    path("store/follow-status", follows.StoreFollowStatusView.as_view()),
    path("user/followed-stores", follows.FollowedStoresView.as_view()),
]
