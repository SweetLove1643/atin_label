# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import importlib
from typing import Any

from allauth.account.models import EmailAddress
from django.apps import apps
from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.views.decorators.debug import sensitive_variables
from rest_framework import serializers, status
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import APIException

from cvat.apps.iam.email_validation import run_email_validators
from cvat.apps.iam.models import User


class UserConflictException(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Operation conflicts with user management constraints."
    default_code = "conflict"


def active_admin_q() -> Q:
    admin_group_membership = User.groups.through.objects.filter(
        user_id=OuterRef("pk"),
        group__name=settings.IAM_ADMIN_ROLE,
    )
    return Q(is_active=True, is_superuser=True, is_staff=True) & Exists(admin_group_membership)


def is_admin_user(user: User) -> bool:
    return bool(
        user.is_superuser
        or user.is_staff
        or user.groups.filter(name=settings.IAM_ADMIN_ROLE).exists()
    )


def is_active_admin(user: User) -> bool:
    return bool(
        user.is_active
        and user.is_superuser
        and user.is_staff
        and user.groups.filter(name=settings.IAM_ADMIN_ROLE).exists()
    )


def lock_user_and_active_admins(user_id: int) -> User | None:
    """Lock the target user and all active admins in PK order inside an atomic block."""
    assert transaction.get_connection().in_atomic_block
    locked_users = list(
        User.objects.select_for_update()
        .filter(Q(pk=user_id) | active_admin_q())
        .order_by("pk")
    )
    for locked_user in locked_users:
        if locked_user.pk == user_id:
            return locked_user
    return None


def lock_user(user_id: int) -> User | None:
    """Lock a single user row inside an atomic block."""
    assert transaction.get_connection().in_atomic_block
    return User.objects.select_for_update().filter(pk=user_id).first()


def has_other_active_admin(exclude_user_id: int) -> bool:
    return User.objects.filter(active_admin_q()).exclude(pk=exclude_user_id).exists()


def resolve_admin_change(validated_data: dict[str, Any]) -> bool | None:
    if "groups" in validated_data:
        return any(group.name == settings.IAM_ADMIN_ROLE for group in validated_data["groups"])
    if "is_superuser" in validated_data and "is_staff" in validated_data:
        return bool(validated_data["is_superuser"] and validated_data["is_staff"])
    if "is_superuser" in validated_data:
        return bool(validated_data["is_superuser"])
    if "is_staff" in validated_data:
        return bool(validated_data["is_staff"])
    return None


def validate_user_update_guards(
    actor: User, target: User, validated_data: dict[str, Any]
) -> None:
    is_locking = validated_data.get("is_active") is False
    new_is_admin = resolve_admin_change(validated_data)
    is_demoting = is_admin_user(target) and new_is_admin is False

    if target.pk == actor.pk:
        if is_locking:
            raise UserConflictException("You cannot lock your own account.")
        if is_demoting:
            raise UserConflictException("You cannot remove your own admin role.")

    if is_active_admin(target) and (is_locking or is_demoting):
        if not has_other_active_admin(target.pk):
            if is_locking:
                raise UserConflictException("Cannot lock the last active admin.")
            raise UserConflictException("Cannot demote the last active admin.")


def validate_user_delete_guards(actor: User, target: User) -> None:
    if target.pk == actor.pk and is_admin_user(actor):
        raise UserConflictException("You cannot delete your own account.")

    if is_active_admin(target) and not has_other_active_admin(target.pk):
        raise UserConflictException("Cannot delete the last active admin.")


def normalize_and_validate_user_email(
    email: str, *, exclude_user_id: int | None = None
) -> str:
    normalized = email.strip().lower()
    if not normalized:
        return ""

    run_email_validators(normalized)

    user_dup = User.objects.filter(email__iexact=normalized)
    email_dup = EmailAddress.objects.filter(email__iexact=normalized)
    if exclude_user_id is not None:
        user_dup = user_dup.exclude(pk=exclude_user_id)
        email_dup = email_dup.exclude(user_id=exclude_user_id)

    if user_dup.exists() or email_dup.exists():
        raise serializers.ValidationError(
            "A user is already registered with this e-mail address."
        )

    return normalized


def sync_user_email_address(user: User, email: str) -> None:
    if not email:
        EmailAddress.objects.filter(user=user).delete()
        return

    existing = EmailAddress.objects.filter(user=user, email__iexact=email).first()
    if existing is not None:
        EmailAddress.objects.filter(user=user).exclude(pk=existing.pk).delete()
        update_fields = []
        if existing.email != email:
            existing.email = email
            update_fields.append("email")
        if not existing.primary:
            existing.primary = True
            update_fields.append("primary")
        if not existing.verified:
            existing.verified = True
            update_fields.append("verified")
        if update_fields:
            existing.save(update_fields=update_fields)
    else:
        EmailAddress.objects.filter(user=user).delete()
        EmailAddress.objects.create(user=user, email=email, primary=True, verified=True)


def revoke_user_sessions(user: User) -> None:
    if not apps.is_installed("django.contrib.sessions"):
        return

    from django.contrib.sessions.models import Session

    SessionStore = importlib.import_module(settings.SESSION_ENGINE).SessionStore
    session_store = SessionStore()
    target_user_id = str(user.pk)

    matching_keys: list[str] = []
    for session in Session.objects.only("session_key", "session_data").iterator():
        try:
            data = session.get_decoded()
        except Exception:
            continue
        if str(data.get(SESSION_KEY)) == target_user_id:
            matching_keys.append(session.session_key)

    for session_key in matching_keys:
        session_store.delete(session_key=session_key)


def revoke_user_tokens(user: User) -> None:
    Token.objects.filter(user=user).delete()

    if apps.is_installed("cvat.apps.access_tokens"):
        from cvat.apps.access_tokens.models import AccessToken

        for token in AccessToken.objects.filter(owner=user, revoked=False):
            token.revoked = True
            token.save(update_fields=["revoked", "updated_date"])


def revoke_user_sessions_and_tokens(user: User) -> None:
    revoke_user_sessions(user)
    revoke_user_tokens(user)


@sensitive_variables("password")
def set_user_password_and_revoke_credentials(user: User, password: str) -> None:
    user.set_password(password)
    user.save(update_fields=["password"])
    revoke_user_sessions_and_tokens(user)
