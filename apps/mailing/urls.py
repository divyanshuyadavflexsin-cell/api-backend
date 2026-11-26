from django.urls import path

from . import views

urlpatterns = [
    path("mail-templates", views.TemplateListView.as_view()),
    path("mail-templates/all", views.TemplateAllView.as_view()),
    path("mail-templates/<int:template_id>", views.TemplateDetailView.as_view()),
    path("mail-placeholders", views.PlaceholderListView.as_view()),
    path("users-dropdown", views.RecipientOptionsView.as_view()),
    path("send-custom-mail", views.SendCustomMailView.as_view()),
]
