from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from customers.models import Customer
from devices.models import Device
from repairs.models import Repair, RepairNotification
from saas.models import (
    AccountProfile,
    Organization,
    OrganizationMembership,
    PlatformCatalogItem,
    ProductModule,
    SaasPurchaseInvoice,
    SupportTicket,
    SupportTicketMessage,
)
from saas.views import _platform_operational_report, _valid_device_model_edit_sibling


class ReleaseRegressionTests(TestCase):
    password = "safe-test-password"

    def setUp(self):
        self.User = get_user_model()
        self.admin = self.User.objects.create_superuser(
            "release-admin", "release-admin@example.test", self.password
        )

    def test_untyped_legacy_device_model_resolves_to_unique_typed_duplicate(self):
        brand = PlatformCatalogItem.objects.create(
            item_type="device_brand", name="Xiaomi", is_active=True
        )
        PlatformCatalogItem.objects.create(
            item_type="device_type", name="گوشی", is_active=True
        )
        valid_model = PlatformCatalogItem.objects.create(
            item_type="device_model",
            name="Redmi A1",
            parent=brand,
            parent_name=brand.name,
            category="گوشی",
            is_active=True,
        )
        legacy_model = PlatformCatalogItem.objects.create(
            item_type="device_model",
            name="Redmi A1",
            parent_name=brand.name,
            is_active=True,
        )

        self.assertEqual(_valid_device_model_edit_sibling(legacy_model), valid_model)

    def organization(self, *, owner=None, slug="release-workspace"):
        return Organization.objects.create(
            name="فضای کاری تست انتشار",
            slug=slug,
            schema_name=slug.replace("-", "_"),
            owner=owner,
            status="active",
        )

    def test_device_model_endpoint_returns_more_than_legacy_120_limit(self):
        self.client.force_login(self.admin)
        PlatformCatalogItem.objects.bulk_create(
            [
                PlatformCatalogItem(
                    item_type="device_model",
                    name=f"Galaxy Test {index:03d}",
                    parent_name="Samsung",
                    sort_order=index,
                )
                for index in range(135)
            ]
        )

        response = self.client.get(
            reverse("repairs:device_catalog_search"),
            {"mode": "models", "brand": "Samsung", "limit": "2000"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(response.json()["results"]), 135)

    def test_closed_ticket_rejects_reply_and_points_user_to_new_ticket(self):
        user = self.User.objects.create_user("ticket-user", password=self.password)
        ticket = SupportTicket.objects.create(
            created_by=user,
            title="گفتگوی بسته",
            status=SupportTicket.STATUS_CLOSED,
        )
        self.client.force_login(user)

        detail = self.client.get(
            reverse("saas:support_ticket_detail", kwargs={"public_id": ticket.public_id})
        )
        self.assertContains(detail, "شروع تیکت جدید")
        self.assertNotContains(detail, 'name="body"')

        response = self.client.post(
            reverse("saas:support_ticket_detail", kwargs={"public_id": ticket.public_id}),
            {"action": "reply", "body": "پاسخ غیرمجاز"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(SupportTicketMessage.objects.filter(ticket=ticket).exists())

    def test_cancelled_invoice_cannot_be_manually_approved(self):
        organization = self.organization()
        invoice = SaasPurchaseInvoice.objects.create(
            organization=organization,
            title="فاکتور ردشده",
            status="cancelled",
        )
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("saas:invoices"),
            {"action": "approve_invoice", "invoice_id": invoice.pk},
        )

        self.assertEqual(response.status_code, 302)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "cancelled")
        page = self.client.get(reverse("saas:invoices"), {"status": "cancelled"})
        self.assertNotContains(page, 'name="action" value="approve_invoice"')

    def test_user_detail_lists_all_missing_modules(self):
        user = self.User.objects.create_user("module-user", password=self.password)
        AccountProfile.objects.create(user=user, phone="09120000001", status="active")
        organization = self.organization(owner=user, slug="module-workspace")
        OrganizationMembership.objects.create(
            organization=organization,
            user=user,
            role="owner",
            status="active",
        )
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse("saas:user_detail", kwargs={"user_id": user.pk})
        )

        self.assertEqual(response.status_code, 200)
        active_count = ProductModule.objects.filter(is_active=True).count()
        options = response.context["organization_rows"][0]["module_options"]
        self.assertEqual(len(options), active_count)
        self.assertGreater(active_count, 1)
        self.assertContains(response, 'name="module_ids"', count=active_count)

    def test_sms_reports_support_scoped_bulk_delete(self):
        organization = self.organization(slug="sms-workspace")
        customer = Customer.all_objects.create(
            organization=organization, name="گیرنده تست", phone="09120000002"
        )
        device = Device.all_objects.create(
            organization=organization,
            customer=customer,
            brand="Samsung",
            model="Test",
        )
        repair = Repair.all_objects.create(
            organization=organization,
            device=device,
            problem="تست گزارش پیامک",
        )
        notification = RepairNotification.all_objects.create(
            organization=organization,
            repair=repair,
            kind="custom_sms",
            channel="sms",
            recipient=customer.phone,
            message="پیام تست",
        )
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("saas:platform_sms_reports"),
            {
                "action": "bulk_delete",
                "selected": [f"{organization.pk}:{notification.pk}"],
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            RepairNotification.all_objects.filter(pk=notification.pk).exists()
        )

    def test_top_cities_uses_current_month_receptions_and_normalizes_label(self):
        for index, city in enumerate(("تهران", "تهران "), start=1):
            organization = self.organization(slug=f"city-workspace-{index}")
            organization.city = city
            organization.save(update_fields=["city", "updated_at"])
            customer = Customer.all_objects.create(
                organization=organization,
                name=f"مشتری شهر {index}",
                phone=f"0912000010{index}",
            )
            device = Device.all_objects.create(
                organization=organization,
                customer=customer,
                brand="Samsung",
                model=f"City {index}",
            )
            Repair.all_objects.create(
                organization=organization,
                device=device,
                problem="آمار ماه جاری",
            )

        report = _platform_operational_report(force_refresh=True)

        tehran = next(row for row in report["top_cities"] if row["name"] == "تهران")
        self.assertEqual(tehran["total"], 2)

    def test_database_backup_download_is_superadmin_only(self):
        response = self.client.get(reverse("saas:database_backup"))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.admin)

        with patch(
            "saas.database_backup.create_database_backup",
            return_value=(BytesIO(b"backup-content"), "dump", "application/octet-stream"),
        ):
            response = self.client.post(reverse("saas:database_backup"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"backup-content")
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertEqual(response["Cache-Control"], "private, no-store, max-age=0")

    def test_announcement_images_are_public_media(self):
        with TemporaryDirectory() as media_root:
            path = Path(media_root) / "platform" / "announcements" / "test.png"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"test-image")
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.get("/media/platform/announcements/test.png")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(b"".join(response.streaming_content), b"test-image")
