from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.management import call_command
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase

from repairs.context_processors import topbar_alerts
from saas.context_processors import saas_context
from saas.middleware import SiteAvailabilityMiddleware


class SuperadminLoginPerformanceTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_login_skips_site_status_database_lookup(self):
        request = self.factory.get("/saas-admin/login/")
        request.user = AnonymousUser()
        middleware = SiteAvailabilityMiddleware(lambda _request: HttpResponse("ok"))

        with patch.object(
            middleware,
            "_site_status",
            side_effect=AssertionError("login must not query platform status"),
        ):
            response = middleware(request)

        self.assertEqual(response.status_code, 200)

    def test_login_context_skips_platform_branding_lookup(self):
        request = self.factory.get("/saas-admin/login/")
        request.user = AnonymousUser()

        with patch(
            "saas.context_processors.PlatformBrandingSetting.current",
            side_effect=AssertionError("login must not query branding"),
        ):
            context = saas_context(request)

        self.assertIn("app_version", context)
        self.assertIsNone(context["platform_branding"])


class SuperadminTopbarPerformanceTests(TestCase):
    def test_plain_superadmin_topbar_performs_no_database_queries(self):
        user = get_user_model().objects.create_superuser(
            "fast-admin", "fast-admin@example.test", "safe-test-password"
        )
        request = RequestFactory().get("/saas-admin/")
        request.user = user
        request.session = {}

        with self.assertNumQueries(0):
            context = topbar_alerts(request)

        self.assertEqual(context["topbar_courier_count"], 0)


class LocalWorkerTests(TestCase):
    def test_local_worker_once_is_safe_dry_run(self):
        output = StringIO()

        # The command normally refreshes DB connections between worker passes;
        # a single-pass invocation inside TestCase must keep its transactional
        # test connection so SQLite's deferred tenant FK checks stay coherent.
        with patch("repairs.management.commands.run_local_worker.close_old_connections"):
            call_command("run_local_worker", once=True, interval=5, stdout=output)

        self.assertIn("SMS dry-run=True", output.getvalue())
