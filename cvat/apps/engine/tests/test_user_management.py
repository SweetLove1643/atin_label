# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

import logging
from contextlib import contextmanager
from unittest import mock

from allauth.account.models import EmailAddress
from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.test import override_settings
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from cvat.apps.access_tokens.models import AccessToken
from cvat.apps.engine import user_management
from cvat.apps.engine.models import (
    Job,
    Label,
    LabeledImage,
    LabeledShape,
    LabeledTrack,
    Project,
    ShapeType,
    Task,
    TrackedShape,
)
from cvat.apps.engine.tests.test_rest_api import create_db_project, create_db_task
from cvat.apps.engine.tests.utils import ApiTestBase, ForceLogin
from cvat.apps.iam.email_validation import IEmailValidator
from cvat.apps.iam.models import User


class RejectingEmailValidator(IEmailValidator):
    def validate(self, email: str) -> None:
        raise ValidationError("Email domain is not allowed.")


class _MemoryLogHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.messages.append(record.getMessage())
        except Exception:
            self.messages.append(str(record.msg))


@contextmanager
def _capture_all_logs():
    handler = _MemoryLogHandler()
    loggers = [
        logging.getLogger(),
        logging.getLogger("django"),
        logging.getLogger("django.request"),
        logging.getLogger("cvat"),
        logging.getLogger("vector"),
    ]
    old_levels = [logger.level for logger in loggers]
    for logger in loggers:
        logger.addHandler(handler)
        if logger.level > logging.DEBUG or logger.level == logging.NOTSET:
            logger.setLevel(logging.DEBUG)
    try:
        yield handler.messages
    finally:
        for logger, old_level in zip(loggers, old_levels):
            logger.removeHandler(handler)
            logger.setLevel(old_level)


class UserManagementAPITestCase(ApiTestBase):
    STRONG_PASSWORD = "StrongPassword!2026"

    @classmethod
    def setUpTestData(cls):
        cls.admin_group, _ = Group.objects.get_or_create(name="admin")
        cls.user_group, _ = Group.objects.get_or_create(name="user")
        cls.worker_group, _ = Group.objects.get_or_create(name="worker")
        cls.somebody_group, _ = Group.objects.get_or_create(name="somebody")

        cls.admin = User.objects.create_superuser(
            username="admin_main", email="admin_main@example.com", password="AdminPassword!1"
        )
        EmailAddress.objects.update_or_create(
            user=cls.admin,
            email="admin_main@example.com",
            defaults={"primary": True, "verified": True},
        )

        cls.admin2 = User.objects.create_superuser(
            username="admin_second", email="admin_second@example.com", password="AdminPassword!2"
        )
        EmailAddress.objects.update_or_create(
            user=cls.admin2,
            email="admin_second@example.com",
            defaults={"primary": True, "verified": True},
        )

        cls.user = User.objects.create_user(
            username="regular_user", email="regular_user@example.com", password="UserPassword!1"
        )
        cls.user.groups.set([cls.user_group])
        EmailAddress.objects.create(
            user=cls.user, email="regular_user@example.com", primary=True, verified=True
        )

        cls.worker = User.objects.create_user(
            username="worker_user", email="worker_user@example.com", password="WorkerPassword!1"
        )
        cls.worker.groups.set([cls.worker_group])
        EmailAddress.objects.create(
            user=cls.worker, email="worker_user@example.com", primary=True, verified=True
        )

        cls.somebody = User.objects.create_user(
            username="somebody_user", email="somebody_user@example.com", password="SomebodyPassword!1"
        )
        cls.somebody.groups.set([cls.somebody_group])

    def _login_session_client(
        self, username: str, password: str, *, enforce_csrf_checks: bool = False
    ) -> APIClient:
        client = APIClient(enforce_csrf_checks=enforce_csrf_checks)
        response = client.post(
            "/api/auth/login",
            data={"username": username, "password": password},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        if enforce_csrf_checks:
            csrf_cookie = client.cookies.get(settings.CSRF_COOKIE_NAME)
            self.assertIsNotNone(csrf_cookie)
        return client

    def _create_all_credentials(self, user: User, password: str) -> tuple[APIClient, str, str]:
        session_client = self._login_session_client(user.username, password)
        token_obj, _ = Token.objects.get_or_create(user=user)
        _, raw_access_token = AccessToken.objects.create_key(
            name=f"tok-{user.username}", owner=user, read_only=False
        )
        return session_client, token_obj.key, raw_access_token

    def _assert_credentials_rejected(
        self, session_client: APIClient, token_key: str, raw_access_token: str
    ) -> None:
        self.assertEqual(
            session_client.get("/api/users/self").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        token_client = APIClient()
        token_client.credentials(HTTP_AUTHORIZATION=f"Token {token_key}")
        self.assertEqual(
            token_client.get("/api/users/self").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        bearer_client = APIClient()
        bearer_client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw_access_token}")
        self.assertEqual(
            bearer_client.get("/api/users/self").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_create_user_with_explicit_fields_and_email_sync(self):
        payload = {
            "username": "created_worker",
            "email": "Created.Worker@Example.COM",
            "first_name": "Created",
            "last_name": "Worker",
            "password": self.STRONG_PASSWORD,
            "groups": ["worker"],
            "is_active": True,
        }
        response = self._post_request("/api/users", self.admin, data=payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        self.assertNotIn("password", response.data)
        self.assertEqual(response.data["username"], "created_worker")
        self.assertEqual(response.data["email"], "created.worker@example.com")
        self.assertEqual(response.data["first_name"], "Created")
        self.assertEqual(response.data["last_name"], "Worker")
        self.assertEqual(response.data["groups"], ["worker"])
        self.assertIs(response.data["is_active"], True)
        self.assertIs(response.data["is_staff"], False)
        self.assertIs(response.data["is_superuser"], False)
        self.assertIs(response.data["email_verified"], True)

        db_user = User.objects.get(pk=response.data["id"])
        self.assertTrue(db_user.check_password(self.STRONG_PASSWORD))
        email_addr = EmailAddress.objects.get(user=db_user)
        self.assertEqual(email_addr.email, "created.worker@example.com")
        self.assertTrue(email_addr.primary)
        self.assertTrue(email_addr.verified)

        login_by_username = self.client.post(
            "/api/auth/login",
            data={"username": "created_worker", "password": self.STRONG_PASSWORD},
            format="json",
        )
        self.assertEqual(login_by_username.status_code, status.HTTP_200_OK)

        login_by_email = APIClient().post(
            "/api/auth/login",
            data={"email": "created.worker@example.com", "password": self.STRONG_PASSWORD},
            format="json",
        )
        self.assertEqual(login_by_email.status_code, status.HTTP_200_OK)

    def test_create_user_defaults_groups_and_supports_empty_groups_and_inactive(self):
        r_default = self._post_request(
            "/api/users",
            self.admin,
            data={"username": "default_role_user", "password": self.STRONG_PASSWORD},
        )
        self.assertEqual(r_default.status_code, status.HTTP_201_CREATED, r_default.content)
        self.assertEqual(r_default.data["groups"], ["user"])
        self.assertIs(r_default.data["is_active"], True)
        self.assertIsNone(r_default.data["email_verified"])
        self.assertFalse(EmailAddress.objects.filter(user_id=r_default.data["id"]).exists())

        r_empty = self._post_request(
            "/api/users",
            self.admin,
            data={
                "username": "locked_empty_groups",
                "password": self.STRONG_PASSWORD,
                "groups": [],
                "is_active": False,
            },
        )
        self.assertEqual(r_empty.status_code, status.HTTP_201_CREATED, r_empty.content)
        self.assertEqual(r_empty.data["groups"], [])
        self.assertIs(r_empty.data["is_active"], False)

        login_inactive = self.client.post(
            "/api/auth/login",
            data={"username": "locked_empty_groups", "password": self.STRONG_PASSWORD},
            format="json",
        )
        self.assertEqual(login_inactive.status_code, status.HTTP_400_BAD_REQUEST)

    @override_settings(
        ACCOUNT_SIGNUP_FIELDS=["email*", "username*", "password1*", "password2*"],
    )
    def test_create_admin_user_works_identically_to_existing_admins(self):
        response = self._post_request(
            "/api/users",
            self.admin,
            data={
                "username": "new_admin_user",
                "email": "NewAdmin@Example.com",
                "first_name": "New",
                "last_name": "Admin",
                "password": self.STRONG_PASSWORD,
                "groups": ["admin"],
                "is_active": True,
            },
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        self.assertEqual(response.data["groups"], ["admin"])
        self.assertIs(response.data["is_staff"], True)
        self.assertIs(response.data["is_superuser"], True)
        self.assertIs(response.data["has_analytics_access"], True)
        self.assertIs(response.data["email_verified"], True)

        new_admin = User.objects.get(pk=response.data["id"])
        self.assertEqual(EmailAddress.objects.filter(user=new_admin).count(), 1)

        # Log in as the newly created admin and perform full admin CRUD
        admin_client = self._login_session_client(
            "new_admin_user", self.STRONG_PASSWORD, enforce_csrf_checks=True
        )
        csrf_token = admin_client.cookies[settings.CSRF_COOKIE_NAME].value
        headers = {"X-CSRFToken": csrf_token}

        list_resp = admin_client.get("/api/users")
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertGreater(list_resp.data["count"], 1)

        create_resp = admin_client.post(
            "/api/users",
            data={"username": "managed_by_new_admin", "password": self.STRONG_PASSWORD},
            format="json",
            headers=headers,
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        target_id = create_resp.data["id"]

        patch_resp = admin_client.patch(
            f"/api/users/{target_id}",
            data={"first_name": "Updated"},
            format="json",
            headers=headers,
        )
        self.assertEqual(patch_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_resp.data["first_name"], "Updated")

        pwd_resp = admin_client.post(
            f"/api/users/{target_id}/password",
            data={"password": "AnotherStrongPassword!1"},
            format="json",
            headers=headers,
        )
        self.assertEqual(pwd_resp.status_code, status.HTTP_204_NO_CONTENT)

        del_resp = admin_client.delete(f"/api/users/{target_id}", headers=headers)
        self.assertEqual(del_resp.status_code, status.HTTP_204_NO_CONTENT)

    def test_create_user_validation_errors(self):
        bad_payloads = [
            ({"username": self.user.username, "password": self.STRONG_PASSWORD}, "username"),
            ({"password": self.STRONG_PASSWORD}, "username"),
            (
                {
                    "username": "bad_email_user",
                    "email": "not-an-email",
                    "password": self.STRONG_PASSWORD,
                },
                "email",
            ),
            (
                {
                    "username": "dup_email_user",
                    "email": "REGULAR_USER@example.com",
                    "password": self.STRONG_PASSWORD,
                },
                "email",
            ),
            (
                {
                    "username": "bad_group_user",
                    "groups": ["nonexistent_role"],
                    "password": self.STRONG_PASSWORD,
                },
                "groups",
            ),
            ({"username": "missing_pwd_user"}, "password"),
            ({"username": "blank_pwd_user", "password": ""}, "password"),
            ({"username": "short_pwd_user", "password": "Ab1!xyz"}, "password"),
            ({"username": "common_pwd_user", "password": "password"}, "password"),
            ({"username": "numeric_pwd_user", "password": "1234567890"}, "password"),
            ({"username": "long_pwd_user", "password": "A1!" + ("x" * 254)}, "password"),
            (
                {
                    "username": "similarusername",
                    "email": "similar@example.com",
                    "password": "similarusername",
                },
                "password",
            ),
        ]
        for payload, expected_field in bad_payloads:
            with self.subTest(payload=payload):
                response = self._post_request("/api/users", self.admin, data=payload)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
                self.assertIn(expected_field, response.data)

        with override_settings(
            EMAIL_VALIDATORS=[
                {"NAME": "cvat.apps.engine.tests.test_user_management.RejectingEmailValidator"}
            ]
        ):
            response = self._post_request(
                "/api/users",
                self.admin,
                data={
                    "username": "rejected_email_user",
                    "email": "blocked@example.com",
                    "password": self.STRONG_PASSWORD,
                },
            )
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn("email", response.data)

    def test_create_user_permissions(self):
        payload = {"username": "forbidden_create", "password": self.STRONG_PASSWORD}
        self.assertEqual(
            self.client.post("/api/users", data=payload, format="json").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        for actor in (self.user, self.worker, self.somebody):
            with self.subTest(actor=actor.username):
                resp = self._post_request("/api/users", actor, data=payload)
                self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

        _, raw_access_token = AccessToken.objects.create_key(
            name="admin-pat", owner=self.admin, read_only=False
        )
        bearer_client = APIClient()
        bearer_client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw_access_token}")
        self.assertEqual(
            bearer_client.post("/api/users", data=payload, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    @override_settings(
        ACCOUNT_SIGNUP_FIELDS=["email*", "username*", "password1*", "password2*"],
    )
    def test_patch_user_updates_fields_and_syncs_email_address(self):
        target = User.objects.create_user(
            username="patch_target",
            email="old@example.com",
            password=self.STRONG_PASSWORD,
        )
        target.groups.set([self.user_group])
        EmailAddress.objects.create(
            user=target, email="old@example.com", primary=True, verified=False
        )

        # Updating same email with mixed case verifies & normalizes EmailAddress cleanly
        resp = self._patch_request(
            f"/api/users/{target.id}",
            self.admin,
            data={"email": "OLD@example.com", "first_name": "First", "last_name": "Last"},
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertEqual(resp.data["email"], "old@example.com")
        self.assertIs(resp.data["email_verified"], True)

        # Updating to a new email replaces old EmailAddress
        resp = self._patch_request(
            f"/api/users/{target.id}",
            self.admin,
            data={"email": "New.Target@Example.com", "username": "patch_target_v2"},
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertEqual(resp.data["email"], "new.target@example.com")
        self.assertEqual(resp.data["username"], "patch_target_v2")
        self.assertIs(resp.data["email_verified"], True)
        self.assertEqual(EmailAddress.objects.filter(user=target).count(), 1)
        self.assertTrue(
            EmailAddress.objects.filter(
                user=target, email="new.target@example.com", primary=True, verified=True
            ).exists()
        )
        self.assertFalse(EmailAddress.objects.filter(email="old@example.com").exists())

        # Login works with new email and fails with old email
        self.assertEqual(
            APIClient()
            .post(
                "/api/auth/login",
                data={"email": "new.target@example.com", "password": self.STRONG_PASSWORD},
                format="json",
            )
            .status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            APIClient()
            .post(
                "/api/auth/login",
                data={"email": "old@example.com", "password": self.STRONG_PASSWORD},
                format="json",
            )
            .status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Duplicate email owned by someone else is rejected
        dup_resp = self._patch_request(
            f"/api/users/{target.id}",
            self.admin,
            data={"email": self.user.email.upper()},
        )
        self.assertEqual(dup_resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", dup_resp.data)

        # Clearing email deletes EmailAddress
        clear_resp = self._patch_request(
            f"/api/users/{target.id}",
            self.admin,
            data={"email": ""},
        )
        self.assertEqual(clear_resp.status_code, status.HTTP_200_OK, clear_resp.content)
        self.assertEqual(clear_resp.data["email"], "")
        self.assertIsNone(clear_resp.data["email_verified"])
        self.assertFalse(EmailAddress.objects.filter(user=target).exists())

    def test_patch_refuses_password_field_and_does_not_apply_partial_changes(self):
        old_first_name = self.user.first_name

        r1 = self._patch_request(
            f"/api/users/{self.user.id}",
            self.admin,
            data={"password": self.STRONG_PASSWORD},
        )
        self.assertEqual(r1.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", r1.data)

        r2 = self._patch_request(
            f"/api/users/{self.user.id}",
            self.admin,
            data={"first_name": "ShouldNotUpdate", "password": self.STRONG_PASSWORD},
        )
        self.assertEqual(r2.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", r2.data)

        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, old_first_name)
        self.assertFalse(self.user.check_password(self.STRONG_PASSWORD))

        # Normal user trying to PATCH own password gets 403 Forbidden
        r3 = self._patch_request(
            f"/api/users/{self.user.id}",
            self.user,
            data={"password": self.STRONG_PASSWORD},
        )
        self.assertEqual(r3.status_code, status.HTTP_403_FORBIDDEN)

    def test_promote_and_demote_admin_syncs_groups_and_superuser_rights(self):
        target = User.objects.create_user(
            username="promotable_user",
            email="promotable@example.com",
            password=self.STRONG_PASSWORD,
        )
        target.groups.set([self.user_group])

        # Promote via groups=["admin"]
        promote_resp = self._patch_request(
            f"/api/users/{target.id}",
            self.admin,
            data={"groups": ["admin"]},
        )
        self.assertEqual(promote_resp.status_code, status.HTTP_200_OK, promote_resp.content)
        self.assertEqual(promote_resp.data["groups"], ["admin"])
        self.assertIs(promote_resp.data["is_staff"], True)
        self.assertIs(promote_resp.data["is_superuser"], True)

        target.refresh_from_db()
        self.assertTrue(target.is_staff)
        self.assertTrue(target.is_superuser)
        self.assertEqual(list(target.groups.values_list("name", flat=True)), ["admin"])
        self.assertEqual(
            self._get_request(f"/api/users/{self.user.id}", target).status_code,
            status.HTTP_200_OK,
        )

        # Demote via groups=["worker"]
        demote_resp = self._patch_request(
            f"/api/users/{target.id}",
            self.admin,
            data={"groups": ["worker"]},
        )
        self.assertEqual(demote_resp.status_code, status.HTTP_200_OK, demote_resp.content)
        self.assertEqual(demote_resp.data["groups"], ["worker"])
        self.assertIs(demote_resp.data["is_staff"], False)
        self.assertIs(demote_resp.data["is_superuser"], False)

        # Logging in triggers User.save(update_fields=["last_login"]); admin group must NOT return
        target_client = self._login_session_client("promotable_user", self.STRONG_PASSWORD)
        target.refresh_from_db()
        self.assertFalse(target.is_staff)
        self.assertFalse(target.is_superuser)
        self.assertEqual(list(target.groups.values_list("name", flat=True)), ["worker"])
        self.assertEqual(
            target_client.get(f"/api/users/{self.user.id}").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            target_client.post(
                "/api/users",
                data={"username": "cannot_create", "password": self.STRONG_PASSWORD},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Promote via is_superuser=True and demote via is_staff=False
        p2 = self._patch_request(
            f"/api/users/{target.id}",
            self.admin,
            data={"is_superuser": True},
        )
        self.assertEqual(p2.status_code, status.HTTP_200_OK)
        self.assertCountEqual(p2.data["groups"], ["worker", "admin"])
        self.assertIs(p2.data["is_staff"], True)
        self.assertIs(p2.data["is_superuser"], True)

        d2 = self._patch_request(
            f"/api/users/{target.id}",
            self.admin,
            data={"is_staff": False},
        )
        self.assertEqual(d2.status_code, status.HTTP_200_OK)
        self.assertEqual(d2.data["groups"], ["worker"])
        self.assertIs(d2.data["is_staff"], False)
        self.assertIs(d2.data["is_superuser"], False)

    def test_normal_user_keeps_exact_present_rights(self):
        self.assertEqual(
            self._get_request("/api/users/self", self.user).status_code,
            status.HTTP_200_OK,
        )
        list_resp = self._get_request("/api/users", self.user)
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertEqual([u["id"] for u in list_resp.data["results"]], [self.user.id])

        ok_patch = self._patch_request(
            f"/api/users/{self.user.id}",
            self.user,
            data={"first_name": "SelfUpdated", "last_name": "User"},
        )
        self.assertEqual(ok_patch.status_code, status.HTTP_200_OK)

        for forbidden_payload in (
            {"groups": ["admin"]},
            {"is_active": False},
            {"is_staff": True},
            {"is_superuser": True},
            {"email": "changed@example.com"},
            {"password": self.STRONG_PASSWORD},
        ):
            with self.subTest(payload=forbidden_payload):
                resp = self._patch_request(
                    f"/api/users/{self.user.id}", self.user, data=forbidden_payload
                )
                self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

        # Normal user cannot inspect, modify, set password, or delete other users
        self.assertEqual(
            self._get_request(f"/api/users/{self.worker.id}", self.user).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._patch_request(
                f"/api/users/{self.worker.id}", self.user, data={"first_name": "Nope"}
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._post_request(
                f"/api/users/{self.user.id}/password",
                self.user,
                data={"password": self.STRONG_PASSWORD},
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._delete_request(f"/api/users/{self.worker.id}", self.user).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_locking_user_ends_sessions_and_api_tokens(self):
        target = User.objects.create_user(
            username="lock_target",
            email="lock_target@example.com",
            password=self.STRONG_PASSWORD,
        )
        target.groups.set([self.user_group])
        session_client, token_key, raw_access_token = self._create_all_credentials(
            target, self.STRONG_PASSWORD
        )

        # Credentials work before lock
        self.assertEqual(session_client.get("/api/users/self").status_code, status.HTTP_200_OK)

        lock_resp = self._patch_request(
            f"/api/users/{target.id}", self.admin, data={"is_active": False}
        )
        self.assertEqual(lock_resp.status_code, status.HTTP_200_OK)
        self.assertIs(lock_resp.data["is_active"], False)

        self.assertFalse(Token.objects.filter(user=target).exists())
        self.assertFalse(AccessToken.objects.filter(owner=target, revoked=False).exists())
        self._assert_credentials_rejected(session_client, token_key, raw_access_token)

        # Unlocking must NOT resurrect old sessions or tokens
        unlock_resp = self._patch_request(
            f"/api/users/{target.id}", self.admin, data={"is_active": True}
        )
        self.assertEqual(unlock_resp.status_code, status.HTTP_200_OK)
        self._assert_credentials_rejected(session_client, token_key, raw_access_token)

    def test_changing_own_password_ends_other_logins(self):
        user = User.objects.create_user(
            username="own_password_user", email="own@example.com", password=self.STRONG_PASSWORD
        )
        current, other = (
            self._login_session_client(user.username, self.STRONG_PASSWORD) for _ in range(2)
        )
        token = Token.objects.get(user=user).key
        _, raw_access_token = AccessToken.objects.create_key(name="script", owner=user)
        new_password = "Vq7#mZt-94kLw"

        response = current.post(
            "/api/auth/password/change",
            data={
                "old_password": self.STRONG_PASSWORD,
                "new_password1": new_password,
                "new_password2": new_password,
            },
            format="json",
            HTTP_X_CSRFTOKEN=current.cookies[settings.CSRF_COOKIE_NAME].value,
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        def get_status(client, **headers):
            return client.get("/api/users/self", **headers).status_code

        self.assertEqual(get_status(current), status.HTTP_200_OK)
        self.assertEqual(get_status(other), status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(
            get_status(APIClient(), HTTP_AUTHORIZATION=f"Token {token}"),
            status.HTTP_401_UNAUTHORIZED,
        )
        # Access tokens are made by the user for scripts and are revoked on their own page
        self.assertEqual(
            get_status(APIClient(), HTTP_AUTHORIZATION=f"Bearer {raw_access_token}"),
            status.HTTP_200_OK,
        )

    def test_set_password_succeeds_and_revokes_target_sessions_and_tokens(self):
        target = User.objects.create_user(
            username="pwd_target",
            email="pwd_target@example.com",
            password="InitialPassword!1",
        )
        target.groups.set([self.user_group])

        admin_session = self._login_session_client(self.admin.username, "AdminPassword!1")
        target_session, target_token, target_bearer = self._create_all_credentials(
            target, "InitialPassword!1"
        )

        resp = admin_session.post(
            f"/api/users/{target.id}/password",
            data={"password": self.STRONG_PASSWORD},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(resp.content, b"")

        # Acting admin's own session remains active
        self.assertEqual(admin_session.get("/api/users/self").status_code, status.HTTP_200_OK)

        # Target's previous credentials are invalidated
        self.assertFalse(Token.objects.filter(user=target).exists())
        self.assertFalse(AccessToken.objects.filter(owner=target, revoked=False).exists())
        self._assert_credentials_rejected(target_session, target_token, target_bearer)

        # Old password rejected, new password accepted
        self.assertEqual(
            APIClient()
            .post(
                "/api/auth/login",
                data={"username": "pwd_target", "password": "InitialPassword!1"},
                format="json",
            )
            .status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            APIClient()
            .post(
                "/api/auth/login",
                data={"username": "pwd_target", "password": self.STRONG_PASSWORD},
                format="json",
            )
            .status_code,
            status.HTTP_200_OK,
        )

    def test_set_password_validators_and_permissions(self):
        for bad_data in (
            {},
            {"password": ""},
            {"password": "short"},
            {"password": "password"},
            {"password": "1234567890"},
            {"password": "A1!" + ("x" * 254)},
            {"password": f"{self.user.username}!"},
        ):
            with self.subTest(bad_data=bad_data):
                resp = self._post_request(
                    f"/api/users/{self.user.id}/password", self.admin, data=bad_data
                )
                self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("password", resp.data)

        self.assertEqual(
            self.client.post(
                f"/api/users/{self.user.id}/password",
                data={"password": self.STRONG_PASSWORD},
                format="json",
            ).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        for actor in (self.user, self.worker, self.somebody):
            self.assertEqual(
                self._post_request(
                    f"/api/users/{self.user.id}/password",
                    actor,
                    data={"password": self.STRONG_PASSWORD},
                ).status_code,
                status.HTTP_403_FORBIDDEN,
            )

        _, raw_access_token = AccessToken.objects.create_key(
            name="admin-pat-pwd", owner=self.admin, read_only=False
        )
        bearer_client = APIClient()
        bearer_client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw_access_token}")
        self.assertEqual(
            bearer_client.post(
                f"/api/users/{self.user.id}/password",
                data={"password": self.STRONG_PASSWORD},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.assertEqual(
            self._post_request(
                "/api/users/9999999/password",
                self.admin,
                data={"password": self.STRONG_PASSWORD},
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_self_delete_lock_demote_refused_with_409_even_with_other_admin(self):
        # admin2 is also an active admin, yet self-destructive actions must still return 409
        del_resp = self._delete_request(f"/api/users/{self.admin.id}", self.admin)
        self.assertEqual(del_resp.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("detail", del_resp.data)

        lock_resp = self._patch_request(
            f"/api/users/{self.admin.id}", self.admin, data={"is_active": False}
        )
        self.assertEqual(lock_resp.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("detail", lock_resp.data)

        for demote_payload in (
            {"groups": ["user"]},
            {"groups": []},
            {"is_superuser": False},
            {"is_staff": False},
        ):
            with self.subTest(demote_payload=demote_payload):
                demote_resp = self._patch_request(
                    f"/api/users/{self.admin.id}", self.admin, data=demote_payload
                )
                self.assertEqual(demote_resp.status_code, status.HTTP_409_CONFLICT)
                self.assertIn("detail", demote_resp.data)

        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)
        self.assertTrue(self.admin.is_superuser)
        self.assertTrue(self.admin.is_staff)
        self.assertTrue(self.admin.groups.filter(name="admin").exists())

    def test_last_active_admin_guards_and_inactive_admin_handling(self):
        inactive_admin = User.objects.create_superuser(
            username="inactive_admin",
            email="inactive_admin@example.com",
            password=self.STRONG_PASSWORD,
            is_active=False,
        )
        # Deactivate admin2 so self.admin is the sole active admin
        r_lock_2 = self._patch_request(
            f"/api/users/{self.admin2.id}", self.admin, data={"is_active": False}
        )
        self.assertEqual(r_lock_2.status_code, status.HTTP_200_OK)

        # Inactive admins can still be demoted or deleted
        self.assertEqual(
            self._patch_request(
                f"/api/users/{self.admin2.id}", self.admin, data={"groups": ["user"]}
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self._delete_request(f"/api/users/{inactive_admin.id}", self.admin).status_code,
            status.HTTP_204_NO_CONTENT,
        )

        # A separate admin-privileged actor (different PK) attempting to delete/lock/demote the last active admin gets 409
        group_only_admin = User.objects.create_user(
            username="group_only_admin", password=self.STRONG_PASSWORD
        )
        group_only_admin.groups.set([self.admin_group])

        r_del_last = self._delete_request(f"/api/users/{self.admin.id}", group_only_admin)
        self.assertEqual(r_del_last.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("detail", r_del_last.data)

        r_lock_last = self._patch_request(
            f"/api/users/{self.admin.id}", group_only_admin, data={"is_active": False}
        )
        self.assertEqual(r_lock_last.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("detail", r_lock_last.data)

        r_demote_last = self._patch_request(
            f"/api/users/{self.admin.id}", group_only_admin, data={"groups": ["user"]}
        )
        self.assertEqual(r_demote_last.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("detail", r_demote_last.data)

    def test_concurrent_race_lock_prevents_removing_last_active_admin(self):
        # admin2 starts active, then is deactivated right as lock_user_and_active_admins enters
        group_only_admin = User.objects.create_user(
            username="concurrent_actor", password=self.STRONG_PASSWORD
        )
        group_only_admin.groups.set([self.admin_group])

        original_lock = user_management.lock_user_and_active_admins
        captured_select_for_update_calls = []

        def interleaved_lock(user_id: int):
            # Simulate concurrent request committing admin2 deactivation just before row lock
            User.objects.filter(pk=self.admin2.pk).update(is_active=False)
            with mock.patch.object(
                User.objects,
                "select_for_update",
                wraps=User.objects.select_for_update,
            ) as spy_sfu:
                result = original_lock(user_id)
                captured_select_for_update_calls.append(spy_sfu.call_count)
                return result

        with mock.patch(
            "cvat.apps.engine.views.lock_user_and_active_admins",
            side_effect=interleaved_lock,
        ):
            response = self._patch_request(
                f"/api/users/{self.admin.id}",
                group_only_admin,
                data={"is_active": False},
            )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(captured_select_for_update_calls, [1])
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_delete_user_keeps_projects_tasks_jobs_and_annotations(self):
        project = create_db_project(
            {
                "name": "Owned Project",
                "owner": self.worker,
                "assignee": self.worker,
                "labels": [{"name": "car", "color": "#ff0000", "type": "rectangle"}],
            }
        )
        label = Label.objects.get(project=project, name="car")
        task = create_db_task(
            {
                "name": "Owned Task",
                "owner": self.worker,
                "assignee": self.worker,
                "project": project,
                "size": 5,
                "segment_size": 5,
                "image_quality": 70,
            }
        )
        job = Job.objects.get(segment__task=task)
        job.assignee = self.worker
        job.save(update_fields=["assignee"])

        l_image = LabeledImage.objects.create(job=job, label=label, frame=0)
        l_shape = LabeledShape.objects.create(
            job=job, label=label, frame=0, type=ShapeType.RECTANGLE, points=[0.0, 0.0, 10.0, 10.0]
        )
        l_track = LabeledTrack.objects.create(job=job, label=label, frame=0)
        t_shape = TrackedShape.objects.create(
            track=l_track, frame=0, type=ShapeType.RECTANGLE, points=[1.0, 1.0, 5.0, 5.0]
        )

        session_client, token_key, raw_access_token = self._create_all_credentials(
            self.worker, "WorkerPassword!1"
        )
        worker_id = self.worker.id

        delete_resp = self._delete_request(f"/api/users/{worker_id}", self.admin)
        self.assertEqual(delete_resp.status_code, status.HTTP_204_NO_CONTENT)

        self.assertFalse(User.objects.filter(pk=worker_id).exists())
        self.assertFalse(EmailAddress.objects.filter(user_id=worker_id).exists())
        self.assertFalse(Token.objects.filter(user_id=worker_id).exists())
        self.assertFalse(AccessToken.objects.filter(owner_id=worker_id).exists())
        for sess in Session.objects.all():
            self.assertNotEqual(str(sess.get_decoded().get(SESSION_KEY)), str(worker_id))
        self._assert_credentials_rejected(session_client, token_key, raw_access_token)

        project.refresh_from_db()
        task.refresh_from_db()
        job.refresh_from_db()
        self.assertIsNone(project.owner)
        self.assertIsNone(project.assignee)
        self.assertIsNone(task.owner)
        self.assertIsNone(task.assignee)
        self.assertIsNone(job.assignee)
        self.assertTrue(LabeledImage.objects.filter(pk=l_image.pk).exists())
        self.assertTrue(LabeledShape.objects.filter(pk=l_shape.pk).exists())
        self.assertTrue(LabeledTrack.objects.filter(pk=l_track.pk).exists())
        self.assertTrue(TrackedShape.objects.filter(pk=t_shape.pk).exists())

    def test_passwords_are_never_returned_or_logged(self):
        secret_create = "UniqueCreateSecret!9876"
        secret_reset = "UniqueResetSecret!5432"
        secret_patch = "UniquePatchSecret!1111"
        weak_secret = "short99"

        recorded_events: list[str] = []

        def capture_vlogger(msg, *args, **kwargs):
            recorded_events.append(str(msg))

        with (
            _capture_all_logs() as log_messages,
            mock.patch("cvat.apps.events.event.vlogger.info", side_effect=capture_vlogger),
        ):
            r_create = self._post_request(
                "/api/users",
                self.admin,
                data={
                    "username": "logged_check_user",
                    "email": "logged_check@example.com",
                    "password": secret_create,
                },
            )
            self.assertEqual(r_create.status_code, status.HTTP_201_CREATED)
            created_id = r_create.data["id"]

            r_reset_ok = self._post_request(
                f"/api/users/{created_id}/password",
                self.admin,
                data={"password": secret_reset},
            )
            self.assertEqual(r_reset_ok.status_code, status.HTTP_204_NO_CONTENT)

            r_reset_bad = self._post_request(
                f"/api/users/{created_id}/password",
                self.admin,
                data={"password": weak_secret},
            )
            self.assertEqual(r_reset_bad.status_code, status.HTTP_400_BAD_REQUEST)

            r_patch_pwd = self._patch_request(
                f"/api/users/{created_id}",
                self.admin,
                data={"password": secret_patch},
            )
            self.assertEqual(r_patch_pwd.status_code, status.HTTP_400_BAD_REQUEST)

            r_get = self._get_request(f"/api/users/{created_id}", self.admin)
            self.assertEqual(r_get.status_code, status.HTTP_200_OK)

        # Trigger on_commit callbacks if any
        for secret in (secret_create, secret_reset, secret_patch, weak_secret):
            self.assertNotIn(secret, r_create.content.decode())
            self.assertNotIn(secret, r_reset_ok.content.decode())
            self.assertNotIn(secret, r_reset_bad.content.decode())
            self.assertNotIn(secret, r_patch_pwd.content.decode())
            self.assertNotIn(secret, r_get.content.decode())
            for msg in log_messages:
                self.assertNotIn(secret, msg)
            for evt in recorded_events:
                self.assertNotIn(secret, evt)

        # Verify sensitive_post_parameters marks "password" on write requests
        with ForceLogin(self.admin, self.client):
            resp = self.client.post(
                f"/api/users/{created_id}/password",
                data={"password": secret_reset},
                format="json",
            )
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertIn("password", resp.wsgi_request.sensitive_post_parameters)

    def test_superuser_list_search_filter_sort_pagination(self):
        self._patch_request(f"/api/users/{self.somebody.id}", self.admin, data={"is_active": False})

        r_search = self._get_request(
            "/api/users", self.admin, query_params={"search": "worker_user@example.com"}
        )
        self.assertEqual(r_search.status_code, status.HTTP_200_OK)
        self.assertEqual([u["username"] for u in r_search.data["results"]], ["worker_user"])

        r_inactive = self._get_request(
            "/api/users", self.admin, query_params={"is_active": "false"}
        )
        self.assertEqual(r_inactive.status_code, status.HTTP_200_OK)
        self.assertEqual([u["username"] for u in r_inactive.data["results"]], ["somebody_user"])

        r_paged = self._get_request(
            "/api/users",
            self.admin,
            query_params={"page": 1, "page_size": 2, "sort": "-date_joined"},
        )
        self.assertEqual(r_paged.status_code, status.HTTP_200_OK)
        self.assertEqual(len(r_paged.data["results"]), 2)
        self.assertGreaterEqual(r_paged.data["count"], 5)
        self.assertIn("email", r_paged.data["results"][0])
        self.assertIn("last_login", r_paged.data["results"][0])
        self.assertIn("date_joined", r_paged.data["results"][0])

        r_sort_email = self._get_request(
            "/api/users", self.admin, query_params={"sort": "email"}
        )
        self.assertEqual(r_sort_email.status_code, status.HTTP_200_OK)

        r_sort_login = self._get_request(
            "/api/users", self.admin, query_params={"sort": "-last_login"}
        )
        self.assertEqual(r_sort_login.status_code, status.HTTP_200_OK)

    def test_normal_user_cannot_query_users_by_hidden_fields(self):
        with ForceLogin(self.user, self.client):
            response = self.client.get("/api/users", {"search": self.user.email})
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.data["count"], 0)

            # an unknown query parameter is ignored
            response = self.client.get("/api/users", {"email": "nobody@example.com"})
            self.assertEqual(response.data["count"], 1)

            for field in ("email", "last_login", "date_joined"):
                response = self.client.get(
                    "/api/users", {"filter": '{"==":[{"var":"%s"},"a"]}' % field}
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, field)

    def test_self_delete_and_own_password_change_with_a_real_session(self):
        for username, password in (("admin_main", "AdminPassword!1"), ("regular_user", "UserPassword!1")):
            client = APIClient()
            self.assertTrue(client.login(username=username, password=password))
            user = User.objects.get(username=username)
            if user.is_superuser:
                response = client.post(
                    f"/api/users/{user.pk}/password", {"password": "Another!Pass42"}, format="json"
                )
            else:
                response = client.delete(f"/api/users/{user.pk}")
            self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT, response.content)
            self.assertNotIn(SESSION_KEY, client.session)

    def test_real_session_login_with_enforce_csrf_checks(self):
        client = self._login_session_client(
            self.admin.username, "AdminPassword!1", enforce_csrf_checks=True
        )
        csrf_token = client.cookies[settings.CSRF_COOKIE_NAME].value
        headers = {"X-CSRFToken": csrf_token}

        create_payload = {
            "username": "csrf_test_user",
            "email": "csrf_test@example.com",
            "first_name": "Csrf",
            "last_name": "User",
            "password": self.STRONG_PASSWORD,
            "groups": ["user"],
            "is_active": True,
        }

        # Missing CSRF token is rejected with 403
        self.assertEqual(
            client.post("/api/users", data=create_payload, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # With CSRF token -> 201
        r_create = client.post(
            "/api/users", data=create_payload, format="json", headers=headers
        )
        self.assertEqual(r_create.status_code, status.HTTP_201_CREATED, r_create.content)
        uid = r_create.data["id"]

        # PATCH without CSRF -> 403, with CSRF -> 200
        self.assertEqual(
            client.patch(
                f"/api/users/{uid}", data={"first_name": "Csrf2"}, format="json"
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        r_patch = client.patch(
            f"/api/users/{uid}",
            data={"first_name": "Csrf2"},
            format="json",
            headers=headers,
        )
        self.assertEqual(r_patch.status_code, status.HTTP_200_OK, r_patch.content)
        self.assertEqual(r_patch.data["first_name"], "Csrf2")

        # POST /password without CSRF -> 403, with CSRF -> 204
        self.assertEqual(
            client.post(
                f"/api/users/{uid}/password",
                data={"password": "NewCsrfPassword!1"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        r_pwd = client.post(
            f"/api/users/{uid}/password",
            data={"password": "NewCsrfPassword!1"},
            format="json",
            headers=headers,
        )
        self.assertEqual(r_pwd.status_code, status.HTTP_204_NO_CONTENT)

        # DELETE without CSRF -> 403, with CSRF -> 204
        self.assertEqual(client.delete(f"/api/users/{uid}").status_code, status.HTTP_403_FORBIDDEN)
        r_del = client.delete(f"/api/users/{uid}", headers=headers)
        self.assertEqual(r_del.status_code, status.HTTP_204_NO_CONTENT)
