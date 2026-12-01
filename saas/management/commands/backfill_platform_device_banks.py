from django.core.management.base import BaseCommand

from devices.models import Device, TacDeviceIdentity
from saas.models import (
    Organization,
    PlatformCatalogItem,
    PlatformImeiIdentity,
    PlatformTacIdentity,
)
from saas.services import public_schema_context, tenant_schema_context


class Command(BaseCommand):
    help = "Merge legacy tenant TAC/IMEI observations into the shared platform banks."

    def handle(self, *args, **options):
        with public_schema_context():
            organizations = list(Organization.objects.exclude(schema_name="").values("id", "name", "schema_name"))

        imported_tacs = imported_imeis = skipped = 0
        for organization in organizations:
            try:
                with tenant_schema_context(organization["schema_name"]):
                    legacy_tacs = list(TacDeviceIdentity.objects.values(
                        "tac", "sample_imei", "brand", "technical_model", "marketing_name", "source", "lookup_count"
                    ))
                    devices = list(Device.all_objects.exclude(imei="").values(
                        "imei", "tac", "brand", "model", "technical_model", "marketing_name"
                    ))
            except Exception as exc:
                skipped += 1
                self.stderr.write(f"{organization['schema_name']}: {exc}")
                continue

            observations = {}
            for row in legacy_tacs:
                observations[row["tac"]] = row
            for row in devices:
                digits = "".join(ch for ch in str(row["imei"] or "") if ch.isdigit())
                tac = (row["tac"] or digits[:8])[:8]
                if len(tac) != 8 or tac == "00000000":
                    continue
                observation = observations.setdefault(tac, {
                    "tac": tac,
                    "sample_imei": digits[:15] if len(digits) >= 15 else "",
                    "brand": row["brand"],
                    "technical_model": row["technical_model"] or row["model"],
                    "marketing_name": row["marketing_name"] or row["model"],
                    "source": "history",
                    "lookup_count": 1,
                })
                if len(digits) >= 15 and not observation.get("sample_imei"):
                    observation["sample_imei"] = digits[:15]

            with public_schema_context():
                for row in observations.values():
                    brand = (row["brand"] or "").strip()[:160]
                    model = (row["marketing_name"] or row["technical_model"] or "").strip()[:160]
                    if not brand or not model:
                        continue
                    PlatformCatalogItem.objects.get_or_create(
                        item_type="device_brand", name=brand, category="", parent_name="",
                        defaults={"is_active": True, "description": "انتقال از سابقه پذیرش"},
                    )
                    model_item, _ = PlatformCatalogItem.objects.get_or_create(
                        item_type="device_model", name=model, category="", parent_name=brand,
                        defaults={
                            "factory_model_name": (row["technical_model"] or "")[:180],
                            "is_active": True,
                            "description": "انتقال از سابقه پذیرش",
                        },
                    )
                    source = row["source"] if row["source"] in dict(PlatformTacIdentity.SOURCE_CHOICES) else "history"
                    tac_obj, created = PlatformTacIdentity.objects.update_or_create(
                        tac=row["tac"],
                        defaults={
                            "model_item": model_item,
                            "sample_imei": (row["sample_imei"] or "")[:15],
                            "technical_model": (row["technical_model"] or "")[:180],
                            "source": source,
                            "lookup_count": max(int(row["lookup_count"] or 0), 1),
                            "metadata": {"migrated_from": organization["schema_name"]},
                        },
                    )
                    imported_tacs += int(created)
                    imei = (row["sample_imei"] or "")[:15]
                    if len(imei) == 15:
                        _, imei_created = PlatformImeiIdentity.objects.update_or_create(
                            imei=imei,
                            defaults={
                                "tac": tac_obj,
                                "model_item": model_item,
                                "source": source,
                                "last_organization_id": organization["id"],
                                "metadata": {"migrated_from": organization["schema_name"]},
                            },
                        )
                        imported_imeis += int(imei_created)

                # Preserve every known full IMEI, not only the sample stored on
                # the legacy TAC row.
                for device_row in devices:
                    digits = "".join(ch for ch in str(device_row["imei"] or "") if ch.isdigit())[:15]
                    tac = (device_row["tac"] or digits[:8])[:8]
                    if len(digits) != 15 or digits == "000000000000000" or len(tac) != 8:
                        continue
                    tac_obj = PlatformTacIdentity.objects.select_related("model_item").filter(tac=tac).first()
                    if not tac_obj:
                        continue
                    _, imei_created = PlatformImeiIdentity.objects.update_or_create(
                        imei=digits,
                        defaults={
                            "tac": tac_obj,
                            "model_item": tac_obj.model_item,
                            "source": "history",
                            "last_organization_id": organization["id"],
                            "metadata": {"migrated_from": organization["schema_name"]},
                        },
                    )
                    imported_imeis += int(imei_created)

        self.stdout.write(self.style.SUCCESS(
            f"Shared bank ready: {imported_tacs} TAC, {imported_imeis} IMEI added; {skipped} tenants skipped."
        ))
