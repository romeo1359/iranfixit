from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from .models import (
    Organization,
    OrganizationModuleSubscription,
    PlanModule,
    ProductModule,
    Subscription,
    SubscriptionPlan,
)
from .services import active_module_codes_for, active_subscription_for, reconcile_subscription_entitlements


class PanelExpiryCommercialStateTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user("expiry-owner", password="x")
        self.organization = Organization.objects.create(
            name="Expiry workshop",
            slug="expiry-workshop-98",
            schema_name="expiry_workshop_98",
            owner=self.owner,
            status="active",
        )
        self.free, _ = SubscriptionPlan.objects.update_or_create(
            code="free",
            defaults={"name": "رایگان", "duration_months": 18, "price_toman": 0, "is_active": True},
        )
        self.annual, _ = SubscriptionPlan.objects.update_or_create(
            code="annual-panel",
            defaults={
                "name": "پنل سالانه", "duration_months": 12,
                "price_toman": Decimal("9900000"), "is_active": True,
            },
        )
        self.core = ProductModule.objects.create(name="پذیرش", code="core-98", is_core=True)
        self.addon = ProductModule.objects.create(
            name="حسابداری", code="accounting-98", monthly_price_toman=Decimal("100000")
        )
        PlanModule.objects.create(plan=self.free, module=self.core, included=True)

    def _expired_annual_with_live_addon(self):
        now = timezone.now()
        annual = Subscription.objects.create(
            organization=self.organization,
            plan=self.annual,
            status="active",
            starts_at=now - timedelta(days=366),
            ends_at=now - timedelta(minutes=1),
            amount_toman=Decimal("9900000"),
        )
        addon = OrganizationModuleSubscription.objects.create(
            organization=self.organization,
            module=self.addon,
            status="active",
            starts_at=now - timedelta(days=30),
            ends_at=now + timedelta(days=200),
            amount_toman=Decimal("100000"),
        )
        return annual, addon

    def test_expired_annual_falls_back_to_fresh_18_month_free_and_expires_addon(self):
        annual, addon = self._expired_annual_with_live_addon()
        active = active_subscription_for(self.organization)
        annual.refresh_from_db()
        addon.refresh_from_db()
        self.assertEqual(active.plan.code, "free")
        self.assertEqual(active.status, "active")
        self.assertGreater(active.ends_at, timezone.now() + timedelta(days=17 * 30))
        self.assertEqual(annual.status, "expired")
        self.assertEqual(addon.status, "expired")
        self.assertLessEqual(addon.ends_at, timezone.now())
        self.assertNotIn(self.addon.code, active_module_codes_for(self.organization))
        self.assertIn(self.core.code, active_module_codes_for(self.organization))

    def test_purchased_module_is_fail_closed_without_annual_panel(self):
        now = timezone.now()
        Subscription.objects.create(
            organization=self.organization,
            plan=self.free,
            status="active",
            starts_at=now,
            ends_at=now + timedelta(days=500),
        )
        addon = OrganizationModuleSubscription.objects.create(
            organization=self.organization,
            module=self.addon,
            status="active",
            starts_at=now,
            ends_at=now + timedelta(days=200),
        )
        self.assertNotIn(self.addon.code, active_module_codes_for(self.organization))
        result = reconcile_subscription_entitlements(self.organization)
        addon.refresh_from_db()
        self.assertEqual(result["disabled_modules"], 1)
        self.assertEqual(addon.status, "expired")

    def test_active_annual_keeps_purchased_module_available(self):
        now = timezone.now()
        Subscription.objects.create(
            organization=self.organization,
            plan=self.annual,
            status="active",
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=364),
        )
        OrganizationModuleSubscription.objects.create(
            organization=self.organization,
            module=self.addon,
            status="active",
            starts_at=now,
            ends_at=now + timedelta(days=200),
        )
        self.assertIn(self.addon.code, active_module_codes_for(self.organization))

    def test_expired_free_plan_does_not_self_renew_forever(self):
        now = timezone.now()
        Subscription.objects.create(
            organization=self.organization,
            plan=self.free,
            status="active",
            starts_at=now - timedelta(days=600),
            ends_at=now - timedelta(days=1),
        )
        self.assertIsNone(active_subscription_for(self.organization))
        self.assertEqual(Subscription.objects.filter(organization=self.organization).count(), 1)
