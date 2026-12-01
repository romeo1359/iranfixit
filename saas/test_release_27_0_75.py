from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from saas.models import AccountProfile, Organization, OrganizationMembership


class UserCatalogueIsolationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser(
            username="release275_admin",
            email="release275@example.invalid",
            password="StrongRelease275!",
        )
        self.person = User.objects.create_user(
            username="09120002750",
            password="StrongRelease275!",
            first_name="کاربر",
            last_name="آزمایشی",
        )
        AccountProfile.objects.create(
            user=self.person,
            phone="09120002750",
            public_role="individual",
            status="active",
            province="تهران",
            city="تهران",
        )

    def test_superuser_is_not_rendered_as_ordinary_user(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("saas:users"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "09120002750")
        self.assertNotIn(self.admin, response.context["users"])
        self.assertEqual(response.context["user_count"], 1)


class HosseinEtesamReferenceSeedTests(TestCase):
    def test_seed_links_workshop_owner_profile_idempotently(self):
        call_command("seed_hossein_etesam", password="StrongReference275!", profile_only=True, verbosity=0)
        call_command("seed_hossein_etesam", password="StrongReference275!", profile_only=True, verbosity=0)

        User = get_user_model()
        user = User.objects.get(username="09391633608")
        profile = AccountProfile.objects.get(user=user)
        self.assertFalse(user.is_superuser)
        self.assertEqual(user.first_name, "حسین")
        self.assertEqual(user.last_name, "اعتصام")
        self.assertEqual(profile.public_role, "workshop_owner")
        self.assertEqual(profile.phone, "09391633608")
        self.assertEqual(profile.national_code, "1263562272")
        self.assertEqual(profile.province, "اصفهان")
        self.assertEqual(profile.city, "کاشان")
        self.assertEqual(profile.metadata.get("legacy_person_key"), "P003152")
        self.assertTrue(profile.metadata.get("legacy_needs_review"))
        workshop = Organization.objects.get(owner=user, organization_type=Organization.TYPE_WORKSHOP)
        self.assertEqual(workshop.name, "سونی تل")
        self.assertEqual(workshop.phone, "09357603886")
        membership = OrganizationMembership.objects.get(organization=workshop, user=user)
        self.assertEqual(membership.role, "owner")
        self.assertEqual(membership.status, "active")
        self.assertEqual(User.objects.filter(username="09391633608").count(), 1)
