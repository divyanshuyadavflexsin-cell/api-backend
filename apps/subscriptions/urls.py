from django.urls import path

from . import membership_views as member
from . import plan_views

urlpatterns = [
    path("admin/plans", plan_views.ActivePlansView.as_view()),
    path("admin/get-all-plans", plan_views.AllPlansView.as_view()),
    path("admin/add-plan", plan_views.AddPlanView.as_view()),
    path("admin/update-plan", plan_views.UpdatePlanView.as_view()),
    path("admin/subscription", member.SubscribeView.as_view()),
    path("admin/update-subscription", member.UpdateSubscriptionView.as_view()),
    path("admin/cancel-subscription", member.CancelSubscriptionView.as_view()),
    path("admin/cancel-planned-plan-change", member.CancelPlannedChangeView.as_view()),
    path("admin/subscription-list", member.SubscriptionListView.as_view()),
    path("admin/current-subscription", member.CurrentSubscriptionView.as_view()),
    path("admin/upcoming-plan", member.UpcomingPlanView.as_view()),
    path("admin/subscription-preview", member.SubscriptionPreviewView.as_view()),
]
