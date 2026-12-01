from unittest.mock import Mock, patch

from django.core.management import call_command
from django.test import TestCase

from saas.models import Organization
from saas.management.commands.verify_tenant_schema_health import SHARED_REQUIRED_COLUMNS


class TenantMigrationSafetyTests(TestCase):
    def test_public_health_check_excludes_tenant_only_device_table(self):
        self.assertNotIn(("devices_device", "device_type"), SHARED_REQUIRED_COLUMNS)
        self.assertNotIn(("devices_device", "serial_number"), SHARED_REQUIRED_COLUMNS)

    def setUp(self):
        Organization.objects.create(
            name="Existing tenant",
            slug="existing-tenant",
            schema_name="existing_tenant",
            status="active",
        )
        Organization.objects.create(
            name="Legacy tenant without schema",
            slug="legacy-missing-tenant",
            schema_name="legacy_missing_tenant",
            status="active",
        )

    @patch(
        "saas.management.commands.migrate_tenant_schemas.Command._existing_schemas",
        return_value={"public", "existing_tenant"},
    )
    @patch("django_tenants.migration_executors.get_executor")
    def test_existing_only_never_sends_missing_schema_to_executor(self, get_executor, _existing):
        executor = Mock()
        get_executor.return_value.return_value = executor

        call_command(
            "migrate_tenant_schemas",
            existing_only=True,
            executor="standard",
            verbosity=0,
        )

        executor.run_migrations.assert_called_once_with(tenants=["existing_tenant"])

    @patch(
        "saas.management.commands.migrate_tenant_schemas.Command._existing_schemas",
        return_value={"public"},
    )
    def test_specific_missing_schema_is_rejected(self, _existing):
        with self.assertRaisesMessage(Exception, "does not exist"):
            call_command(
                "migrate_tenant_schemas",
                schema="legacy_missing_tenant",
                existing_only=True,
                verbosity=0,
            )
