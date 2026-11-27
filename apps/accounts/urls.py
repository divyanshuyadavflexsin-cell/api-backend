from django.urls import path

from . import customer_views, role_views, shopper_views, staff_views, subadmin_views

urlpatterns = [
    # Customer storefront
    path("user_login", shopper_views.ShopperLoginView.as_view()),
    path("user_signup", shopper_views.ShopperSignupView.as_view()),
    path("verify_email", shopper_views.VerifyEmailView.as_view()),
    path("my_profile", shopper_views.MyProfileView.as_view()),
    path("edit_profile", shopper_views.EditProfileView.as_view()),
    path("upload/profile-image", shopper_views.ProfileImageUploadView.as_view()),
    path("send_otp", shopper_views.SendOtpView.as_view()),
    path("verify_mobile_otp", shopper_views.VerifyMobileOtpView.as_view()),
    path("profile-edit-status", shopper_views.ProfileEditStatusView.as_view()),
    path("users", customer_views.CustomerListView.as_view()),
    path("users/<str:kind>", customer_views.CustomerListView.as_view()),
    path("user/update/<int:customer_id>", customer_views.CustomerUpdateView.as_view()),
    path("user/send/otp", customer_views.CustomerEmailCodeView.as_view()),
    path("user/verify/otp", shopper_views.OwnEmailConfirmView.as_view()),
    path("user/status/update", customer_views.CustomerStatusView.as_view()),
    path("user/delete/<int:customer_id>", customer_views.CustomerDeleteView.as_view()),
    path("subadmin/list", subadmin_views.SubadminListView.as_view()),
    path("subadmin/create", subadmin_views.SubadminCreateView.as_view()),
    path("update_subadmin/<int:user_id>", subadmin_views.SubadminUpdateView.as_view()),
    path("subadmin/add-in-draft", subadmin_views.SubadminDraftView.as_view()),
    path("subadmin/delete/<int:user_id>", subadmin_views.SubadminDeleteView.as_view()),
    path("staff/list", staff_views.StaffListView.as_view()),
    path("staff/create", staff_views.StaffCreateView.as_view()),
    path("staff/update/<int:staff_user_id>", staff_views.StaffUpdateView.as_view()),
    path("staff/save-staff_member-in-draft", staff_views.StaffDraftView.as_view()),
    path("staff/delete/<int:staff_user_id>", staff_views.StaffDeleteView.as_view()),
    path("roles", role_views.RoleListView.as_view()),
    path("roles/<int:role_id>", role_views.RoleListView.as_view()),
    path("permission", role_views.PermissionTemplateView.as_view()),
    path("role/create", role_views.RoleCreateView.as_view()),
    path("role/update/<int:role_id>", role_views.RoleUpdateView.as_view()),
    path("role/delete/<int:role_id>", role_views.RoleDeleteView.as_view()),
]
