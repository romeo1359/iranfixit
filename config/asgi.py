"""ASGI entry point for HTTP and authenticated real-time notifications."""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

from django.core.asgi import get_asgi_application

django_asgi_app = get_asgi_application()

from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator

from repairs.routing import websocket_urlpatterns
from saas.tenant_routing import RoleAwareTenantASGIMiddleware

application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        "websocket": AllowedHostsOriginValidator(
            AuthMiddlewareStack(RoleAwareTenantASGIMiddleware(URLRouter(websocket_urlpatterns)))
        ),
    }
)
