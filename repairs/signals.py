from __future__ import annotations

import uuid

from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from saas.models import AccountProfile

from .models import IranCity, IranProvince, PartOffer, PartRequest, RepairNotification
from .realtime import organization_group, publish, publish_to_organization, publish_to_user


def _invalidate_supplier_market_source(**_kwargs):
    """Invalidate the shared marketplace snapshot after committed request/offer changes."""
    def bump_version():
        try:
            cache.set("parts-market:source-version", uuid.uuid4().hex, timeout=86400)
        except Exception:
            pass

    transaction.on_commit(bump_version)


post_save.connect(_invalidate_supplier_market_source, sender=PartRequest, dispatch_uid="supplier_market_request_cache_save")
post_delete.connect(_invalidate_supplier_market_source, sender=PartRequest, dispatch_uid="supplier_market_request_cache_delete")
post_save.connect(_invalidate_supplier_market_source, sender=PartOffer, dispatch_uid="supplier_market_offer_cache_save")
post_delete.connect(_invalidate_supplier_market_source, sender=PartOffer, dispatch_uid="supplier_market_offer_cache_delete")


def _clear_geography_catalog_cache(**_kwargs):
    # Province/city choices are cached because nearly every profile form uses
    # them. Administrative edits must become visible immediately.
    from .geography import iran_location_catalog

    iran_location_catalog.cache_clear()


post_save.connect(_clear_geography_catalog_cache, sender=IranProvince, dispatch_uid="iranfixit_geo_province_saved")
post_delete.connect(_clear_geography_catalog_cache, sender=IranProvince, dispatch_uid="iranfixit_geo_province_deleted")
post_save.connect(_clear_geography_catalog_cache, sender=IranCity, dispatch_uid="iranfixit_geo_city_saved")
post_delete.connect(_clear_geography_catalog_cache, sender=IranCity, dispatch_uid="iranfixit_geo_city_deleted")


@receiver(post_save, sender=PartRequest, dispatch_uid="realtime_part_request")
def part_request_realtime(sender, instance, created, **kwargs):
    if instance.status not in {"open", "quoted"}:
        return
    publish(
        ["rt_suppliers"],
        title="درخواست جدید قطعه" if created else "به‌روزرسانی درخواست قطعه",
        message=f"{instance.part_name} برای {instance.device_brand} {instance.device_model}".strip(),
        level="info",
        link="/repairs/parts-market/",
        event="part_request",
    )


@receiver(post_save, sender=PartOffer, dispatch_uid="realtime_part_offer")
def part_offer_realtime(sender, instance, created, **kwargs):
    request = instance.part_request
    publish_to_organization(
        request.organization_id,
        title="پیشنهاد جدید قطعه" if created else "پیشنهاد قطعه به‌روزرسانی شد",
        message=f"برای {request.part_name} یک پیشنهاد قیمت ثبت یا به‌روزرسانی شد.",
        level="success" if created else "info",
        link="/repairs/parts-market/",
        event="part_offer",
    )
    if instance.seller.user_id and instance.status in {"accepted", "rejected", "returned"}:
        publish_to_user(
            instance.seller.user_id,
            title="وضعیت پیشنهاد قطعه",
            message=f"پیشنهاد {request.part_name}: {instance.get_status_display()}",
            level="success" if instance.status == "accepted" else "warning",
            link="/repairs/parts-market/",
            event="part_offer_status",
        )


@receiver(post_save, sender=RepairNotification, dispatch_uid="realtime_repair_notification")
def repair_notification_realtime(sender, instance, created, **kwargs):
    if not created:
        return
    publish_to_organization(
        instance.organization_id or instance.repair.organization_id,
        title=instance.get_kind_display(),
        message=instance.message,
        level="success" if instance.kind in {"customer_paid", "pickup_fee_paid"} else "info",
        link=instance.link if (instance.link or "").startswith("/") else "/repairs/notifications/",
        event="repair_notification",
    )


@receiver(post_save, sender=AccountProfile, dispatch_uid="realtime_registration")
def registration_realtime(sender, instance, created, **kwargs):
    if created and instance.status == "pending":
        publish(
            ["rt_platform_admins"],
            title="درخواست عضویت جدید",
            message=f"{instance.full_name} برای نقش {instance.get_public_role_display()} ثبت‌نام کرد.",
            level="info",
            link="/saas-admin/registrations/",
            event="registration",
        )


# Minimal cross-tenant IMEI history is anonymized and written only to the shared schema.
def _schedule_imei_history_update(repair_id, organization_id, schema_name):
    from .imei_history import update_repair_history
    def persist():
        try:
            update_repair_history(repair_id=repair_id, organization_id=organization_id, schema_name=schema_name)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Could not refresh pseudonymous platform IMEI history")
    transaction.on_commit(persist, robust=True)


def _index_repair_imei_history(sender, instance, **kwargs):
    from django.db import connection
    if not instance.organization_id:
        return
    schema_name = getattr(connection, "schema_name", "")
    if not schema_name or schema_name == "public":
        return
    _schedule_imei_history_update(instance.pk, instance.organization_id, schema_name)


from .models import Repair, RepairIssueCost
post_save.connect(_index_repair_imei_history, sender=Repair, dispatch_uid="platform_imei_history_repair_save")
post_save.connect(lambda sender, instance, **kwargs: _index_repair_imei_history(sender, instance.repair, **kwargs), sender=RepairIssueCost, dispatch_uid="platform_imei_history_issue_save")


from devices.models import Device

def _index_device_imei_history(sender, instance, **kwargs):
    from django.db import connection
    schema_name = getattr(connection, "schema_name", "")
    if not schema_name or schema_name == "public":
        return
    for repair_id, organization_id in Repair.all_objects.filter(device_id=instance.pk).values_list("pk", "organization_id"):
        if organization_id:
            _schedule_imei_history_update(repair_id, organization_id, schema_name)

post_save.connect(_index_device_imei_history, sender=Device, dispatch_uid="platform_imei_history_device_save")
