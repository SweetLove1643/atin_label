# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from django.conf import settings
from django.contrib.sessions.backends.base import SessionBase
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from cvat.apps.iam.middleware import SessionRefreshMiddleware


class SessionRefreshMiddlewareTestCase(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.middleware = SessionRefreshMiddleware(lambda request: HttpResponse("ok"))

    def _make_request(self, *, empty_session: bool = False, cookies: dict[str, str] | None = None):
        request = self.factory.get("/api/users/self")
        if cookies:
            request.COOKIES.update(cookies)
        session = SessionBase()
        if not empty_session:
            session["user_id"] = 1
            session.modified = False
        request.session = session
        return request

    def test_sets_configured_fresh_cookie_for_active_session(self):
        request = self._make_request()
        response = self.middleware(request)

        self.assertIn(settings.SESSION_FRESH_COOKIE_NAME, response.cookies)
        self.assertTrue(request.session.modified)

    def test_skips_when_configured_fresh_cookie_present(self):
        request = self._make_request(cookies={settings.SESSION_FRESH_COOKIE_NAME: "1"})
        response = self.middleware(request)

        self.assertNotIn(settings.SESSION_FRESH_COOKIE_NAME, response.cookies)
        self.assertFalse(request.session.modified)

    def test_deletes_configured_fresh_cookie_when_session_empty(self):
        request = self._make_request(
            empty_session=True, cookies={settings.SESSION_FRESH_COOKIE_NAME: "1"}
        )
        response = self.middleware(request)

        self.assertIn(settings.SESSION_FRESH_COOKIE_NAME, response.cookies)
        self.assertEqual(response.cookies[settings.SESSION_FRESH_COOKIE_NAME].value, "")

    @override_settings(SESSION_FRESH_COOKIE_NAME="custom_fresh")
    def test_respects_overridden_setting(self):
        request = self._make_request()
        response = self.middleware(request)

        self.assertEqual(["custom_fresh"], list(response.cookies))
