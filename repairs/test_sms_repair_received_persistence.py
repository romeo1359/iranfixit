from django.test import SimpleTestCase

from repairs.sms_templates import (
    LEGACY_REPAIR_RECEIVED_TEMPLATE,
    _should_upgrade_legacy_repair_received,
)


class RepairReceivedTemplatePersistenceTests(SimpleTestCase):
    def test_only_exact_legacy_seed_is_upgraded(self):
        self.assertTrue(_should_upgrade_legacy_repair_received(LEGACY_REPAIR_RECEIVED_TEMPLATE))
        self.assertFalse(_should_upgrade_legacy_repair_received("custom %device_name% text"))
        self.assertFalse(_should_upgrade_legacy_repair_received("custom text without variables"))
