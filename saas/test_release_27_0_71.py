from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from repairs.people_views import _save_technician_from_post
from repairs.view_support import active_technicians_for_workshop


ROOT = Path(__file__).resolve().parents[1]


class TechnicianEligibilityTests(SimpleTestCase):
    def test_active_list_contains_only_owner_and_accepted_invites(self):
        organization = SimpleNamespace(id=7, owner_id=11)
        queryset = MagicMock()
        queryset.select_related.return_value = queryset
        queryset.order_by.return_value = queryset

        with patch(
            "repairs.view_support.accepted_technician_membership_rows",
            return_value=[{"id": 1, "user_id": 22}],
        ), patch(
            "repairs.view_support.active_internal_technician_membership_rows",
            return_value=[],
        ), patch(
            "repairs.view_support.reconcile_workshop_owner_technician"
        ), patch(
            "repairs.view_support.reconcile_technician_membership_record"
        ), patch("repairs.view_support.Technician.all_objects") as manager:
            manager.filter.return_value = queryset
            result = active_technicians_for_workshop(organization)

        manager.filter.assert_any_call(
            organization_id=7,
            user_id__in={11, 22},
            status="active",
        )
        self.assertIs(result, queryset)

    def test_workshop_owner_cannot_be_deactivated_or_demoted(self):
        request = SimpleNamespace(
            POST={
                "name": "Workshop owner",
                "status": "inactive",
                "employment_type": "contractor",
            },
            FILES={},
            organization=SimpleNamespace(owner_id=11),
        )
        technician = MagicMock(
            user_id=11,
            organization_id=7,
            profile_image=None,
        )

        with patch(
            "repairs.people_views.canonical_person_location",
            return_value={
                "province": "",
                "city": "",
                "address": "",
                "latitude": None,
                "longitude": None,
            },
        ), patch("repairs.people_views.sync_person_location"):
            saved, error = _save_technician_from_post(request, technician)

        self.assertIsNone(error)
        self.assertIs(saved, technician)
        self.assertEqual(technician.status, "active")
        self.assertEqual(technician.employment_type, "owner")
        technician.save.assert_called_once()


class DefaultOwnerTechnicianUiTests(SimpleTestCase):
    def test_owner_is_preselected_in_all_responsible_technician_forms(self):
        outcome = (ROOT / "templates/repairs/outcome.html").read_text(encoding="utf-8")
        work = (ROOT / "templates/repairs/work.html").read_text(encoding="utf-8")

        self.assertIn("technician.id == default_technician_id", outcome)
        self.assertEqual(work.count("default_technician_id"), 4)
        self.assertIn("مالک / پیش‌فرض", outcome)
        self.assertIn("مالک / پیش‌فرض", work)

    def test_management_list_filters_out_uninvited_legacy_rows(self):
        source = (ROOT / "repairs/people_views.py").read_text(encoding="utf-8")
        self.assertIn("user_id__in=eligible_user_ids", source)
        self.assertIn('"owner"\n                if technician.user_id == owner_id', source)

    def test_empty_legacy_schemas_fall_back_to_shared_operational_schema(self):
        source = (ROOT / "saas/services.py").read_text(encoding="utf-8")
        self.assertIn("table_name = 'technicians_technician'", source)
        self.assertIn("if organization_schema in schema_names", source)
