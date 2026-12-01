from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from repairs.auth_views import _credit_signup_referral_reward
from saas.models import AccountProfile, ReferralProgramSetting, ReferralSignupReward


class ReferralSignupRewardTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.referrer = self.User.objects.create_user(username="09120000001", password="safe-password-1")
        self.referred = self.User.objects.create_user(username="09120000002", password="safe-password-2")
        self.referrer_profile = AccountProfile.objects.create(
            user=self.referrer, phone="09120000001", status="active"
        )
        self.referred_profile = AccountProfile.objects.create(
            user=self.referred,
            phone="09120000002",
            status="active",
            referred_by=self.referrer,
        )
        self.setting = ReferralProgramSetting.current()

    def test_verified_signup_reward_is_credited_once_and_auditable(self):
        self.setting.is_active = False
        self.setting.signup_reward_enabled = True
        self.setting.signup_reward_toman = Decimal("25000")
        self.setting.save()

        first = _credit_signup_referral_reward(
            referrer=self.referrer, referred_profile=self.referred_profile
        )
        second = _credit_signup_referral_reward(
            referrer=self.referrer, referred_profile=self.referred_profile
        )

        self.referrer_profile.refresh_from_db()
        self.assertEqual(first, Decimal("25000"))
        self.assertEqual(second, Decimal("0"))
        self.assertEqual(self.referrer_profile.referral_balance_toman, Decimal("25000"))
        self.assertEqual(ReferralSignupReward.objects.count(), 1)

    def test_signup_reward_is_off_by_default(self):
        self.setting.is_active = True
        self.setting.signup_reward_enabled = False
        self.setting.signup_reward_toman = Decimal("25000")
        self.setting.save()

        amount = _credit_signup_referral_reward(
            referrer=self.referrer, referred_profile=self.referred_profile
        )

        self.referrer_profile.refresh_from_db()
        self.assertEqual(amount, Decimal("0"))
        self.assertEqual(self.referrer_profile.referral_balance_toman, Decimal("0"))
        self.assertFalse(ReferralSignupReward.objects.exists())

    def test_cannot_credit_a_profile_for_another_referrer(self):
        other_referrer = self.User.objects.create_user(username="09120000003", password="safe-password-3")
        amount = _credit_signup_referral_reward(
            referrer=other_referrer, referred_profile=self.referred_profile
        )
        self.assertEqual(amount, Decimal("0"))
        self.assertFalse(ReferralSignupReward.objects.exists())
