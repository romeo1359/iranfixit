from pathlib import Path

from django.test import SimpleTestCase

from repairs.people_views import _deduplicate_people_rows, person_profile_financial_role


ROOT = Path(__file__).resolve().parents[1]


class Release27101RegressionTests(SimpleTestCase):
    def test_profile_role_wins_over_separate_financial_subledger(self):
        colleague_profile = type("Profile", (), {"kind": "colleague", "role_title": ""})()
        supplier_profile = type("Profile", (), {"kind": "supplier", "role_title": ""})()
        self.assertEqual(person_profile_financial_role(colleague_profile), "colleague")
        self.assertEqual(person_profile_financial_role(supplier_profile), "internal_seller")

        rows = _deduplicate_people_rows([
            {"source": "party", "role": "internal_seller", "phone": "09120000000", "name": "ایمان"},
            {"source": "person", "role": "colleague", "phone": "09120000000", "name": "ایمان"},
        ])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "person")
        self.assertEqual(rows[0]["role"], "colleague")

    def test_imei_ui_is_compact_grouped_and_auto_lookup(self):
        source = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertIn('placeholder="______-__-______-_"', source)
        self.assertIn("d.slice(0,6),d.slice(6,8),d.slice(8,14),d.slice(14,15)", source)
        self.assertIn("void fetchImeiDetails(digits,requestId);", source)
        self.assertIn("imeiTimer=setTimeout", source)
        self.assertNotIn("setTimeout(()=>fetchImeiDetails(raw),350)", source)
        self.assertEqual(source.count('id="activeRepairCta"'), 1)
        self.assertEqual(source.count('id="deviceCatalogPolicy"'), 1)

    def test_active_repair_message_not_duplicated_in_status(self):
        source = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertEqual(source.count("این IMEI هنوز از سیستم خارج نشده است. قبض فعال:"), 1)
        self.assertNotIn("setImeiStatus('danger',msg)", source)

    def test_repair_entry_does_not_use_phone_only_accountparty_get_or_create(self):
        source = (ROOT / "repairs" / "repair_entry_views.py").read_text(encoding="utf-8")
        self.assertNotIn("AccountParty.objects.get_or_create(\n                phone=phone", source)
        self.assertTrue(
            'account_party_for_phone_role(phone, "colleague")' in source
            or ('kind="colleague"' in source and 'external_organization_id__isnull=True' in source)
        )
