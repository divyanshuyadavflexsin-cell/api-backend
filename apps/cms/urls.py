from django.urls import path

from . import cms_views as views

urlpatterns = [
    path("cms", views.CmsListView.as_view()),
    path("cms/public", views.CmsPublicView.as_view()),
    path("cms/create", views.CmsCreateView.as_view()),
    path("cms/update/<int:page_id>", views.CmsUpdateView.as_view()),
    path("cms/activate/<int:page_id>", views.CmsActivateView.as_view()),
    path("cms/destroy/<int:page_id>", views.CmsDestroyView.as_view()),
]
