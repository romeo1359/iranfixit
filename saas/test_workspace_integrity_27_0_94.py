from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from repairs.models import PartSeller
from saas.models import AccountProfile, Organization, OrganizationMembership
from saas.services import approve_profile_on_public_schema, role_home_url


@override_settings(ENABLE_DJANGO_TENANTS=False)
class BusinessWorkspaceIntegrity27094Tests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="09120000994",
            password="StrongPass-994",
            first_name="تامین",
            last_name="کننده",
        )
        self.profile = AccountProfile.objects.create(
            user=self.user,
            public_role="supplier",
            status="active",
            phone="09120000994",
            organization_name="تامین تست",
            province="تهران",
            city="تهران",
            metadata={"provisioning_state": "ready"},
        )

    def test_ready_metadata_without_workspace_is_not_treated_as_ready(self):
        self.assertEqual(role_home_url(self.user), "/account/status/")

    def test_idempotent_repair_creates_owner_workspace_and_supplier_mirror(self):
        organization = approve_profile_on_public_schema(self.profile)
        self.assertEqual(organization.organization_type, Organization.TYPE_SUPPLIER)
        self.assertEqual(organization.owner_id, self.user.id)
        self.assertTrue(
            OrganizationMembership.objects.filter(
                organization=organization,
                user=self.user,
                role="owner",
                status="active",
            ).exists()
        )
        membership = OrganizationMembership.objects.get(
            organization=organization,
            user=self.user,
            role="owner",
        )
        self.assertEqual(membership.phone_key, "09120000994")
        self.assertTrue(membership.phone_unique_enforced)
        self.assertTrue(
            PartSeller.objects.filter(
                user=self.user,
                organization=organization,
                is_active=True,
            ).exists()
        )
        again = approve_profile_on_public_schema(self.profile)
        self.assertEqual(again.pk, organization.pk)
        self.assertEqual(
            Organization.objects.filter(
                owner=self.user,
                organization_type=Organization.TYPE_SUPPLIER,
                status__in=["pending", "trial", "active"],
            ).count(),
            1,
        )
        self.assertEqual(role_home_url(self.user), "/repairs/parts-market/")
