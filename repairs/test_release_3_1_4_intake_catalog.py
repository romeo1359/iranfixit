from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]


class IntakeCatalogAuthorityTests(SimpleTestCase):
    def test_intake_uses_active_canonical_uuid_not_lookup_text(self):
        source = (ROOT / "repairs" / "repair_entry_views.py").read_text(encoding="utf-8")
        self.assertIn('validate_catalog_reference(request.POST.get("device_model_uuid"), "device_model")', source)
        self.assertIn("canonical_model_uuid = selected_catalog_model.canonical_id", source)
        self.assertNotIn('errors["imei"] = "IMEI باید پیش از ثبت', source)

    def test_catalog_endpoint_exposes_canonical_model_uuid(self):
        source = (ROOT / "repairs" / "device_catalog.py").read_text(encoding="utf-8")
        self.assertIn('"canonical_model_uuid": str(row.canonical_id)', source)

    def test_intake_ui_submits_and_syncs_canonical_uuid(self):
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertIn('name="device_model_uuid"', template)
        self.assertIn("data-canonical-model-uuid", template)
        self.assertIn("function syncCanonicalModelReference()", template)

    def test_external_lookup_does_not_promote_catalog_data(self):
        source = (ROOT / "repairs" / "imei_views.py").read_text(encoding="utf-8")
        self.assertIn("External data is advisory only", source)
        self.assertNotIn('logger.exception("Failed to persist online IMEI identity immediately"', source)

    def test_intake_order_and_imei_lookup_are_model_first_and_debounced(self):
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertIn('.device-fields-grid>.device-type-block{order:1}', template)
        self.assertIn('.device-fields-grid>#brandField{order:2}', template)
        self.assertIn('.device-fields-grid>#modelField{order:3}', template)
        self.assertIn('.device-fields-grid>#imeiField,.device-fields-grid>#serialField{order:4}', template)
        self.assertIn('#extraDeviceForm>#extraBrandField{order:2}', template)
        self.assertIn('function hasCanonicalModelSelection()', template)
        self.assertIn('function scheduleMainImeiLookup(digits)', template)
        self.assertIn('setTimeout(()=>{imeiLookupController=new AbortController();void fetchImeiDetails(digits,requestId);},320)', template)
        self.assertNotIn('void fetchImeiDetails(raw)', template)
        self.assertIn('signal:extraImeiLookupController?.signal', template)

    def test_imei_lookup_cannot_replace_canonical_selection_or_leak_to_extra_device(self):
        template = (ROOT / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertIn('مدل انتخاب‌شده از مخزن مرکزی تغییر نکرد.', template)
        self.assertIn('function extraImeiLookupIsCurrent(digits,requestId)', template)
        self.assertIn('extraImeiLookupController?.abort()', template)
        self.assertNotIn('selectRepairType(d.device_type)', template)
        self.assertNotIn('if(d.trusted&&d.device_type){const type=document.getElementById(\'extraDeviceType\')', template)
