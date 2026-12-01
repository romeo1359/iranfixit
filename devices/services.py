"""Tenant-safe device identity updates.

Public catalog identity is stored by canonical UUID/key values.  A cross-schema
ForeignKey is deliberately not introduced here.
"""

from __future__ import annotations

from django.db import transaction

from .imei import is_valid_luhn_imei, normalize_imei_for_storage
from .models import Device


class DeviceIdentityError(ValueError):
    pass


class DuplicateImeiError(DeviceIdentityError):
    pass


class CanonicalIdentityConflict(DeviceIdentityError):
    pass


@transaction.atomic
def assign_real_imei(
    device: Device,
    raw_imei,
    *,
    canonical_model_uuid=None,
    canonical_model_key: str = "",
) -> Device:
    """Attach a later-discovered real IMEI to this exact device.

    The operation never creates or merges another Device. Conflicts are raised
    for explicit review instead of silently overwriting tenant or canonical data.
    """
    imei = normalize_imei_for_storage(raw_imei)
    if not imei or not is_valid_luhn_imei(imei):
        raise DeviceIdentityError("IMEI واقعی باید ۱۵ رقم و دارای رقم کنترلی معتبر باشد.")

    locked = Device.all_objects.select_for_update().get(pk=device.pk)
    organization_id = locked.organization_id
    duplicate = (
        Device.all_objects.select_for_update()
        .filter(organization_id=organization_id, imei=imei)
        .exclude(pk=locked.pk)
        .first()
    )
    if duplicate:
        raise DuplicateImeiError("این IMEI قبلاً برای دستگاه دیگری در همین فضای کاری ثبت شده است.")

    proposed_uuid = canonical_model_uuid or None
    proposed_key = (canonical_model_key or "").strip()
    if locked.canonical_model_uuid and proposed_uuid and locked.canonical_model_uuid != proposed_uuid:
        raise CanonicalIdentityConflict("مدل canonical شناسایی‌شده با مدل فعلی دستگاه تعارض دارد.")
    if locked.canonical_model_key and proposed_key and locked.canonical_model_key != proposed_key:
        raise CanonicalIdentityConflict("کلید canonical شناسایی‌شده با مدل فعلی دستگاه تعارض دارد.")

    locked.imei = imei
    locked.tac = imei[:8]
    update_fields = ["imei", "tac"]
    if not locked.canonical_model_uuid and proposed_uuid:
        locked.canonical_model_uuid = proposed_uuid
        update_fields.append("canonical_model_uuid")
    if not locked.canonical_model_key and proposed_key:
        locked.canonical_model_key = proposed_key
        update_fields.append("canonical_model_key")
    locked.save(update_fields=update_fields)
    return locked
