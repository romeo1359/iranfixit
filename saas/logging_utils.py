from __future__ import annotations

import contextvars
import uuid

from .context import get_current_organization_id


_request_id = contextvars.ContextVar("request_id", default="-")
_request_path = contextvars.ContextVar("request_path", default="-")
_request_user_id = contextvars.ContextVar("request_user_id", default="-")


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


def set_request_context(*, request_id: str, path: str, user_id: str | int | None):
    token_id = _request_id.set(request_id or "-")
    token_path = _request_path.set(path or "-")
    token_user = _request_user_id.set(str(user_id or "-"))
    return token_id, token_path, token_user


def reset_request_context(tokens) -> None:
    token_id, token_path, token_user = tokens
    _request_id.reset(token_id)
    _request_path.reset(token_path)
    _request_user_id.reset(token_user)


class TenantContextFilter:
    """Attach tenant/request metadata to log records without breaking startup.

    Django configures logging before the app registry is fully populated. Accessing
    django.db.connection during that early phase can force-load the django-tenants
    backend, which imports Django models too early and raises:

        RuntimeError: ContentType ... isn't in an application in INSTALLED_APPS

    Keep startup logs safe by using public/- defaults until apps.ready is true.
    """

    def filter(self, record) -> bool:
        record.request_id = _request_id.get()
        record.request_path = _request_path.get()
        record.user_id = _request_user_id.get()
        record.schema_name = "public"
        record.organization_id = "-"

        try:
            from django.apps import apps

            if apps.ready:
                from django.db import connection

                record.schema_name = getattr(connection, "schema_name", "public") or "public"
        except Exception:
            # Logging must never stop Django startup/request handling.
            record.schema_name = "public"

        try:
            record.organization_id = get_current_organization_id() or "-"
        except Exception:
            record.organization_id = "-"

        return True
