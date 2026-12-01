from django.urls import path

from .consumers import NotificationConsumer, PartChatConsumer


websocket_urlpatterns = [
    path("ws/notifications/", NotificationConsumer.as_asgi(), name="ws_notifications"),
    path("ws/part-chat/<int:part_request_id>/", PartChatConsumer.as_asgi(), name="ws_part_chat"),
]
