from pathlib import Path

from django.test import TestCase

from repairs.geography import canonical_iran_location, province_city_choices
from repairs.models import IranCity, IranProvince


ROOT = Path(__file__).resolve().parents[1]


class GeographyIntegrityTests(TestCase):
    def setUp(self):
        self.province, _ = IranProvince.objects.get_or_create(
            name="استان آزمون",
            defaults={"slug": "test-province-27-0-72", "sort_order": 999},
        )
        self.city, _ = IranCity.objects.get_or_create(
            province=self.province,
            name="شهرستان آزمون",
            defaults={"slug": "test-city-27-0-72"},
        )

    def test_legacy_numeric_location_ids_resolve_to_names(self):
        self.assertEqual(
            canonical_iran_location(str(self.province.id), str(self.city.id)),
            (self.province.name, self.city.name),
        )

    def test_catalog_contains_dependent_city_choices(self):
        provinces, city_map = province_city_choices()
        self.assertIn(self.province.name, [row.name for row in provinces])
        self.assertIn(self.city.name, city_map[self.province.name])


class RelationshipAndCalendarUiTests(TestCase):
    def test_schema_local_technician_id_is_used_after_reconciliation(self):
        source = (ROOT / "repairs/people_views.py").read_text(encoding="utf-8")
        self.assertIn('technician_ids.get(getattr(connection, "schema_name", ""))', source)

    def test_superadmin_uses_dependent_location_selects_and_jalali_calendars(self):
        template = (ROOT / "templates/saas/user_detail.html").read_text(encoding="utf-8")
        self.assertGreaterEqual(template.count("data-location-province"), 2)
        self.assertGreaterEqual(template.count("data-location-city"), 2)
        self.assertIn('name="panel_ends_at" data-jalali-datepicker', template)
        self.assertIn('name="module_ends_at" data-jalali-datepicker', template)

    def test_workshop_city_has_server_rendered_fallback(self):
        template = (ROOT / "templates/repairs/workshop.html").read_text(encoding="utf-8")
        self.assertIn("{% for city in current_cities %}", template)
