"""Operators (build plan 2.2): no login, an editable list to pick from."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from colcount.data.models import User


class UserError(ValueError):
    pass


def normalise_name(name: str) -> str:
    return " ".join(name.split())


def list_users(session: Session, include_inactive: bool = False) -> list[User]:
    q = select(User).order_by(User.name)
    if not include_inactive:
        q = q.where(User.active.is_(True))
    return list(session.scalars(q))


def get_user(session: Session, name: str) -> User | None:
    return session.scalar(select(User).where(User.name == normalise_name(name)))


def add_user(session: Session, name: str) -> User:
    """Add an operator; adding a deactivated name reactivates it."""
    clean = normalise_name(name)
    if not clean:
        raise UserError("name is empty")
    if len(clean) > 100:
        raise UserError("name is longer than 100 characters")
    existing = session.scalar(select(User).where(User.name.ilike(clean)))
    if existing is not None:
        if existing.active:
            raise UserError(f"'{existing.name}' already exists")
        existing.active = True
        return existing
    user = User(name=clean, active=True)
    session.add(user)
    session.flush()
    return user


def deactivate_user(session: Session, name: str) -> User:
    """Hide an operator from the pick list; their experiments keep the name."""
    user = get_user(session, name)
    if user is None:
        raise UserError(f"no user '{name}'")
    user.active = False
    return user
