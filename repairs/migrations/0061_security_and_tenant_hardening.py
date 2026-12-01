import base64
import hashlib

from cryptography.fernet import Fernet
from django.conf import settings
from django.core import signing
from django.db import migrations


PREFIX = "fernet:v1:"


def _cipher():
    material = f"iranfixit-device-password-v1:{settings.SECRET_KEY}".encode("utf-8")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(material).digest()))


def encrypt_legacy_device_passwords(apps, schema_editor):
    Repair = apps.get_model("repairs", "Repair")
    cipher = _cipher()
    rows = Repair.objects.exclude(device_password_secret="").exclude(device_password_secret__startswith=PREFIX)
    for row in rows.iterator(chunk_size=300):
        try:
            payload = signing.loads(row.device_password_secret, salt="repair-device-password")
            raw = str(payload.get("value", ""))
        except signing.BadSignature:
            # Preserve unknown values rather than destroying data. Runtime access
            # treats malformed legacy values as unreadable.
            continue
        row.device_password_secret = PREFIX + cipher.encrypt(raw.encode("utf-8")).decode("ascii")
        row.save(update_fields=["device_password_secret"])


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0060_sms_scenarios_and_resend_receipt"),
    ]

    operations = [
        migrations.RunPython(encrypt_legacy_device_passwords, migrations.RunPython.noop),
    ]
