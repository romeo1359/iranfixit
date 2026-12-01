from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from saas.models import AccountProfile, Organization, OrganizationMembership


class OrganizationMembershipPhoneUniquenessTests(TestCase):
    def setUp(self):
        self.User = get_user_model()

    def organization(self, slug):
        return Organization.objects.create(
            name=slug,
            slug=slug,
            schema_name=slug.replace("-", "_"),
            status="active",
        )

    def account(self, username, phone):
        user = self.User.objects.create_user(username=username, password="safe-test-password")
        AccountProfile.objects.create(user=user, phone=phone, status="active")
        return user

    def test_duplicate_phone_is_rejected_within_same_workshop(self):
        workshop = self.organization("phone-unique-workshop")
        first = self.account("phone-first", "09120000001")
        second = self.account("phone-second", "+989120000001")
        OrganizationMembership.objects.create(organization=workshop, user=first, role="reception")

        with self.assertRaises(ValidationError):
            OrganizationMembership.objects.create(organization=workshop, user=second, role="technician")

    def test_same_phone_can_be_used_in_another_workshop(self):
        first_workshop = self.organization("phone-workshop-one")
        second_workshop = self.organization("phone-workshop-two")
        first = self.account("phone-tenant-one", "09120000002")
        second = self.account("phone-tenant-two", "09120000002")

        OrganizationMembership.objects.create(organization=first_workshop, user=first, role="reception")
        OrganizationMembership.objects.create(organization=second_workshop, user=second, role="reception")

    def test_database_constraint_blocks_parallel_or_bulk_duplicate_inserts(self):
        workshop = self.organization("phone-db-constraint")
        first = self.account("phone-db-one", "09120000003")
        second = self.account("phone-db-two", "09120000003")
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrganizationMembership.objects.bulk_create([
                OrganizationMembership(
                    organization=workshop, user=first, role="reception",
                    phone_key="09120000003", phone_unique_enforced=True,
                ),
                OrganizationMembership(
                    organization=workshop, user=second, role="technician",
                    phone_key="09120000003", phone_unique_enforced=True,
                ),
            ])
