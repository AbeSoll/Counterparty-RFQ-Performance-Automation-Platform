"""Request identity for the optional, isolated department workspace."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class DepartmentSession:
    username: str
    role: str
    credential: str
    created: float
    seen: float
    selected_rfq: str | None = None
    parse_store: object = None
    blank_session: dict | None = None


_session = ContextVar('rfq_department_session', default=None)


def current_department_session():
    return _session.get()


@contextmanager
def department_request(session):
    token = _session.set(session)
    try:
        yield
    finally:
        _session.reset(token)
