from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db.models.signals import pre_save
from django.dispatch import receiver

from .context import get_current_organization_id
from .models import TenantOwnedModel


def _related_organization_id(instance, field):
    related_id = getattr(instance, field.attname, None)
    if not related_id or field.name == "organization":
        return None
    related_model = field.remote_field.model
    try:
        related_model._meta.get_field("organization")
    except Exception:
        return None
    manager = getattr(related_model, "all_objects", related_model._base_manager)
    return manager.filter(pk=related_id).values_list("organization_id", flat=True).first()


@receiver(pre_save)
def assign_current_organization(sender, instance, **kwargs):
    if not isinstance(instance, TenantOwnedModel):
        return
    if getattr(instance, "skip_auto_organization", False):
        return

    organization_id = getattr(instance, "organization_id", None)
    if not organization_id:
        for relation_name in (
            "repair", "part_request", "part", "warranty", "invoice",
            "customer", "device", "bank", "checkbook",
        ):
            try:
                related = getattr(instance, relation_name, None)
            except Exception:
                related = None
            related_organization_id = getattr(related, "organization_id", None) if related is not None else None
            if related_organization_id:
                organization_id = related_organization_id
                break
        if not organization_id:
            organization_id = get_current_organization_id()
        if not organization_id:
            try:
                from .models import Organization
                organization_id = (
                    Organization.objects.filter(is_default=True, status__in=["trial", "active"])
                    .values_list("id", flat=True)
                    .first()
                )
            except Exception:
                organization_id = None
        if organization_id:
            instance.organization_id = organization_id

    # Protect the row boundary itself: a tenant-owned child must never point at
    # a tenant-owned parent from another organization. This catches accidental
    # use of all_objects and malformed cross-tenant POST identifiers at save time.
    if not getattr(instance, "organization_id", None):
        return
    mismatches = []
    cross_tenant_fields = set(getattr(instance, "cross_tenant_relation_fields", ()))
    for field in instance._meta.fields:
        if not getattr(field, "many_to_one", False) and not getattr(field, "one_to_one", False):
            continue
        if field.name in cross_tenant_fields:
            continue
        related_organization_id = _related_organization_id(instance, field)
        if related_organization_id and int(related_organization_id) != int(instance.organization_id):
            mismatches.append(field.name)
    if mismatches:
        raise ValidationError({
            "organization": (
                "رابطه بین کاربران نامعتبر است. سازمان رکورد با این فیلدها یکسان نیست: "
                + "، ".join(sorted(mismatches))
            )
        })
