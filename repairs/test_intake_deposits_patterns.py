import json

from django.http import QueryDict
from django.test import SimpleTestCase

from repairs.repair_services import parse_extra_device_records
from repairs.sms_catalog import SMS_PATTERN_CODES


class MultiDeviceDepositPayloadTests(SimpleTestCase):
    def test_secondary_device_deposit_and_destination_survive_payload_parse(self):
        post_data = QueryDict("", mutable=True)
        post_data["extra_devices_payload"] = json.dumps([{
            "device_type": "گوشی",
            "imei": "000000000000000",
            "deposit": "1250000",
            "deposit_method": "transfer",
            "deposit_bank": "17",
            "deposit_cash_box": "",
            "deposit_card_reader": "",
        }], ensure_ascii=False)

        rows, error = parse_extra_device_records(post_data, default_device_type="گوشی")

        self.assertEqual(error, "")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["deposit"], "1250000")
        self.assertEqual(rows[0]["deposit_method"], "transfer")
        self.assertEqual(rows[0]["deposit_bank"], "17")

    def test_required_customer_sms_patterns_are_registered(self):
        self.assertIn("delivery_proxy_verification", SMS_PATTERN_CODES)
        self.assertIn("repair_estimate_verification", SMS_PATTERN_CODES)
        self.assertIn("online_repair_registered", SMS_PATTERN_CODES)
