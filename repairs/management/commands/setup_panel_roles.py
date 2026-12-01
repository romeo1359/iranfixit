from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError

ROLE_TO_GROUP = {
    "admin": "پنل: مدیر کل",
    "manager": "پنل: مدیر",
    "reception": "پنل: پذیرش",
    "finance": "پنل: مالی",
    "technician": "پنل: تکنسین",
    "courier": "پنل: پیک",
    "seller": "پنل: فروشنده قطعه",
    "parts_seller": "پنل: قطعه‌فروش تعمیرگاه",
}


class Command(BaseCommand):
    help = "Create panel role groups and optionally assign one role to a user."

    def add_arguments(self, parser):
        parser.add_argument("--username", help="Username to assign a role to")
        parser.add_argument("--role", choices=ROLE_TO_GROUP.keys(), help="Role to assign")
        parser.add_argument("--clear", action="store_true", help="Remove other panel roles from the user before assigning")

    def handle(self, *args, **options):
        for group_name in ROLE_TO_GROUP.values():
            Group.objects.get_or_create(name=group_name)
        self.stdout.write(self.style.SUCCESS("Panel role groups are ready."))

        username = options.get("username")
        role = options.get("role")
        if not username and not role:
            return
        if not username or not role:
            raise CommandError("Use both --username and --role.")

        User = get_user_model()
        try:
            user = User.objects.get(username=username)
        except User.DoesNotExist as exc:
            raise CommandError(f"User not found: {username}") from exc

        if options.get("clear"):
            user.groups.remove(*Group.objects.filter(name__in=ROLE_TO_GROUP.values()))
        group = Group.objects.get(name=ROLE_TO_GROUP[role])
        user.groups.add(group)
        self.stdout.write(self.style.SUCCESS(f"Assigned {username} to {group.name}."))
