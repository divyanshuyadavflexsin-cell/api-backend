from django.urls import path

from . import inbox_views

urlpatterns = [
    path("notification/list", inbox_views.NotificationListView.as_view()),
    path("get-notifications", inbox_views.NotificationListView.as_view()),
    path("notification/update", inbox_views.NotificationUpdateView.as_view()),
]
