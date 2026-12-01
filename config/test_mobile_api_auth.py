from datetime import timedelta
import json

from django.contrib.auth import get_user_model
from django.test import Client, RequestFactory, TestCase
from django.utils import timezone

from config.api_common import ApiError
from config.mobile_api_auth import MobileApiAuthenticationMiddleware
from config.mobile_tokens import issue_mobile_session, rotate_refresh_token, token_hash
from saas.middleware import TenantMiddleware
from saas.models import AccountProfile, MobileApiSession, Organization


class MobileApiCredentialTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="mobile-api-test-user",
            password="Strong-test-password-42",
            is_active=True,
        )
        self.profile = AccountProfile.objects.create(
            user=self.user,
            phone="09120000000",
            public_role="workshop_owner",
            status="active",
        )

    def test_json_login_is_csrf_safe_and_access_token_opens_me_endpoint(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            "/api/v1/auth/token/",
            data=json.dumps({
                "identifier": self.user.username,
                "password": "Strong-test-password-42",
                "device_id": "test-install-uuid-004",
                "device_name": "Android test",
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        credentials = response.json()["data"]
        self.assertEqual(credentials["token_type"], "Bearer")

        me = client.get(
            "/api/v1/me/",
            HTTP_AUTHORIZATION=f"Bearer {credentials['access_token']}",
        )
        self.assertEqual(me.status_code, 200, me.content)
        self.assertEqual(me.json()["data"]["user"]["id"], self.user.pk)

    def test_tokens_are_hashed_rotated_and_previous_refresh_reuse_revokes_session(self):
        session, credentials = issue_mobile_session(
            user=self.user,
            device_id="test-install-uuid-001",
            device_name="Android test",
        )
        self.assertNotEqual(session.access_token_hash, credentials["access_token"])
        self.assertEqual(session.access_token_hash, token_hash(credentials["access_token"], "access"))
        self.assertEqual(session.refresh_token_hash, token_hash(credentials["refresh_token"], "refresh"))

        refreshed_session, refreshed = rotate_refresh_token(credentials["refresh_token"])
        self.assertEqual(refreshed_session.pk, session.pk)
        self.assertNotEqual(refreshed["refresh_token"], credentials["refresh_token"])
        self.assertFalse(MobileApiSession.objects.get(pk=session.pk).revoked_at)

        with self.assertRaises(ApiError):
            rotate_refresh_token(credentials["refresh_token"])
        self.assertIsNotNone(MobileApiSession.objects.get(pk=session.pk).revoked_at)

    def test_bearer_middleware_binds_valid_user_and_rejects_expired_token(self):
        session, credentials = issue_mobile_session(
            user=self.user,
            device_id="test-install-uuid-002",
            device_name="Android test",
        )
        factory = RequestFactory()
        request = factory.get(
            "/api/v1/me/",
            HTTP_AUTHORIZATION=f"Bearer {credentials['access_token']}",
        )
        middleware = MobileApiAuthenticationMiddleware(
            lambda current: self.assertEqual(current.user.pk, self.user.pk)
            or self.assertTrue(current.mobile_api_authenticated)
            or self.assertTrue(current._dont_enforce_csrf_checks)
        )
        self.assertIsNone(middleware(request))

        MobileApiSession.objects.filter(pk=session.pk).update(
            access_expires_at=timezone.now() - timedelta(seconds=1)
        )
        expired = factory.get(
            "/api/v1/me/",
            HTTP_AUTHORIZATION=f"Bearer {credentials['access_token']}",
        )
        response = MobileApiAuthenticationMiddleware(lambda _request: None)(expired)
        self.assertEqual(response.status_code, 401)

    def test_password_change_invalidates_access_and_refresh_credentials(self):
        session, credentials = issue_mobile_session(
            user=self.user,
            device_id="test-install-uuid-003",
            device_name="Android test",
        )
        self.user.set_password("A-new-strong-password-43")
        self.user.save(update_fields=["password"])

        request = RequestFactory().get(
            "/api/v1/me/",
            HTTP_AUTHORIZATION=f"Bearer {credentials['access_token']}",
        )
        response = MobileApiAuthenticationMiddleware(lambda _request: None)(request)
        self.assertEqual(response.status_code, 401)

        with self.assertRaises(ApiError):
            rotate_refresh_token(credentials["refresh_token"])
        session.refresh_from_db()
        self.assertIsNotNone(session.revoked_at)

    def test_workspace_header_requires_owner_or_active_membership(self):
        own = Organization.objects.create(
            name="Own mobile workspace",
            slug="own-mobile-workspace",
            schema_name="own_mobile_workspace",
            organization_type=Organization.TYPE_WORKSHOP,
            owner=self.user,
            status="active",
        )
        other = Organization.objects.create(
            name="Other mobile workspace",
            slug="other-mobile-workspace",
            schema_name="other_mobile_workspace",
            organization_type=Organization.TYPE_WORKSHOP,
            status="active",
        )
        middleware = TenantMiddleware(lambda request: request.organization)

        allowed_request = RequestFactory().get(
            "/api/v1/inventory/alerts/",
            HTTP_X_ORGANIZATION_ID=str(own.pk),
        )
        allowed_request.user = self.user
        allowed_request.role_panel_key = "api"
        self.assertEqual(middleware.resolve_organization(allowed_request).pk, own.pk)

        denied_request = RequestFactory().get(
            "/api/v1/inventory/alerts/",
            HTTP_X_ORGANIZATION_ID=str(other.pk),
        )
        denied_request.user = self.user
        denied_request.role_panel_key = "api"
        denied_request.organization_selection_error = False
        self.assertIsNone(middleware.resolve_organization(denied_request))
        self.assertTrue(denied_request.organization_selection_error)
