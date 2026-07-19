from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class CurrentUser:
    """Lightweight snapshot of the authenticated user, set per-request by
    the auth layer after decoding the token (not the ORM User instance —
    a detached ORM object in a ContextVar would outlive its session).
    user_type/school_id/corporation_id drive automatic tenant scoping in
    app.database.apply_tenant_scope."""

    id: int
    user_type: str
    school_id: int | None = None
    corporation_id: int | None = None


_current_user: ContextVar[CurrentUser | None] = ContextVar("current_user", default=None)


def get_current_user() -> CurrentUser | None:
    return _current_user.get()


def set_current_user(value: CurrentUser | None) -> None:
    _current_user.set(value)
