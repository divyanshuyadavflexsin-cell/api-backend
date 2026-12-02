from django.urls import path

from . import views

urlpatterns = [
    path("chat/contacts", views.ContactsView.as_view()),
    path("chat/socket-ticket", views.SocketTicketView.as_view()),
    path("chat/unread-count", views.UnreadCountView.as_view()),
    path("chat/conversations", views.ConversationListView.as_view()),
    path("chat/conversations/start", views.StartConversationView.as_view()),
    path("chat/conversations/<int:conversation_id>/messages", views.MessagesView.as_view()),
    path("chat/conversations/<int:conversation_id>/seen", views.SeenView.as_view()),
]
