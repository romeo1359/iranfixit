from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Check that required user-interface assets exist."

    REQUIRED_ASSETS = (
        "repairs/static/repairs/css/fonts.css",
        "repairs/static/vendor/bootstrap/bootstrap.min.css",
        "templates/partials/local_fonts.html",
        "templates/public_home.html",
        "templates/public_repair_request.html",
    )

    def handle(self, *args, **options):
        base_dir = Path(settings.BASE_DIR)
        missing = [name for name in self.REQUIRED_ASSETS if not (base_dir / name).is_file()]
        if missing:
            raise CommandError("Required user-interface assets were not found: " + ", ".join(missing))
        self.stdout.write(self.style.SUCCESS("Required user-interface assets and static paths are valid."))
