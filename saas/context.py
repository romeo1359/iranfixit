from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

_current_organization_id: ContextVar[int | None] = ContextVar("current_organization_id", default=None)
_tenant_filter_enabled: ContextVar[bool] = ContextVar("tenant_filter_enabled", default=True)


def get_current_organization_id() -> int | None:
    return _current_organization_id.get()


def set_current_organization_id(organization_id: int | None):
    return _current_organization_id.set(organization_id)


def reset_current_organization_id(token) -> None:
    _current_organization_id.reset(token)


def tenant_filter_enabled() -> bool:
    return _tenant_filter_enabled.get()


@contextmanager
def without_tenant_filter():
    token = _tenant_filter_enabled.set(False)
    try:
        yield
    finally:
        _tenant_filter_enabled.reset(token)
