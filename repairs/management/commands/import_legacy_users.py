from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from saas.models import AccountProfile


PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

USER_COLUMNS = [
    "id",
    "family",
    "username",
    "password",
    "email",
    "mobile",
    "mobile_actived",
    "role_id",
    "customer_id",
    "user_id",
    "ethk_id",
    "province",
    "city",
    "expire",
    "enable",
    "created",
]

PROFILE_COLUMNS = ["id", "user_id", "key", "value"]
CODEMELI_COLUMNS = ["id", "user_id", "codemeli", "enable", "created"]

ROLE_MAP = {
    1: {
        "legacy_name": "مدیریت",
        "panel_group": "پنل: مدیر",
        "public_role": "workshop_owner",
    },
    2: {
        "legacy_name": "کاربر عضو",
        "panel_group": "پنل: مدیر",
        "public_role": "workshop_owner",
    },
    3: {
        "legacy_name": "اتحادیه",
        "panel_group": "پنل: مدیر",
        "public_role": "workshop_owner",
    },
}


@dataclass(frozen=True)
class ImportStats:
    created: int = 0
    updated: int = 0
    skipped: int = 0
    renamed: int = 0
    profiles_created: int = 0
    profiles_updated: int = 0

    def add(self, **kwargs):
        values = self.__dict__.copy()
        for key, value in kwargs.items():
            values[key] = values.get(key, 0) + value
        return ImportStats(**values)


def normalize_digits(value):
    if value is None:
        return ""
    return str(value).translate(PERSIAN_DIGITS).strip()


def clean_phone(value):
    raw = normalize_digits(value)
    digits = re.sub(r"\D+", "", raw)
    if digits.startswith("98") and len(digits) == 12:
        digits = "0" + digits[2:]
    return digits[:20]


def clean_text(value):
    return "" if value is None else str(value).strip()


def clean_email(value):
    email = clean_text(value)
    if "@" not in email or "." not in email.rsplit("@", 1)[-1]:
        return ""
    return email[:254]


def clean_national_code(value):
    code = re.sub(r"\D+", "", normalize_digits(value))
    return code if len(code) == 10 else ""


def parse_datetime(value):
    text = clean_text(value)
    if not text or text.startswith("0000-00-00"):
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return timezone.make_aware(parsed, timezone.get_current_timezone())
    return None


def extract_insert_blobs(sql_text, table_name):
    quoted = re.escape(table_name)
    pattern = re.compile(
        rf"INSERT\s+INTO\s+(?:`{quoted}`|{quoted})\s+VALUES\s*(.*?);",
        re.IGNORECASE | re.DOTALL,
    )
    return pattern.findall(sql_text)


def iter_tuple_bodies(values_blob):
    depth = 0
    in_quote = False
    escape = False
    body = []

    for char in values_blob:
        if in_quote:
            body.append(char)
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == "'":
                in_quote = False
            continue

        if char == "'":
            in_quote = True
            if depth:
                body.append(char)
            continue

        if char == "(":
            if depth == 0:
                body = []
            else:
                body.append(char)
            depth += 1
            continue

        if char == ")":
            depth -= 1
            if depth == 0:
                yield "".join(body)
            elif depth > 0:
                body.append(char)
            continue

        if depth:
            body.append(char)


def parse_sql_value(token):
    token = token.strip()
    if not token or token.upper() == "NULL":
        return None
    if len(token) >= 2 and token[0] == "'" and token[-1] == "'":
        return unescape_sql_string(token[1:-1])
    if re.fullmatch(r"-?\d+", token):
        return int(token)
    return token


def unescape_sql_string(value):
    replacements = {
        "0": "\0",
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "b": "\b",
        "Z": "\x1a",
        "\\": "\\",
        "'": "'",
        '"': '"',
    }
    result = []
    escape = False
    for char in value:
        if escape:
            result.append(replacements.get(char, char))
            escape = False
        elif char == "\\":
            escape = True
        else:
            result.append(char)
    if escape:
        result.append("\\")
    return "".join(result)


def parse_sql_row(body):
    fields = []
    token = []
    in_quote = False
    escape = False

    for char in body:
        if in_quote:
            token.append(char)
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == "'":
                in_quote = False
            continue

        if char == "'":
            in_quote = True
            token.append(char)
            continue

        if char == ",":
            fields.append(parse_sql_value("".join(token)))
            token = []
            continue

        token.append(char)

    fields.append(parse_sql_value("".join(token)))
    return fields


def rows_for_table(sql_text, table_name, columns):
    for blob in extract_insert_blobs(sql_text, table_name):
        for body in iter_tuple_bodies(blob):
            values = parse_sql_row(body)
            if len(values) != len(columns):
                continue
            yield dict(zip(columns, values))


def truncate(value, length):
    return clean_text(value)[:length]


class Command(BaseCommand):
    help = "Import legacy CakePHP users into Django auth users and SaaS account profiles."

    def add_arguments(self, parser):
        parser.add_argument("sql_dump", help="Path to the legacy CakePHP .sql dump.")
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write changes. Without this flag the command only reports a dry-run.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Import only the first N legacy users, useful for testing.",
        )

    def handle(self, *args, **options):
        sql_path = Path(options["sql_dump"])
        if not sql_path.exists():
            raise CommandError(f"SQL dump not found: {sql_path}")

        sql_text = sql_path.read_text(encoding="utf-8", errors="replace")
        users = list(rows_for_table(sql_text, "users", USER_COLUMNS))
        if options["limit"]:
            users = users[: options["limit"]]
        profiles = self._legacy_profiles(sql_text)
        national_codes = self._legacy_national_codes(sql_text)

        dry_run = not options["apply"]
        self.stdout.write(
            self.style.WARNING("DRY RUN - no changes will be written.")
            if dry_run
            else self.style.SUCCESS("Applying legacy user import.")
        )
        self.stdout.write(f"Legacy users found: {len(users)}")

        stats = ImportStats()
        if dry_run:
            with transaction.atomic():
                stats = self._import_users(users, profiles, national_codes)
                transaction.set_rollback(True)
        else:
            with transaction.atomic():
                stats = self._import_users(users, profiles, national_codes)

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Legacy user import summary"))
        self.stdout.write(f"created users: {stats.created}")
        self.stdout.write(f"updated users: {stats.updated}")
        self.stdout.write(f"skipped users: {stats.skipped}")
        self.stdout.write(f"renamed usernames: {stats.renamed}")
        self.stdout.write(f"created profiles: {stats.profiles_created}")
        self.stdout.write(f"updated profiles: {stats.profiles_updated}")

    def _legacy_profiles(self, sql_text):
        values = defaultdict(dict)
        for row in rows_for_table(sql_text, "user_profiles", PROFILE_COLUMNS):
            user_id = row.get("user_id")
            key = clean_text(row.get("key"))
            if user_id and key:
                values[int(user_id)][key] = clean_text(row.get("value"))
        return values

    def _legacy_national_codes(self, sql_text):
        values = {}
        for row in rows_for_table(sql_text, "user_codemeli", CODEMELI_COLUMNS):
            user_id = row.get("user_id")
            code = clean_national_code(row.get("codemeli"))
            if user_id and code and int(user_id) not in values:
                values[int(user_id)] = code
        return values

    def _import_users(self, legacy_users, legacy_profiles, legacy_national_codes):
        stats = ImportStats()
        groups = self._groups()

        for legacy in legacy_users:
            legacy_id = int(legacy["id"])
            username, renamed = self._username_for_legacy_user(legacy)
            if renamed:
                stats = stats.add(renamed=1)

            user, created = self._get_or_create_user(legacy_id, username)
            if user is None:
                stats = stats.add(skipped=1)
                continue

            created_at = parse_datetime(legacy.get("created"))
            user.username = username
            user.first_name = truncate(legacy.get("family"), 150)
            user.last_name = ""
            user.email = clean_email(legacy.get("email"))
            user.is_active = bool(int(legacy.get("enable") or 0))
            user.is_staff = False
            if created and created_at:
                user.date_joined = created_at
            if created:
                user.set_unusable_password()
            user.save()

            role = ROLE_MAP.get(int(legacy.get("role_id") or 0), ROLE_MAP[2])
            user.groups.add(groups[role["panel_group"]], groups[f"Legacy: {role['legacy_name']}"])

            profile_created = self._upsert_profile(
                user=user,
                legacy=legacy,
                role=role,
                legacy_profile=legacy_profiles.get(legacy_id, {}),
                national_code=legacy_national_codes.get(legacy_id, ""),
            )
            stats = stats.add(
                created=1 if created else 0,
                updated=0 if created else 1,
                profiles_created=1 if profile_created else 0,
                profiles_updated=0 if profile_created else 1,
            )

        return stats

    def _groups(self):
        names = {role["panel_group"] for role in ROLE_MAP.values()}
        names.update(f"Legacy: {role['legacy_name']}" for role in ROLE_MAP.values())
        return {name: Group.objects.get_or_create(name=name)[0] for name in names}

    def _get_or_create_user(self, legacy_id, username):
        User = get_user_model()
        existing_profile = AccountProfile.objects.filter(
            metadata__legacy_cakephp__user_id=legacy_id
        ).select_related("user").first()
        if existing_profile:
            return existing_profile.user, False

        user = User.objects.filter(username=username).first()
        if user:
            metadata = getattr(user, "saas_profile", None)
            if metadata and metadata.metadata.get("legacy_cakephp", {}).get("user_id") == legacy_id:
                return user, False
            return user, False

        return User(username=username), True

    def _username_for_legacy_user(self, legacy):
        User = get_user_model()
        legacy_id = int(legacy["id"])
        raw_username = normalize_digits(legacy.get("username"))
        mobile = clean_phone(legacy.get("mobile"))
        candidate = raw_username or mobile or f"legacy-user-{legacy_id}"
        candidate = re.sub(r"\s+", "-", candidate.strip())[:150]
        if not candidate:
            candidate = f"legacy-user-{legacy_id}"

        existing_profile = AccountProfile.objects.filter(
            metadata__legacy_cakephp__user_id=legacy_id
        ).select_related("user").first()
        if existing_profile:
            return existing_profile.user.username, False

        existing = User.objects.filter(username=candidate).first()
        if not existing:
            return candidate, False

        existing_legacy_id = None
        try:
            existing_legacy_id = existing.saas_profile.metadata.get("legacy_cakephp", {}).get("user_id")
        except AccountProfile.DoesNotExist:
            existing_legacy_id = None
        if existing_legacy_id == legacy_id:
            return candidate, False

        suffix = f"-legacy-{legacy_id}"
        base = candidate[: 150 - len(suffix)]
        return f"{base}{suffix}", True

    def _upsert_profile(self, user, legacy, role, legacy_profile, national_code):
        legacy_id = int(legacy["id"])
        profile, created = AccountProfile.objects.get_or_create(
            user=user,
            defaults={
                "phone": self._profile_phone(legacy, legacy_id),
                "public_role": role["public_role"],
            },
        )

        profile.public_role = role["public_role"]
        profile.status = "active" if bool(int(legacy.get("enable") or 0)) else "suspended"
        profile.phone = self._profile_phone(legacy, legacy_id)
        profile.province = truncate(legacy.get("province"), 80)
        profile.city = truncate(legacy.get("city"), 80)
        profile.address = clean_text(legacy_profile.get("address"))
        profile.national_code = (
            clean_national_code(legacy_profile.get("codemeli"))
            or national_code
            or profile.national_code
        )
        profile.must_change_password = True

        metadata = profile.metadata or {}
        metadata["legacy_cakephp"] = {
            "user_id": legacy_id,
            "role_id": legacy.get("role_id"),
            "role_name": role["legacy_name"],
            "customer_id": legacy.get("customer_id"),
            "parent_user_id": legacy.get("user_id"),
            "ethk_id": legacy.get("ethk_id"),
            "mobile_actived": legacy.get("mobile_actived"),
            "expire": clean_text(legacy.get("expire")),
            "created": clean_text(legacy.get("created")),
            "username": clean_text(legacy.get("username")),
            "has_legacy_password_hash": bool(clean_text(legacy.get("password"))),
            "profile": {
                key: value
                for key, value in legacy_profile.items()
                if key not in {"address", "codemeli"}
            },
        }
        profile.metadata = metadata
        profile.save()
        return created

    def _profile_phone(self, legacy, legacy_id):
        phone = clean_phone(legacy.get("mobile")) or clean_phone(legacy.get("username"))
        return phone or f"legacy-{legacy_id}"
