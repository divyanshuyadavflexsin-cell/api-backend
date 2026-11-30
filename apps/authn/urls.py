from django.urls import path

from .password_views import ChangePasswordView, ForgetPasswordView, ResetPasswordView, VerifyOtpView
from .views import LoginView, LogoutView, MeView

urlpatterns = [
    path("login", LoginView.as_view()),
    path("logout", LogoutView.as_view()),
    path("me", MeView.as_view()),
    path("forget_password", ForgetPasswordView.as_view()),
    path("verify_otp", VerifyOtpView.as_view()),
    path("reset_password", ResetPasswordView.as_view()),
    path("change_password", ChangePasswordView.as_view()),
]
