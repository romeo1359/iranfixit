from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from repairs.auth_views import users_for_login_identifier, users_for_phone
from saas.models import AccountProfile


@override_settings(ENABLE_DJANGO_TENANTS=False)
class LoginCompatibility27097Tests(TestCase):
    def setUp(self):
        self.User = get_user_model()

    def _account(self, username, password, phone):
        user = self.User.objects.create_user(username=username, password=password)
        AccountProfile.objects.create(
            user=user,
            phone=phone,
            public_role="individual",
            status="active",
        )
        return user

    def test_legacy_formatted_profile_phone_resolves(self):
        user = self._account("legacy-format-user", "StrongPass-27097", "+98 913 264 4900")
        self.assertIn(user, users_for_phone("09132644900"))

    def test_duplicate_phone_returns_all_login_candidates(self):
        first = self._account("duplicate-one", "FirstPass-27097", "09120000197")
        second = self._account("duplicate-two", "SecondPass-27097", "0098 912 000 0197")
        candidates = users_for_login_identifier("09120000197")
        self.assertIn(first, candidates)
        self.assertIn(second, candidates)

    def test_explicit_username_remains_first_candidate(self):
        direct = self._account("09120000297", "DirectPass-27097", "09120000997")
        other = self._account("other-297", "OtherPass-27097", "09120000297")
        candidates = users_for_login_identifier("09120000297")
        self.assertEqual(candidates[0], direct)
        self.assertIn(other, candidates)
