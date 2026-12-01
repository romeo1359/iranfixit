from django.core.management.base import BaseCommand, CommandError

from repairs.imei_flow import validate_imei
from repairs.views import lookup_local_imei_identity, lookup_tac_external


class Command(BaseCommand):
    help = "Check the configured online IMEI provider and the approved local TAC fallback."

    def add_arguments(self, parser):
        parser.add_argument("--imei", required=True, help="A valid 15-digit IMEI used only for this lookup test.")

    def handle(self, *args, **options):
        validation = validate_imei(options["imei"])
        if not validation.ok or validation.mode != "online":
            raise CommandError(validation.message or "IMEI is not valid.")

        imei = validation.imei
        masked = f"{imei[:8]}***{imei[-4:]}"
        self.stdout.write(f"Checking IMEI {masked}")

        online, diagnostics = lookup_tac_external(imei, with_diagnostics=True)
        self.stdout.write(
            "Provider status: "
            f"{diagnostics.get('status')} | "
            f"attempted={diagnostics.get('attempted', 0)} | "
            f"providers={diagnostics.get('providers', 0)}"
        )
        if online:
            self.stdout.write(self.style.SUCCESS(
                f"Online provider OK: {online.get('brand', '')} {online.get('model', '')}"
            ))
            return

        self.stdout.write(self.style.WARNING(
            diagnostics.get("message") or "Online provider returned no trusted result."
        ))
        local = lookup_local_imei_identity(imei, allow_tenant_history=False)
        if local and local.get("trusted"):
            self.stdout.write(self.style.WARNING(
                "Online provider returned no trusted result; approved local fallback is available: "
                f"{local.get('brand', '')} {local.get('marketing_name') or local.get('technical_model', '')}"
            ))
            return

        status = diagnostics.get("status")
        if status in {"key_required", "not_configured", "auth_required", "captcha_challenge"}:
            raise CommandError(
                "Online IMEI provider is not ready for unattended server requests. "
                "Configure IMEI_TAC_LOOKUP_TOKEN or a private URL in IMEI_TAC_LOOKUP_URLS, "
                "then run this command again."
            )
        raise CommandError(
            "Neither the online provider nor the approved project catalog returned a trusted identity. "
            "Check outbound DNS/HTTPS and IMEI_TAC_LOOKUP_URLS / IMEI_TAC_LOOKUP_TOKEN."
        )
