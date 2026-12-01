from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from saas.models import AccountProfile


class PlatformUserSearchTests(TestCase):
    def test_business_name_is_searchable(self):
        User = get_user_model()
        admin = User.objects.create_superuser("platform-admin", "admin@example.test", "safe-test-password")
        workshop_user = User.objects.create_user("workshop-user", password="safe-test-password")
        AccountProfile.objects.create(
            user=workshop_user,
            phone="09120000000",
            public_role="workshop_owner",
            status="active",
            organization_name="تعمیرگاه جستجوی ویژه",
        )
        self.client.force_login(admin)

        response = self.client.get(reverse("saas:users"), {"q": "جستجوی ویژه"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item.pk for item in response.context["users"]], [workshop_user.pk])
