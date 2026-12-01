"""Customers, people, technicians, and account statements.

Generated from the former monolithic ``repairs.views`` module.
"""
from .sms_templates import sms_event_is_enabled_for_recipient


from .view_support import *
from .legacy_import_models import LegacyImportMapping, LegacyImportReview
from .person_location import canonical_person_location, sync_person_location
from django.db.models import DecimalField
from django.db.models.functions import Coalesce
from django.core.paginator import Paginator
from collections import defaultdict

COLLEAGUE_ROLE_CHOICES = [
    ("colleague", "همکار"),
    ("customer", "مشتری"),
    ("internal_seller", "قطعه فروش داخلی"),
    ("company", "شرکت"),
]
PERSON_KIND_BY_COLLEAGUE_ROLE = {
    "colleague": "colleague", "customer": "customer",
    "internal_seller": "supplier", "company": "other",
}


def signed_opening_balance(post):
    status = post.get("opening_balance_status", "settled")
    amount = positive_money(post.get("opening_balance_amount"))
    return amount if status == "debtor" else -amount if status == "creditor" else Decimal("0")


def _party_transaction_debit_credit(tx):
    """Mirror billing.services.balances party-ledger semantics for UI rows."""
    amount = Decimal(tx.amount or 0)
    if tx.kind == "sale":
        return (amount, Decimal("0")) if tx.method == "credit" else (Decimal("0"), Decimal("0"))
    if tx.kind == "purchase":
        return (Decimal("0"), amount) if tx.method == "credit" else (Decimal("0"), Decimal("0"))
    if tx.kind == "sale_return":
        return (Decimal("0"), amount) if tx.method == "credit" else (Decimal("0"), Decimal("0"))
    if tx.kind in {"party_debt", "payment", "expense", "petty_out"}:
        return amount, Decimal("0")
    if tx.kind in {"receipt", "party_credit"}:
        return Decimal("0"), amount
    return Decimal("0"), Decimal("0")


def _financial_transaction_event_at(tx):
    """Timestamp used only for ordering/display, anchored to transaction_date."""
    tx_date = getattr(tx, "transaction_date", None)
    if not tx_date:
        return tx.created_at
    local_created = timezone.localtime(tx.created_at) if tx.created_at and timezone.is_aware(tx.created_at) else tx.created_at
    clock = local_created.time().replace(tzinfo=None) if local_created else datetime.min.time()
    return timezone.make_aware(datetime.combine(tx_date, clock), timezone.get_current_timezone())

def person_profile_financial_role(person):
    """Return the only AccountParty kind that may represent this profile."""
    if not person:
        return None
    if person.kind == "supplier":
        return "internal_seller"
    if person.kind in {"customer", "colleague"}:
        return person.kind
    if person.kind == "other" and person.role_title == "شرکت":
        return "company"
    return None


def people_financial_payload(source, obj):
    if source == "customer":
        finance = customer_financial_numbers(obj)
        customer = obj
        party = customer_account_party(obj)
    else:
        party = obj if source == "party" else None
        phone = normalize_phone(getattr(obj, "phone", ""))
        if party is None:
            if source == "person":
                # A profile's selected role is authoritative. Never display a
                # supplier/internal-seller sub-ledger as its colleague account.
                role_hint = person_profile_financial_role(obj)
                party = account_party_for_phone_role(phone, role_hint, allow_fallback=False) if phone and role_hint else None
            else:
                role_hint = "technician" if source == "technician" else "customer"
                party = account_party_for_phone_role(phone, role_hint) if phone else None
        customer = (
            Customer.objects.filter(phone=phone).order_by("id").first()
            if phone and (source != "person" or person_profile_financial_role(obj) == "customer")
            else None
        )
        finance = party_financial_numbers(party) if party else (customer_financial_numbers(customer) if customer else {"balance": Decimal("0")})
        customer = finance.get("customer") if party else customer
    balance = safe_money(finance.get("balance"))
    if balance > 0:
        status, label = "debtor", "بدهکار"
    elif balance < 0:
        status, label = "creditor", "بستانکار"
    else:
        status, label = "settled", "تسویه"
    credit_owner = customer if source == "customer" else (party or customer)
    credit_limit = safe_money(getattr(credit_owner, "credit_limit", 0)) if credit_owner else Decimal("0")
    credit_score = max(1, min(10, int(getattr(credit_owner, "credit_score", 5) or 5)))
    return {
        "balance": balance,
        "amount": abs(balance),
        "status": status,
        "label": label,
        "credit_limit": credit_limit,
        "credit_remaining": max_zero(credit_limit - max_zero(balance)),
        "has_credit_limit": bool(credit_owner and credit_limit > 0),
        "credit_score": credit_score,
        "debt_reminder_enabled": bool(getattr(credit_owner, "debt_reminder_enabled", True)),
        "debt_reminder_interval_days": int(getattr(credit_owner, "debt_reminder_interval_days", 7) or 7),
        "party_id": getattr(party, "pk", None),
        "party_kind": getattr(party, "kind", ""),
        "account_label": (
            f"حساب معین {dict(AccountParty.KIND).get(party.kind, 'مالی')}"
            if party else "مانده فاکتورهای پذیرش" if customer else "حساب معین ثبت نشده"
        ),
        "customer_id": getattr(customer, "pk", None),
    }

PEOPLE_ROLE_PRIORITY = {
    "owner": 100, "manager": 90, "accountant": 80, "reception": 75,
    "technician": 70, "staff": 68, "supplier": 65, "courier": 60,
    "colleague": 50, "other": 20, "customer": 10,
}

PEOPLE_SOURCE_PRIORITY = {"technician": 4, "person": 3, "customer": 2, "party": 1}

def _people_identity_key(row):
    phone = normalize_phone(row.get("phone") if row.get("phone") != "-" else "")
    national_id = only_digits(row.get("national_id") if row.get("national_id") != "-" else "")
    if phone:
        return "phone", phone
    if national_id:
        return "national", national_id
    return row.get("source"), str(row.get("object_id"))

def _deduplicate_people_rows(rows):
    selected = {}
    for row in rows:
        key = _people_identity_key(row)
        current = selected.get(key)
        # The profile is the authoritative role chosen by the workshop.  A
        # separate financial sub-ledger must never replace it in this list.
        rank = (PEOPLE_SOURCE_PRIORITY.get(row.get("source"), 0), PEOPLE_ROLE_PRIORITY.get(row.get("role"), 0))
        current_rank = (
            PEOPLE_SOURCE_PRIORITY.get(current.get("source"), 0),
            PEOPLE_ROLE_PRIORITY.get(current.get("role"), 0),
        ) if current else (-1, -1)
        if current is None or rank > current_rank:
            if current and current.get("needs_review") and not row.get("needs_review"):
                row["needs_review"] = True
                row["review_source"] = current.get("review_source")
                row["review_object_id"] = current.get("review_object_id")
            selected[key] = row
        elif row.get("needs_review") and not current.get("needs_review"):
            current["needs_review"] = True
            current["review_source"] = row.get("review_source")
            current["review_object_id"] = row.get("review_object_id")
    return list(selected.values())

def people_rows_for_params(params, organization=None, *, include_finance=True):
    q = (params.get("q") or "").strip()
    gender = params.get("gender") or ""
    brand = params.get("brand") or ""
    model = params.get("model") or ""
    role = params.get("role") or ""
    source = params.get("source") or ""
    colleagues_only = params.get("scope") == "colleagues"
    sort_key = (params.get("sort") or "updated").strip()

    all_rows = []
    customer_qs = Customer.objects.order_by("name")
    # The colleagues table does not display device attributes.  Avoid loading
    # every device for thousands of historical customer records on that page.
    if not colleagues_only:
        customer_qs = customer_qs.prefetch_related("device_set")
    if colleagues_only:
        customer_qs = customer_qs.filter(Q(is_colleague=True) | Q(needs_review=True))
    if gender:
        customer_qs = customer_qs.filter(gender=gender)
    if brand:
        customer_qs = customer_qs.filter(device__brand=brand).distinct()
    if model:
        customer_qs = customer_qs.filter(device__model=model).distinct()
    if q:
        customer_qs = customer_qs.filter(
            Q(name__icontains=q) | Q(phone__icontains=q) | Q(shop_name__icontains=q) |
            Q(national_id__icontains=q) | Q(email__icontains=q) | Q(tags__icontains=q) |
            Q(device__imei__icontains=q) | Q(device__serial_number__icontains=q) | Q(device__brand__icontains=q) | Q(device__model__icontains=q)
        ).distinct()

    gender_map = dict(Customer.GENDER_CHOICES)
    for c in customer_qs:
        customer_role = "colleague" if c.is_colleague else "customer"
        if role and role != customer_role:
            continue
        if source and source != "customer":
            continue
        devices = list(c.device_set.all()) if not colleagues_only else []
        brands = sorted({d.brand for d in devices if d.brand})
        models = sorted({d.model for d in devices if d.model})
        all_rows.append({
            "source": "customer",
            "object_id": c.id,
            "source_label": "مشتری",
            "name": c.name,
            "role": customer_role,
            "role_label": "همکار" if c.is_colleague else "مشتری",
            "gender": c.gender,
            "gender_label": gender_map.get(c.gender, "-"),
            "phone": c.phone,
            "second_phone": c.second_phone or "",
            "email": c.email or "",
            "address": c.address or "",
            "national_id": c.national_id or "-",
            "brand": "، ".join(brands) or "-",
            "model": "، ".join(models) or "-",
            "status": _customer_status_label(c),
            "note": c.shop_name or c.tags or c.address or c.note or "-",
            "org": c.shop_name or "ایران فیکسیت",
            "finance": people_financial_payload("customer", c) if include_finance else None,
            "_finance_object": c,
            "needs_review": c.needs_review,
            "review_source": "customer",
            "review_object_id": c.id,
            "_updated": c.updated_at or c.created_at,
        })

    include_non_device_sources = not (gender or brand or model)
    people_qs = PersonProfile.objects.order_by("kind", "name", "family_name")
    if colleagues_only:
        people_qs = people_qs.exclude(kind="customer")
    if role:
        people_qs = people_qs.filter(kind=role)
    if q:
        people_qs = people_qs.filter(Q(name__icontains=q) | Q(family_name__icontains=q) | Q(phone__icontains=q) | Q(national_id__icontains=q) | Q(role_title__icontains=q))
    if include_non_device_sources and (not source or source == "person"):
        for p in people_qs:
            all_rows.append({
                "source": "person",
                "object_id": p.id,
                "source_label": "پرونده فردی",
                "name": p.full_name,
                "role": p.kind,
                "role_label": p.get_kind_display(),
                "gender": "",
                "gender_label": "-",
                "phone": p.phone or "-",
                "second_phone": p.second_phone or "",
                "email": p.email or "",
                "address": p.address or "",
                "national_id": p.national_id or "-",
                "brand": "-",
                "model": "-",
                "status": "فعال" if p.is_active else "غیرفعال",
                "note": p.role_title or p.note or "-",
                "org": "ایران فیکسیت",
                "finance": people_financial_payload("person", p) if include_finance else None,
                "_finance_object": p,
                "needs_review": p.needs_review,
                "review_source": "person",
                "review_object_id": p.id,
                "_updated": p.updated_at or p.created_at,
            })

    tech_qs = active_technicians_for_workshop(organization)
    if q:
        tech_qs = tech_qs.filter(Q(name__icontains=q) | Q(skills__icontains=q) | Q(phone__icontains=q) | Q(national_id__icontains=q) | Q(email__icontains=q))
    if include_non_device_sources and (not role or role == "technician") and (not source or source == "technician"):
        for t in tech_qs:
            all_rows.append({
                "source": "technician",
                "object_id": t.id,
                "source_label": "تعمیرکار",
                "name": t.name,
                "role": "technician",
                "role_label": "تعمیرکار",
                "gender": "",
                "gender_label": "-",
                "phone": t.phone or "-",
                "second_phone": t.second_phone or "",
                "email": t.email or "",
                "address": t.address or "",
                "national_id": t.national_id or "-",
                "brand": "-",
                "model": "-",
                "status": t.get_status_display(),
                "note": t.skills or t.note or "-",
                "org": "ایران فیکسیت",
                "finance": people_financial_payload("technician", t) if include_finance else None,
                "_finance_object": t,
                "_updated": t.updated_at or t.created_at,
            })

    party_qs = AccountParty.objects.order_by("name")
    if colleagues_only:
        party_qs = party_qs.exclude(kind="customer")
    if role:
        party_role_map = {"customer": "customer", "supplier": "supplier", "staff": "staff", "other": "other"}
        party_qs = party_qs.filter(kind=party_role_map.get(role, role))
    if q:
        party_qs = party_qs.filter(Q(name__icontains=q) | Q(phone__icontains=q) | Q(note__icontains=q))
    if include_non_device_sources and (not source or source == "party"):
        for a in party_qs:
            role_label = dict(AccountParty.KIND).get(a.kind, "طرف حساب")
            all_rows.append({
                "source": "party",
                "object_id": a.id,
                "source_label": "طرف حساب مالی",
                "name": a.name,
                "role": a.kind,
                "role_label": role_label,
                "gender": "",
                "gender_label": "-",
                "phone": a.phone or "-",
                "second_phone": "",
                "email": "",
                "address": "",
                "national_id": "-",
                "brand": "-",
                "model": "-",
                "status": "فعال",
                "note": a.note or "-",
                "org": "ایران فیکسیت",
                "finance": people_financial_payload("party", a) if include_finance else None,
                "_finance_object": a,
                "_updated": getattr(a, "updated_at", None) or getattr(a, "created_at", None) or timezone.now(),
            })

    all_rows = _deduplicate_people_rows(all_rows)
    if sort_key == "oldest":
        all_rows.sort(key=lambda row: (row.get("_updated") or timezone.now(), row["name"]))
    elif sort_key == "name":
        all_rows.sort(key=lambda row: (row["name"], row["role_label"]))
    elif sort_key == "role":
        all_rows.sort(key=lambda row: (row["role_label"], row["name"]))
    else:
        all_rows.sort(key=lambda row: (row.get("_updated") or timezone.now(), row["name"]), reverse=True)
    return all_rows

def people_filter_context(params):
    return {
        "q": (params.get("q") or "").strip(),
        "gender": params.get("gender") or "",
        "brand": params.get("brand") or "",
        "model": params.get("model") or "",
        "role": params.get("role") or "",
        "source": params.get("source") or "",
        "scope": params.get("scope") or "",
        "sort": (params.get("sort") or "updated").strip(),
    }

def reconcile_active_workshop_technicians(organization):
    """Ensure every active public technician membership has an active tenant row."""
    if not organization or not getattr(organization, "id", None):
        return {"checked": 0, "restored": 0, "failed": 0}
    invited_rows = accepted_technician_membership_rows(organization.id)
    internal_rows = active_internal_technician_membership_rows(organization.id)
    membership_rows = [(row, True) for row in invited_rows] + [(row, False) for row in internal_rows]
    restored = failed = 0
    for row, requires_accepted_invitation in membership_rows:
        membership_id = row["id"]
        try:
            result = reconcile_technician_membership_record(
                membership_id, force_active=requires_accepted_invitation
            )
            if not result.get("ok"):
                failed += 1
                continue
            # Technician primary keys are schema-local. The dedicated tenant
            # and shared role-domain schema can legitimately assign different
            # IDs to the same invited user, so validate the row for the schema
            # serving this request instead of reusing another schema's PK.
            technician_ids = result.get("technician_ids") or {}
            technician_id = (
                technician_ids.get(getattr(connection, "schema_name", ""))
                or result.get("technician_id")
            )
            exists = Technician.all_objects.filter(
                pk=technician_id, organization_id=organization.id, status="active"
            ).exists()
            if not exists:
                failed += 1
                logger.error(
                    "Technician reconciliation returned without an active tenant row",
                    extra={"membership_id": membership_id, "organization_id": organization.id, "technician_id": technician_id},
                )
            elif result.get("status") in {"created", "relinked"}:
                restored += 1
        except Exception:
            failed += 1
            logger.exception("Active technician membership reconciliation failed", extra={"membership_id": membership_id, "organization_id": organization.id})
    return {"checked": len(membership_rows), "restored": restored, "failed": failed}

def ensure_workshop_owner_technician(organization):
    if not organization or organization.organization_type != Organization.TYPE_WORKSHOP or not organization.owner_id:
        return None
    result = reconcile_workshop_owner_technician(organization.id)
    if not result.get("ok"):
        return None
    return Technician.all_objects.filter(
        organization_id=organization.id,
        user_id=result["user_id"],
        status="active",
        employment_type="owner",
    ).first()

def cleanup_cross_workshop_owner_technicians(organization):
    if not organization or organization.organization_type != Organization.TYPE_WORKSHOP or not organization.owner_id:
        return {"deleted": 0, "normalized": 0}
    with public_schema_context():
        other_owner_ids = set(
            Organization.objects.filter(
                organization_type=Organization.TYPE_WORKSHOP,
                owner_id__isnull=False,
            )
            .exclude(pk=organization.id)
            .values_list("owner_id", flat=True)
        )
        external_user_ids = {
            row["user_id"]
            for row in accepted_technician_membership_rows(organization.id)
        }
        internal_user_ids = {
            row["user_id"]
            for row in active_internal_technician_membership_rows(organization.id)
        }
        protected_user_ids = external_user_ids | internal_user_ids

    stale_qs = Technician.all_objects.filter(
        organization_id=organization.id,
        user_id__in=other_owner_ids,
    ).exclude(user_id__in=protected_user_ids)
    deleted_count, _ = stale_qs.delete()

    normalized = Technician.all_objects.filter(
        organization_id=organization.id,
        user_id__in=external_user_ids,
        employment_type="owner",
    ).exclude(user_id=organization.owner_id).update(employment_type="contractor")
    normalized += Technician.all_objects.filter(
        organization_id=organization.id,
        user_id__in=internal_user_ids,
    ).exclude(user_id=organization.owner_id).exclude(employment_type="inhouse").update(employment_type="inhouse")

    wrong_owner_qs = Technician.all_objects.filter(
        organization_id=organization.id,
        employment_type="owner",
    ).exclude(user_id=organization.owner_id)
    wrong_owner_deleted, _ = wrong_owner_qs.exclude(user_id__in=protected_user_ids).delete()
    normalized += wrong_owner_qs.filter(user_id__in=external_user_ids).update(employment_type="contractor")
    normalized += wrong_owner_qs.filter(user_id__in=internal_user_ids).update(employment_type="inhouse")

    return {"deleted": deleted_count + wrong_owner_deleted, "normalized": normalized}

def people_management(request):
    if request.method == "POST":
        if request.POST.get("action") == "finalize_legacy_person":
            source = request.POST.get("source")
            object_id = only_digits(request.POST.get("object_id"))
            role = request.POST.get("review_role")
            financial_status = request.POST.get("financial_status")
            amount = positive_money(request.POST.get("financial_amount"))
            if source not in {"customer", "person"} or not object_id or role not in {"customer", "colleague", "company"}:
                messages.error(request, "اطلاعات تعیین تکلیف فرد معتبر نیست.")
                return redirect("repairs:people")
            if financial_status not in {"debtor", "creditor", "settled"}:
                messages.error(request, "وضعیت مالی را مشخص کنید.")
                return redirect("repairs:people")
            model = Customer if source == "customer" else PersonProfile
            reviewed = get_object_or_404(model, pk=int(object_id), needs_review=True)
            phone = normalize_phone(getattr(reviewed, "phone", ""))
            display_name = getattr(reviewed, "name", "") if source == "customer" else reviewed.full_name
            signed_amount = amount if financial_status == "debtor" else -amount if financial_status == "creditor" else Decimal("0")
            marker_pattern = re.compile(
                r"\[legacy:[^\]]+\]|(?:\[?\s*)?needs_review\s*:\s*name_conflict(?:\s*\])?|\bneeds_review\b",
                re.IGNORECASE,
            )

            with transaction.atomic():
                customer_matches = Customer.objects.filter(phone=phone) if phone else Customer.objects.none()
                person_matches = PersonProfile.objects.filter(phone=phone) if phone else PersonProfile.objects.none()
                if source == "customer":
                    customer_matches = customer_matches | Customer.objects.filter(pk=reviewed.pk)
                else:
                    person_matches = person_matches | PersonProfile.objects.filter(pk=reviewed.pk)
                for customer in customer_matches.distinct():
                    customer.is_colleague = role == "colleague"
                    customer.gender = "company" if role == "company" else (customer.gender if customer.gender != "company" else "male")
                    customer.source = "colleague" if role == "colleague" else customer.source
                    customer.needs_review = False
                    customer.note = marker_pattern.sub("", customer.note or "").strip(" -؛،\n")
                    customer.save(update_fields=["is_colleague", "gender", "source", "needs_review", "note", "updated_at"])
                person_kind = "colleague" if role == "colleague" else "customer" if role == "customer" else "other"
                for person in person_matches.distinct():
                    person.kind = person_kind
                    person.role_title = "شرکت" if role == "company" else person.role_title
                    person.needs_review = False
                    person.note = marker_pattern.sub("", person.note or "").strip(" -؛،\n")
                    person.save(update_fields=["kind", "role_title", "needs_review", "note", "updated_at"])
                party_key = (phone or f"legacy-review-{source}-{object_id}")[:30]
                # Preserve independent Legacy sub-ledgers. A person may have a
                # customer account and a technician/supplier account with the
                # same phone. Final review must update only the role-compatible
                # ledger and must never convert another role's account.
                party = (
                    account_party_for_phone_role(party_key, role, allow_fallback=False)
                    if phone else None
                )
                if party is None:
                    party = AccountParty.objects.create(
                        phone=party_key,
                        name=display_name or "فرد واردشده",
                        kind={"customer": "customer", "colleague": "colleague", "company": "company"}[role],
                    )
                party.name = display_name or party.name
                party.kind = {"customer": "customer", "colleague": "colleague", "company": "company"}[role]
                party.opening_balance = signed_amount
                party.ledger_only = True
                party.note = marker_pattern.sub("", party.note or "").strip(" -؛،\n")
                party.save()
                AccountParty.all_objects.filter(pk=party.pk).update(
                    current_balance=signed_amount,
                    balance_is_initialized=True,
                    balance_updated_at=timezone.now(),
                )
                mapping_qs = LegacyImportMapping.objects.filter(
                    organization_id=getattr(reviewed, "organization_id", None),
                    target_app=reviewed._meta.app_label,
                    target_model=reviewed._meta.model_name,
                    target_pk=str(reviewed.pk),
                )
                mapping_keys = list(mapping_qs.values_list("source_system", "entity_type", "legacy_key"))
                mapping_qs.update(needs_review=False, review_reason="", updated_at=timezone.now())
                for source_system, entity_type, legacy_key in mapping_keys:
                    LegacyImportReview.objects.filter(
                        organization_id=getattr(reviewed, "organization_id", None),
                        source_system=source_system,
                        entity_type=entity_type,
                        legacy_key=legacy_key,
                        rule_code="name_conflict",
                    ).update(resolved=True, updated_at=timezone.now())
            messages.success(request, "نقش و وضعیت مالی این فرد نهایی شد؛ برای تغییرات بعدی از پرونده کامل او استفاده کنید.")
            return redirect("repairs:people")

        name = request.POST.get("name", "").strip()
        family_name = request.POST.get("family_name", "").strip()
        if name or family_name:
            national_id = optional_national_code(request.POST.get("national_id", ""))
            if not is_valid_optional_national_code(national_id):
                messages.error(request, "کد ملی باید دقیقاً ۱۰ رقم و فقط عدد باشد.")
                return redirect("repairs:people")
            phone = normalize_phone(request.POST.get("phone", ""))
            incoming_role = request.POST.get("kind", "colleague")
            if incoming_role not in dict(COLLEAGUE_ROLE_CHOICES):
                messages.error(request, "نقش انتخاب‌شده معتبر نیست.")
                return redirect("repairs:people")
            incoming_kind = PERSON_KIND_BY_COLLEAGUE_ROLE[incoming_role]
            person = PersonProfile.objects.filter(phone=phone).order_by("id").first() if phone else None
            if person is None:
                person = PersonProfile()
            person.name = name or family_name
            person.family_name = family_name if name else ""
            # The role selected in colleague management is the profile role;
            # a pre-existing financial record must not silently override it.
            person.kind = incoming_kind
            person.role_title = "شرکت" if incoming_role == "company" else request.POST.get("role_title", "").strip()
            person.national_id = national_id
            person.phone = phone
            person.second_phone = normalize_phone(request.POST.get("second_phone", ""))
            person.email = request.POST.get("email", "").strip()
            try:
                person_location = canonical_person_location(
                    province=request.POST.get("province"), city=request.POST.get("city"),
                    address=request.POST.get("address"), latitude=request.POST.get("latitude"),
                    longitude=request.POST.get("longitude"),
                )
            except ValidationError as exc:
                messages.error(request, exc.messages[0])
                return redirect("repairs:people")
            for field, value in person_location.items():
                setattr(person, field, value)
            person.bank_card = request.POST.get("bank_card", "").strip()
            person.access_level = request.POST.get("access_level", "none")
            person.is_active = request.POST.get("is_active", "on") == "on"
            person.note = request.POST.get("note", "").strip()
            person.save()
            sync_person_location(
                person.phone, person_location, organization_id=getattr(person, "organization_id", None)
            )
            if request.POST.get("also_party") == "on":
                party_phone = person.phone or f"person-{person.id}"
                party = AccountParty.objects.filter(
                    phone=party_phone,
                    kind=incoming_role,
                    external_organization_id__isnull=True,
                ).order_by("id").first()
                party_created = party is None
                if party is None:
                    party = AccountParty.objects.create(
                        phone=party_phone,
                        name=person.full_name,
                        kind=incoming_role,
                        opening_balance=signed_opening_balance(request.POST),
                        note=person.note,
                    )
                party.name = person.full_name
                party.kind = incoming_role
                if party_created:
                    party.opening_balance = signed_opening_balance(request.POST)
                party.credit_limit = normalize_money(request.POST.get("credit_limit"))
                party.credit_score = max(1, min(10, int(only_digits(request.POST.get("credit_score")) or 5)))
                party.debt_reminder_enabled = request.POST.get("debt_reminder_enabled", "on") == "on"
                party.debt_reminder_interval_days = max(2, min(90, int(only_digits(request.POST.get("debt_reminder_interval_days")) or 7)))
                party.note = person.note
                party.save()
        return redirect("repairs:people")

    organization = panel_organization_for_feature(request.user, request)
    people_params = request.GET.copy()
    people_params["scope"] = "colleagues"
    all_rows = people_rows_for_params(people_params, organization, include_finance=False)
    people_page = Paginator(all_rows, 50).get_page(request.GET.get("page"))
    people_rows = list(people_page.object_list)
    # Financial aggregation is the expensive part of this screen.  Resolve it
    # only for the current page instead of every historical person.
    for row in people_rows:
        row["finance"] = people_financial_payload(row["source"], row.pop("_finance_object"))
    role_choices = COLLEAGUE_ROLE_CHOICES
    iran_provinces, iran_city_map = province_city_choices()

    context = {
        "people_rows": people_rows,
        "people_page": people_page,
        "filters": people_filter_context(people_params),
        "export_query": people_params.urlencode(),
        "gender_choices": Customer.GENDER_CHOICES,
        "role_choices": role_choices,
        "iran_provinces": iran_provinces,
        "iran_city_map": iran_city_map,
        "source_choices": [("customer", "مشتریان همکار"), ("person", "پرونده افراد"), ("technician", "تعمیرکارها"), ("party", "طرف حساب‌ها")],
        "customers_count": Customer.objects.filter(Q(is_colleague=True) | Q(needs_review=True)).count(),
        "legacy_review_count": sum(1 for row in all_rows if row.get("needs_review")),
        "technicians_count": active_technicians_for_workshop(organization).count() if organization else 0,
        "parties_count": AccountParty.objects.exclude(kind="customer").count(),
        "active_people_count": PersonProfile.objects.filter(is_active=True).count(),
        "total_people_rows": len(all_rows),
    }
    return render(request, "repairs/people.html", context)

def _people_get_object(source, object_id):
    mapping = {
        "customer": Customer,
        "person": PersonProfile,
        "technician": Technician,
        "party": AccountParty,
    }
    model = mapping.get(source)
    if not model:
        raise Http404("نوع فرد معتبر نیست.")
    return get_object_or_404(model, id=object_id)

def people_statement(request, source, object_id):
    """Read-only financial dossier for any person visible in people management."""
    ledger_order = (request.GET.get("ledger_order") or "asc").strip().lower()
    if ledger_order not in {"asc", "desc"}:
        ledger_order = "asc"
    obj = _people_get_object(source, object_id)
    if source == "customer":
        name, phone, customer = obj.name, normalize_phone(obj.phone), obj
    elif source == "person":
        name, phone, customer = obj.full_name, normalize_phone(obj.phone), None
    elif source == "technician":
        name, phone, customer = obj.name, normalize_phone(obj.phone), None
    else:
        name, phone, customer = obj.name, normalize_phone(obj.phone), None

    party = None
    if source == "party":
        party = obj
    elif phone:
        role_hint = "technician" if source == "technician" else ("colleague" if source == "person" and getattr(obj, "kind", "") == "colleague" else "customer")
        party = account_party_for_phone_role(phone, role_hint)
    if customer is None and phone:
        customer = Customer.objects.filter(phone=phone).order_by("id").first()

    from billing.models import Invoice, FinancialTransaction, PersonalPaymentTransaction
    ledger = []
    balance_is_authoritative = bool(
        party
        and getattr(party, "ledger_only", False)
        and getattr(party, "balance_is_initialized", False)
    )
    opening = Decimal(party.opening_balance or 0) if party else Decimal("0")
    if opening and not balance_is_authoritative:
        ledger.append({"at": None, "kind": "مانده اول دوره", "description": "مانده ثبت‌شده برای طرف حساب", "debit": max(opening, Decimal("0")), "credit": abs(min(opening, Decimal("0")))})

    invoices = Invoice.objects.none()
    financial_invoices = Invoice.objects.none()
    if customer:
        invoices = Invoice.objects.select_related("repair", "repair__device").filter(repair__device__customer=customer).order_by("-repair__created_at", "-id")
        # Imported invoices remain in ``invoices`` for the historical file,
        # while every accounting figure below uses live IranFixit invoices.
        financial_invoices = live_financial_invoices(getattr(customer, "organization_id", None)).filter(
            repair__device__customer=customer
        ).select_related("repair", "repair__device").order_by("-repair__created_at", "-id")
        for inv in (financial_invoices if not balance_is_authoritative else []):
            net_total = Decimal(inv.total_cost or 0) - Decimal(inv.discount_amount or 0)
            ledger.append({"at": getattr(inv.repair, "created_at", None), "kind": "فاکتور", "description": f"قبض {inv.repair.code}", "debit": max(net_total, Decimal("0")), "credit": Decimal("0")})

    transactions = FinancialTransaction.objects.none()
    tx_filter = Q()
    if party:
        tx_filter |= Q(party=party)
    if customer:
        tx_filter |= Q(invoice__repair__device__customer=customer)
    if tx_filter:
        transactions = FinancialTransaction.objects.filter(tx_filter).distinct().order_by("transaction_date", "id")
        ledger_transactions = transactions
        if balance_is_authoritative:
            # Reconstruct the visible ledger around the approved snapshot. Old
            # invoice rows remain available as history, but cannot alter the
            # balance selected during the one-time disposition review.
            ledger_transactions = transactions.filter(party=party, invoice__isnull=True)
            manual_delta = Decimal("0")
            for tx in ledger_transactions:
                debit, credit = _party_transaction_debit_credit(tx)
                manual_delta += debit - credit
            opening = Decimal(party.current_balance or 0) - manual_delta
            if opening:
                ledger.append({
                    "at": None,
                    "kind": "مانده قطعی تعیین‌تکلیف",
                    "description": "مانده تأییدشده؛ اسناد مالی قدیمی فقط سابقه هستند",
                    "debit": max(opening, Decimal("0")),
                    "credit": abs(min(opening, Decimal("0"))),
                })
        for tx in ledger_transactions:
            # The invoice row already records the customer's debit.  The
            # delivery-time party_debt transaction is only an audit marker and
            # must not debit the same invoice a second time.
            if tx.kind == "party_debt" and tx.invoice_id:
                continue
            debit, credit = _party_transaction_debit_credit(tx)
            if not debit and not credit:
                continue
            ledger.append({"at": _financial_transaction_event_at(tx), "kind": tx.get_kind_display(), "description": tx.description or tx.get_method_display(), "method_label": tx.get_method_display() if tx.kind in {"receipt", "payment"} else "", "debit": debit, "credit": credit})

    # A receipt allocated to customer invoices updates ``paid_amount`` but old
    # and imported rows do not always carry ``invoice_id`` on the transaction.
    # Consume the complete receipt pool before adding legacy invoice settlement
    # rows so the same payment is never credited twice.
    receipt_pool = sum(
        (safe_money(tx.amount) for tx in transactions if tx.kind == "receipt"),
        Decimal("0"),
    )
    for inv in (financial_invoices if not balance_is_authoritative else []):
        # credit_amount is deferred debt, not a settlement.
        settled = safe_money(inv.deposit_amount) + safe_money(inv.paid_amount)
        represented = min(receipt_pool, settled)
        receipt_pool = max_zero(receipt_pool - represented)
        residual = max_zero(settled - represented)
        if residual:
            ledger.append({"at": inv.paid_at or getattr(inv.repair, "updated_at", None), "kind": "تسویه فاکتور", "description": f"مبالغ منظورشده برای قبض {inv.repair.code}", "debit": Decimal("0"), "credit": residual})

    personal_payments = PersonalPaymentTransaction.objects.none()
    if party:
        personal_payments = PersonalPaymentTransaction.objects.filter(party=party, status="paid").order_by("created_at")

    # A dedicated, read-only chronological report for printing a colleague's
    # operational and cash-flow activity. It intentionally does not mutate
    # balances or reinterpret unallocated receipts.
    if request.GET.get("print") == "performance":
        performance_rows = []
        if customer:
            repair_rows = list(
                Repair.objects.filter(device__customer=customer)
                .select_related("device")
                .prefetch_related("issue_costs")
                .order_by("created_at", "id")
            )
            repair_ids = [row.pk for row in repair_rows]
            invoice_by_repair = {
                row.repair_id: row
                for row in Invoice.objects.filter(repair_id__in=repair_ids).order_by("id")
            }
            for repair in repair_rows:
                device = repair.device
                model_name = " ".join(filter(None, [
                    str(getattr(device, "brand", "") or "").strip(),
                    str(getattr(device, "marketing_name", "") or getattr(device, "model", "") or "").strip(),
                ])) or "دستگاه ثبت‌شده"
                issue_names = [str(getattr(issue, "title", "") or "").strip() for issue in repair.issue_costs.all()]
                issue_names = [title for title in issue_names if title]
                issue_text = "، ".join(issue_names) or (repair.problem or "").strip() or "عیب ثبت نشده"
                invoice = invoice_by_repair.get(repair.pk)
                amount = max(Decimal(invoice.total_cost or 0) - Decimal(invoice.discount_amount or 0), Decimal("0")) if invoice else None
                performance_rows.append({
                    "at": repair.created_at, "kind": "پذیرش", "reference": repair.code or "—",
                    "description": f"{model_name} — {issue_text} — {repair.get_status_display()}",
                    "amount": amount, "has_amount": amount is not None,
                    "amount_label": "مبلغ فاکتور" if amount is not None else "—",
                })

        for tx in transactions:
            if tx.kind not in {"receipt", "payment"}:
                continue
            event_at = _financial_transaction_event_at(tx) or tx.created_at
            reference = getattr(getattr(tx, "invoice", None), "repair", None)
            reference = getattr(reference, "code", None) or tx.document_number or "—"
            performance_rows.append({
                "at": event_at, "kind": "دریافت" if tx.kind == "receipt" else "پرداخت",
                "reference": reference,
                "description": " — ".join(part for part in [tx.description, tx.get_method_display()] if part) or tx.get_method_display(),
                "amount": tx.amount, "has_amount": True,
                "amount_label": "مبلغ دریافت" if tx.kind == "receipt" else "مبلغ پرداخت",
            })
        performance_rows.sort(key=lambda row: (row["at"] is None, row["at"] or timezone.make_aware(datetime.min)))
        return render(request, "repairs/people_performance_print.html", {
            "person_name": name, "person_phone": phone, "performance_rows": performance_rows,
        })

    related_workshop_parties = AccountParty.objects.none()
    related_account_rows = []
    related_outsource_balance = Decimal("0")
    if party and phone and getattr(party, "kind", "") == "colleague" and not getattr(party, "ledger_only", False):
        related_workshop_parties = AccountParty.objects.filter(organization_id=party.organization_id, phone=phone, kind="colleague", ledger_only=True, external_organization_id__isnull=False).order_by("name", "id")
        for related_party in related_workshop_parties:
            related_finance = party_financial_numbers(related_party)
            related_balance = safe_money(related_finance.get("balance"))
            related_outsource_balance += related_balance
            related_account_rows.append({"name": related_party.name, "external_organization_id": related_party.external_organization_id, "balance": related_balance, "amount": abs(related_balance), "label": "بدهکار" if related_balance > 0 else "بستانکار" if related_balance < 0 else "تسویه"})
            ledger.append({"at": timezone.now(), "kind": "مانده زیرحساب واسپاری", "description": f"حساب مستقل بین‌تعمیرگاهی با {related_party.name}؛ این ردیف جمع مانده زیرحساب است و تراکنش‌های دفتر جداگانه‌اند.", "debit": max(related_balance, Decimal("0")), "credit": max(-related_balance, Decimal("0"))})

    ledger.sort(key=lambda row: (row["at"] is not None, row["at"] or timezone.make_aware(datetime.min)))
    balance = Decimal("0")
    for row in ledger:
        row["balance_before"] = balance
        row["balance_before_amount"] = abs(balance)
        row["balance_before_label"] = "بدهکار" if balance > 0 else "بستانکار" if balance < 0 else "تسویه"
        delta = row["debit"] - row["credit"]
        row["change_amount"] = abs(delta)
        row["change_sign"] = "+" if delta > 0 else "−" if delta < 0 else ""
        row["change_effect"] = "increase" if delta > 0 else "decrease" if delta < 0 else "none"
        balance += delta
        if abs(balance) <= Decimal("0.01"):
            balance = Decimal("0")
        row["balance"] = balance
        row["balance_before"] = row["balance_before"] if "balance_before" in row else balance - delta
        if delta > 0:
            row["change_label"] = "کاهش بستانکاری" if row["balance_before"] < 0 and balance <= 0 else "تسویه بستانکاری و ایجاد بدهی" if row["balance_before"] < 0 else "افزایش بدهی"
        elif delta < 0:
            row["change_label"] = "کاهش بدهی" if row["balance_before"] > 0 and balance >= 0 else "تسویه بدهی و ایجاد بستانکاری" if row["balance_before"] > 0 else "افزایش بستانکاری"
        else:
            row["change_label"] = "بدون تغییر"
        row["balance_amount"] = abs(balance)
        row["balance_label"] = "بدهکار" if balance > 0 else "بستانکار" if balance < 0 else "تسویه"

    invoice_total = sum((Decimal(i.total_cost or 0) - Decimal(i.discount_amount or 0) for i in financial_invoices), Decimal("0"))
    invoice_paid = sum((Decimal(i.deposit_amount or 0) + Decimal(i.paid_amount or 0) for i in financial_invoices), Decimal("0"))
    current_debt = (
        max(Decimal(party.current_balance or 0), Decimal("0"))
        if balance_is_authoritative
        else sum((max(Decimal(i.total_cost or 0) - Decimal(i.discount_amount or 0) - Decimal(i.deposit_amount or 0) - Decimal(i.paid_amount or 0), Decimal("0")) for i in financial_invoices), Decimal("0"))
    )
    current_debt += max(related_outsource_balance, Decimal("0"))
    receipt_total = sum((Decimal(t.amount or 0) for t in transactions if t.kind == "receipt"), Decimal("0"))
    payment_total = sum((Decimal(t.amount or 0) for t in transactions if t.kind == "payment"), Decimal("0"))
    credit_limit = safe_money(getattr(customer, "credit_limit", 0)) if customer else Decimal("0")
    credit_remaining = max_zero(credit_limit - max_zero(balance))
    if balance > 0:
        closing_status, closing_status_label = "debtor", "بدهکار"
    elif balance < 0:
        closing_status, closing_status_label = "creditor", "بستانکار"
    else:
        closing_status, closing_status_label = "settled", "تسویه"
    for row in ledger:
        row["financial_status"] = "debtor" if row["balance"] > 0 else "creditor" if row["balance"] < 0 else "settled"
        row["balance_amount"] = abs(row["balance"])
        row["balance_label"] = "بدهکار" if row["balance"] > 0 else "بستانکار" if row["balance"] < 0 else "تسویه"

    last_activity = next((row["at"] for row in reversed(ledger) if row["at"]), None)
    customer_repairs = Repair.objects.filter(device__customer=customer) if customer else Repair.objects.none()
    repair_count = customer_repairs.count()
    open_repair_count = customer_repairs.filter(status__in=["received", "checking", "repairing", "outsourced", "waiting_part", "waiting_coordination", "done"]).count()
    paid_invoice_count = invoices.filter(is_paid=True).count()
    credit_used = max_zero(balance)
    credit_usage_percent = min(100, round((credit_used / credit_limit) * 100)) if credit_limit else 0
    source_labels = {"customer": "مشتری همکار", "person": "همکار عملیاتی", "technician": "تعمیرکار", "party": "طرف حساب مالی"}
    financial_account_label = (
        f"حساب معین {dict(AccountParty.KIND).get(party.kind, 'طرف حساب')}"
        if party else "مانده فاکتورهای پذیرش" if customer else "حساب معین ثبت نشده"
    )

    invoice_rows = invoices.select_related("repair", "repair__device").prefetch_related("repair__issue_costs")
    invoice_page = Paginator(invoice_rows, 105).get_page(request.GET.get("invoice_page") or 1)
    for invoice_row in invoice_page.object_list:
        issue_rows = list(invoice_row.repair.issue_costs.all())
        highest_cost_issue = max(issue_rows, key=lambda row: safe_money(row.repair_cost), default=None)
        issue_title = (highest_cost_issue.title or "").strip() if highest_cost_issue else ""
        if not issue_title:
            for problem_line in (invoice_row.repair.problem or "").splitlines():
                if "عیب اعلام شده:" in problem_line:
                    issue_title = problem_line.split("عیب اعلام شده:", 1)[-1].strip()
                    break
        invoice_row.statement_issue_title = issue_title or "عیب ثبت نشده"

    # Attach only explicitly invoice-linked receipts to each visible invoice.
    # Unallocated customer receipts stay in the full account ledger and are not
    # silently presented as payment for a specific repair.
    visible_invoices = list(invoice_page.object_list)
    visible_invoice_ids = [row.pk for row in visible_invoices]
    deposit_transaction_ids = [row.deposit_transaction_id for row in visible_invoices if row.deposit_transaction_id]
    invoice_payment_rows = defaultdict(list)
    if visible_invoice_ids or deposit_transaction_ids:
        payment_rows = FinancialTransaction.objects.filter(kind="receipt").filter(
            Q(invoice_id__in=visible_invoice_ids) | Q(pk__in=deposit_transaction_ids)
        ).select_related("bank", "card_reader", "cash_box", "petty_cash").order_by("transaction_date", "id")
        deposit_owner_by_transaction = {row.deposit_transaction_id: row.pk for row in visible_invoices if row.deposit_transaction_id}
        for tx in payment_rows:
            invoice_id = tx.invoice_id or deposit_owner_by_transaction.get(tx.pk)
            if not invoice_id:
                continue
            account_label = (
                tx.bank.name if tx.bank_id else
                tx.card_reader.name if tx.card_reader_id else
                tx.cash_box.title if tx.cash_box_id else
                tx.petty_cash.title if tx.petty_cash_id else ""
            )
            invoice_payment_rows[invoice_id].append({
                "method": tx.get_method_display(), "amount": tx.amount,
                "date": tx.created_at, "account": account_label,
                "reference": tx.document_number,
            })
    for invoice_row in visible_invoices:
        invoice_row.statement_payments = invoice_payment_rows.get(invoice_row.pk, [])
        invoice_row.payment_summary = (
            f"{len(invoice_row.statement_payments)} پرداخت ثبت‌شده" if invoice_row.statement_payments
            else "روش پرداخت در سند ثبت نشده" if (invoice_row.deposit_amount or invoice_row.paid_amount)
            else "پرداختی ثبت نشده"
        )

    invoice_pagination_params = request.GET.copy()
    invoice_pagination_params.pop("invoice_page", None)

    ledger_sort_params = request.GET.copy()
    ledger_sort_params.pop("invoice_page", None)
    ledger_sort_params["ledger_order"] = "asc"
    ledger_sort_ascending_query = ledger_sort_params.urlencode()
    ledger_sort_params["ledger_order"] = "desc"
    ledger_sort_descending_query = ledger_sort_params.urlencode()

    return render(request, "repairs/people_statement.html", {
        "source": source, "object": obj, "person_name": name, "person_phone": phone,
        "party": party, "customer": customer, "invoices": invoice_page.object_list,
        "invoice_page": invoice_page,
        "invoice_pagination_query": invoice_pagination_params.urlencode(),
        "transactions": transactions,
        "personal_payments": personal_payments,
        "ledger": ledger if ledger_order == "asc" else list(reversed(ledger)),
        "ledger_order": ledger_order,
        "ledger_sort_ascending_query": ledger_sort_ascending_query,
        "ledger_sort_descending_query": ledger_sort_descending_query,
        "invoice_total": invoice_total,
        "invoice_paid": invoice_paid, "current_debt": current_debt, "receipt_total": receipt_total,
        "payment_total": payment_total, "opening_balance": opening, "closing_balance": balance,
        "credit_limit": credit_limit, "credit_remaining": credit_remaining,
        "closing_status": closing_status, "closing_status_label": closing_status_label,
        "source_label": source_labels.get(source, "همکار"), "last_activity": last_activity,
        "financial_account_label": financial_account_label,
        "repair_count": repair_count, "open_repair_count": open_repair_count,
        "paid_invoice_count": paid_invoice_count, "credit_usage_percent": credit_usage_percent,
        "balance_is_authoritative": balance_is_authoritative,
        "related_account_rows": related_account_rows,
        "related_outsource_balance": related_outsource_balance,
    })

def people_edit(request, source, object_id):
    obj = _people_get_object(source, object_id)
    if request.method == "POST":
        person_location = None
        if source in {"customer", "person", "technician"}:
            try:
                person_location = canonical_person_location(
                    province=request.POST.get("province"), city=request.POST.get("city"),
                    address=request.POST.get("address"), latitude=request.POST.get("latitude"),
                    longitude=request.POST.get("longitude"),
                )
            except ValidationError as exc:
                messages.error(request, exc.messages[0])
                return redirect("repairs:people_edit", source=source, object_id=object_id)
        if source == "customer":
            phone = normalize_phone(request.POST.get("phone", ""))
            if not phone:
                messages.error(request, "شماره موبایل مشتری الزامی است.")
                return redirect("repairs:people_edit", source=source, object_id=object_id)
            duplicate = Customer.objects.filter(phone=phone).exclude(id=obj.id).exists()
            if duplicate:
                messages.error(request, "این شماره موبایل برای مشتری دیگری ثبت شده است.")
                return redirect("repairs:people_edit", source=source, object_id=object_id)
            obj.name = request.POST.get("name", "").strip() or obj.name
            obj.phone = phone
            obj.gender = request.POST.get("gender", obj.gender)
            obj.is_colleague = request.POST.get("is_colleague") == "on"
            obj.shop_name = request.POST.get("shop_name", "").strip()
            obj.landline = normalize_phone(request.POST.get("landline", ""))
            obj.second_phone = normalize_phone(request.POST.get("second_phone", ""))
            obj.postal_code = normalize_digits(request.POST.get("postal_code", "")).strip()
            for field, value in person_location.items():
                setattr(obj, field, value)
            obj.map_address = request.POST.get("map_address", "").strip() or person_location["address"]
            obj.national_id = optional_national_code(request.POST.get("national_id", ""))
            if not is_valid_optional_national_code(obj.national_id):
                messages.error(request, "کد ملی باید دقیقاً ۱۰ رقم و فقط عدد باشد.")
                return redirect("repairs:people_edit", source=source, object_id=object_id)
            obj.email = request.POST.get("email", "").strip()
            obj.birth_date = normalize_digits(request.POST.get("birth_date", "")).strip()
            obj.status = request.POST.get("status", obj.status)
            obj.source = request.POST.get("source", obj.source)
            obj.tags = normalize_digits(request.POST.get("tags", "")).strip()
            obj.credit_limit = normalize_money(request.POST.get("credit_limit"))
            obj.credit_score = max(1, min(10, int(only_digits(request.POST.get("credit_score")) or 5)))
            obj.debt_reminder_enabled = request.POST.get("debt_reminder_enabled") == "on"
            obj.debt_reminder_interval_days = max(2, min(90, int(only_digits(request.POST.get("debt_reminder_interval_days")) or 7)))
            obj.note = request.POST.get("note", "").strip()
            obj.save()
            party_role = "colleague" if obj.is_colleague else "customer"
            party_kind = "colleague" if obj.is_colleague else "customer"
            customer_party = AccountParty.objects.filter(
                phone=phone,
                kind=party_kind,
                external_organization_id__isnull=True,
            ).order_by("id").first()
            if obj.is_colleague or customer_party:
                party_is_new = customer_party is None
                if party_is_new:
                    customer_party = AccountParty(name=obj.name, phone=phone, kind="colleague" if obj.is_colleague else "customer")
                    # Opening balance is an opening document: it is captured once
                    # when the financial party is first created, never rewritten
                    # by ordinary person/customer edits.
                    customer_party.opening_balance = signed_opening_balance(request.POST)
                customer_party.name = obj.name
                customer_party.save()
        elif source == "person":
            national_id = optional_national_code(request.POST.get("national_id", ""))
            if not is_valid_optional_national_code(national_id):
                messages.error(request, "کد ملی باید دقیقاً ۱۰ رقم و فقط عدد باشد.")
                return redirect("repairs:people_edit", source=source, object_id=object_id)
            obj.name = request.POST.get("name", "").strip() or obj.name
            obj.family_name = request.POST.get("family_name", "").strip()
            logical_role = request.POST.get("kind", "colleague")
            if logical_role not in dict(COLLEAGUE_ROLE_CHOICES):
                messages.error(request, "نقش انتخاب‌شده معتبر نیست.")
                return redirect("repairs:people_edit", source=source, object_id=object_id)
            obj.kind = PERSON_KIND_BY_COLLEAGUE_ROLE[logical_role]
            obj.role_title = "شرکت" if logical_role == "company" else request.POST.get("role_title", "").strip()
            obj.national_id = national_id
            obj.phone = normalize_phone(request.POST.get("phone", ""))
            obj.second_phone = normalize_phone(request.POST.get("second_phone", ""))
            obj.email = request.POST.get("email", "").strip()
            for field, value in person_location.items():
                setattr(obj, field, value)
            obj.bank_card = normalize_digits(request.POST.get("bank_card", "")).strip()
            obj.access_level = request.POST.get("access_level", obj.access_level)
            obj.is_active = request.POST.get("is_active") == "on"
            obj.note = request.POST.get("note", "").strip()
            obj.save()
        elif source == "technician":
            saved, error = _save_technician_from_post(request, obj)
            if error:
                messages.error(request, error)
                return redirect("repairs:people_edit", source=source, object_id=object_id)
        elif source == "party":
            obj.name = request.POST.get("name", "").strip() or obj.name
            obj.phone = normalize_phone(request.POST.get("phone", ""))
            requested_kind = request.POST.get("kind", obj.kind)
            # Imported ledger roles are provenance and must not be silently
            # changed from a general profile-edit screen.
            if not obj.ledger_only and requested_kind in dict(AccountParty.KIND):
                obj.kind = requested_kind
            obj.note = request.POST.get("note", "").strip()
            obj.save()
        if source != "customer":
            financial_phone = normalize_phone(getattr(obj, "phone", ""))
            financial_role = (
                "technician" if source == "technician" else
                person_profile_financial_role(obj) if source == "person" else None
            )
            financial_party = obj if source == "party" else (
                account_party_for_phone_role(
                    financial_phone,
                    financial_role,
                    allow_fallback=source == "technician",
                ) if financial_phone and financial_role else None
            )
            if financial_phone and financial_party is None:
                financial_party = AccountParty.objects.create(
                    name=str(obj), phone=financial_phone,
                    kind="colleague" if source == "technician" else financial_role or "company",
                    opening_balance=signed_opening_balance(request.POST),
                )
            if financial_party:
                # Never rewrite an established opening balance from the normal
                # edit screen. Corrections must be posted as an auditable ledger
                # transaction instead of changing history.
                financial_party.credit_limit = normalize_money(request.POST.get("credit_limit"))
                financial_party.credit_score = max(1, min(10, int(only_digits(request.POST.get("credit_score")) or 5)))
                financial_party.debt_reminder_enabled = request.POST.get("debt_reminder_enabled") == "on"
                financial_party.debt_reminder_interval_days = max(2, min(90, int(only_digits(request.POST.get("debt_reminder_interval_days")) or 7)))
                financial_party.save(update_fields=[
                    "credit_limit", "credit_score", "debt_reminder_enabled",
                    "debt_reminder_interval_days", "updated_at",
                ])
        if person_location is not None and source in {"customer", "person", "technician"}:
            sync_person_location(
                normalize_phone(getattr(obj, "phone", "")), person_location,
                organization_id=getattr(obj, "organization_id", None),
            )
        messages.success(request, "اطلاعات فرد ویرایش شد.")
        return redirect("repairs:people")

    role_choices = COLLEAGUE_ROLE_CHOICES
    iran_provinces, iran_city_map = province_city_choices()
    financial_phone = normalize_phone(getattr(obj, "phone", ""))
    credit_profile = (
        customer_account_party(obj) if source == "customer" else
        obj if source == "party" else
        account_party_for_phone_role(
            financial_phone,
            "technician" if source == "technician" else person_profile_financial_role(obj),
            allow_fallback=source == "technician",
        ) if financial_phone else None
    )
    opening_profile = credit_profile
    return render(request, "repairs/person_edit.html", {
        "source": source,
        "object": obj,
        "role_choices": role_choices,
        "iran_provinces": iran_provinces,
        "iran_city_map": iran_city_map,
        "customer_gender_choices": Customer.GENDER_CHOICES,
        "customer_status_choices": Customer.STATUS_CHOICES,
        "customer_source_choices": Customer.SOURCE_CHOICES,
        "technician_status_choices": Technician.STATUS_CHOICES,
        "technician_employment_type_choices": Technician.EMPLOYMENT_TYPE_CHOICES,
        "technician_settlement_method_choices": Technician.SETTLEMENT_METHOD_CHOICES,
        "party_kind_choices": AccountParty.KIND,
        "credit_profile": credit_profile,
        "logical_role": (
            obj.kind if source == "party" else
            "company" if source == "person" and obj.kind == "other" and obj.role_title == "شرکت" else
            "internal_seller" if source == "person" and obj.kind == "supplier" else
            obj.kind if source == "person" and obj.kind in {"customer", "colleague"} else "colleague"
        ),
        "opening_balance_status": (
            "debtor" if opening_profile and opening_profile.opening_balance > 0 else
            "creditor" if opening_profile and opening_profile.opening_balance < 0 else "settled"
        ),
        "opening_balance_amount": abs(opening_profile.opening_balance) if opening_profile else 0,
        "opening_balance_editable": opening_profile is None,
    })

def people_delete(request, source, object_id):
    if request.method != "POST":
        return redirect("repairs:people_edit", source=source, object_id=object_id)
    obj = _people_get_object(source, object_id)
    label = str(obj)
    if source == "customer":
        if Device.objects.filter(customer=obj).exists():
            messages.error(request, "این مشتری دستگاه یا پرونده تعمیر دارد؛ برای جلوگیری از حذف سوابق، حذف انجام نشد.")
            return redirect("repairs:people")
        obj.delete()
    elif source == "person":
        obj.delete()
    elif source == "technician":
        organization = getattr(request, "organization", None)
        if organization and obj.user_id == getattr(organization, "owner_id", None):
            messages.error(request, "مالک تعمیرگاه تعمیرکار پیش‌فرض الزامی است و قابل حذف نیست.")
            return redirect("repairs:people")
        obj.delete()
    elif source == "party":
        from billing.models import FinancialTransaction, Check
        if FinancialTransaction.objects.filter(party=obj).exists() or Check.objects.filter(Q(party=obj) | Q(spent_to=obj)).exists():
            obj.note = ((obj.note or "") + "\nغیرفعال/حذف‌شده توسط مدیریت افراد").strip()
            obj.save(update_fields=["note"])
            messages.warning(request, "این طرف حساب در اسناد مالی استفاده شده؛ حذف فیزیکی نشد و فقط علامت‌گذاری شد.")
            return redirect("repairs:people")
        obj.delete()
    messages.success(request, f"{label} حذف شد.")
    return redirect("repairs:people")

def people_vcf_export(request):
    organization = panel_organization_for_feature(request.user, request)
    rows = people_rows_for_params(request.GET, organization, include_finance=False)
    seen = set()
    cards = []
    for index, row in enumerate(rows, start=1):
        phone = normalize_phone(row.get("phone") if row.get("phone") != "-" else "")
        second_phone = normalize_phone(row.get("second_phone") or "")
        name = (row.get("name") or "").strip()
        if not name:
            continue
        key = (phone or second_phone or name, row.get("source"), row.get("role"))
        if key in seen:
            continue
        seen.add(key)
        parts = name.split()
        family = parts[-1] if len(parts) > 1 else ""
        given = " ".join(parts[:-1]) if family else name
        note_parts = [row.get("source_label"), row.get("role_label"), row.get("brand"), row.get("model"), row.get("note")]
        note = " | ".join(str(p) for p in note_parts if p and p != "-")
        lines = [
            "BEGIN:VCARD",
            "VERSION:3.0",
            f"FN:{vcf_escape(name)}",
            f"N:{vcf_escape(family)};{vcf_escape(given)};;;",
            f"ORG:{vcf_escape(row.get('org') or 'ایران فیکسیت')}",
            f"TITLE:{vcf_escape(row.get('role_label'))}",
        ]
        if phone:
            lines.append(f"TEL;TYPE=CELL:{phone}")
        if second_phone:
            lines.append(f"TEL;TYPE=VOICE:{second_phone}")
        if row.get("email"):
            lines.append(f"EMAIL:{vcf_escape(row.get('email'))}")
        if row.get("address"):
            lines.append(f"ADR;TYPE=WORK:;;{vcf_escape(row.get('address'))};;;;")
        if note:
            lines.append(f"NOTE:{vcf_escape(note)}")
        lines.extend([f"UID:iranfixit-{index}-{vcf_escape(phone or name)}", "END:VCARD"])
        cards.append("\r\n".join(lines))
    content = "\r\n".join(cards) + ("\r\n" if cards else "")
    response = HttpResponse(content, content_type="text/vcard; charset=utf-8")
    export_stamp = timezone.localtime(timezone.now()).strftime("%Y%m%d-%H%M")
    response["Content-Disposition"] = f'attachment; filename="iranfixit-contacts-{export_stamp}.vcf"'
    return response

def _customer_status_label(customer):
    try:
        return customer.get_status_display()
    except Exception:
        return "فعال"

def _customer_source_label(customer):
    try:
        return customer.get_source_display()
    except Exception:
        return "-"

def party_financial_numbers(party):
    """Return debit/credit position for one accounting counterparty.

    Positive balance means the party owes the workshop (debtor). Negative
    balance means the workshop owes the party (creditor). Supplier credit
    purchases are therefore recorded on the credit side and later payments
    reduce that credit.
    """
    customer = None
    phone = normalize_phone(getattr(party, "phone", ""))
    if phone:
        customer = Customer.objects.filter(phone=phone).order_by("id").first()
    # A reviewed legacy sub-ledger is deliberately authoritative.  Ordinary
    # parties, however, may have a snapshot that predates the latest delivery
    # invoice; their live invoice/ledger calculation below must remain the
    # source of truth for reception and finance screens.
    if getattr(party, "ledger_only", False) and getattr(party, "balance_is_initialized", False):
        balance = safe_money(party.current_balance)
        if abs(balance) <= Decimal("0.01"):
            balance = Decimal("0")
        status = "debtor" if balance > 0 else "creditor" if balance < 0 else "settled"
        label = "بدهکار" if balance > 0 else "بستانکار" if balance < 0 else "تسویه"
        return {
            "debt": max_zero(balance),
            "credit": max_zero(-balance),
            "balance": balance,
            "debit_total": max_zero(balance),
            "credit_total": max_zero(-balance),
            "financial_status": status,
            "financial_status_label": label,
            "last_activity": party.balance_updated_at or party.updated_at,
            "customer": customer,
        }

    debit = max(safe_money(getattr(party, "opening_balance", 0)), Decimal("0"))
    credit = abs(min(safe_money(getattr(party, "opening_balance", 0)), Decimal("0")))
    last_activity = getattr(party, "updated_at", None) or getattr(party, "created_at", None)

    invoices = Invoice.objects.none()
    if customer:
        invoices = live_financial_invoices(party.organization_id).select_related("repair").filter(
            repair__device__customer=customer
        )
        for invoice in invoices:
            net_total = max_zero(safe_money(invoice.total_cost) - safe_money(invoice.discount_amount))
            debit += net_total
            last_activity = max(filter(None, [last_activity, getattr(invoice.repair, "updated_at", None), getattr(invoice.repair, "created_at", None)]), default=last_activity)

    transactions = FinancialTransaction.objects.filter(party=party).select_related("invoice")
    receipt_total = Decimal("0")
    for tx in transactions:
        amount = safe_money(tx.amount)
        last_activity = max(filter(None, [last_activity, tx.created_at]), default=last_activity)
        if tx.kind == "party_debt" and tx.invoice_id:
            continue
        if tx.kind in {"sale", "party_debt"}:
            debit += amount
        elif tx.kind in {"receipt", "purchase"}:
            credit += amount
        elif tx.kind in {"payment", "expense", "petty_out"}:
            debit += amount
        if tx.kind == "receipt":
            receipt_total += amount

    settled_total = sum(
        (safe_money(invoice.deposit_amount) + safe_money(invoice.paid_amount) for invoice in invoices),
        Decimal("0"),
    )
    # Invoice paid/deposit columns and receipt transactions often describe the
    # same cash event. Only the settlement not represented by any receipt is a
    # separate historical credit; an overpayment remains a real credit balance.
    credit += max_zero(settled_total - receipt_total)

    balance = debit - credit
    if abs(balance) <= Decimal("0.01"):
        balance = Decimal("0")
    if balance > 0:
        status, label = "debtor", "بدهکار"
    elif balance < 0:
        status, label = "creditor", "بستانکار"
    else:
        status, label = "settled", "تسویه"
    return {
        "debt": max_zero(balance),
        "credit": max_zero(-balance),
        "balance": balance,
        "debit_total": debit,
        "credit_total": credit,
        "financial_status": status,
        "financial_status_label": label,
        "last_activity": last_activity,
        "customer": customer,
    }

def customer_financial_numbers(customer):
    from django.db.models import DecimalField
    from django.db.models.functions import Coalesce

    money = DecimalField(max_digits=20, decimal_places=2)
    zero = Value(Decimal("0"), output_field=money)
    totals = live_financial_invoices(customer.organization_id).filter(
        repair__device__customer=customer
    ).aggregate(
        total=Coalesce(Sum("total_cost"), zero),
        paid=Coalesce(Sum(F("paid_amount") + F("deposit_amount")), zero),
        discount=Coalesce(Sum("discount_amount"), zero),
        invoice_balance=Coalesce(
            Sum(F("total_cost") - F("discount_amount") - F("paid_amount") - F("deposit_amount")),
            zero,
        ),
    )
    total, paid, discount = totals["total"], totals["paid"], totals["discount"]
    # A reviewed ledger-only party is authoritative. Historical invoices are
    # kept for dossier visibility but must not reappear as current debt after
    # a general receipt settles that party.
    authoritative_balance = customer_authoritative_party_balance(customer)
    if authoritative_balance is not None:
        balance = authoritative_balance
    else:
        # Ordinary parties may still have a delivery invoice before the cached
        # party snapshot is refreshed, so retain the live invoice fallback.
        ledger = customer_account_ledger(customer)
        balance = safe_money(totals["invoice_balance"]) + safe_money(ledger["balance"])
    # Accounting status is determined only by the net closing balance. This
    # avoids showing a party as creditor/debtor when opposing entries settle.
    tolerance = Decimal("0.01")
    if abs(balance) <= tolerance:
        balance = Decimal("0")
    debt = max_zero(balance)
    credit = max_zero(-balance)
    if balance > 0:
        financial_status = "debtor"
        financial_status_label = "بدهکار"
    elif balance < 0:
        financial_status = "creditor"
        financial_status_label = "بستانکار"
    else:
        financial_status = "settled"
        financial_status_label = "تسویه"
    return {
        "total": total,
        "paid": paid,
        "discount": discount,
        "debt": debt,
        "credit": credit,
        "balance": balance,
        "financial_status": financial_status,
        "financial_status_label": financial_status_label,
    }


def annotated_customer_financial_numbers(customer):
    """Build the same customer balance from list-level SQL annotations.

    This is used only for customers without an AccountParty row, so their
    standalone ledger is necessarily zero. It keeps the subledger totals exact
    while avoiding two aggregate queries for every customer on the page.
    """
    total = safe_money(getattr(customer, "finance_total", 0))
    paid = safe_money(getattr(customer, "finance_paid", 0))
    discount = safe_money(getattr(customer, "finance_discount", 0))
    balance = safe_money(getattr(customer, "finance_balance", 0))
    if abs(balance) <= Decimal("0.01"):
        balance = Decimal("0")
    debt = max_zero(balance)
    credit = max_zero(-balance)
    if balance > 0:
        status, label = "debtor", "بدهکار"
    elif balance < 0:
        status, label = "creditor", "بستانکار"
    else:
        status, label = "settled", "تسویه"
    return {
        "total": total,
        "paid": paid,
        "discount": discount,
        "debt": debt,
        "credit": credit,
        "balance": balance,
        "financial_status": status,
        "financial_status_label": label,
    }

def customer_financial_status_choices():
    return [("debtor", "بدهکار"), ("creditor", "بستانکار"), ("settled", "تسویه")]

def filter_customer_rows_by_financial_status(rows, financial_status):
    if not financial_status:
        return rows
    return [row for row in rows if row["finance"].get("financial_status") == financial_status]

def _save_customer_from_post(request, customer=None):
    is_new = customer is None
    name = normalize_digits(request.POST.get("name", "")).strip()
    phone = normalize_phone(request.POST.get("phone", ""))
    national_id = optional_national_code(request.POST.get("national_id", ""))
    if not name:
        return None, "نام مشتری الزامی است."
    if not phone:
        return None, "شماره موبایل مشتری الزامی است."
    duplicate_qs = Customer.objects.filter(phone=phone)
    if customer:
        duplicate_qs = duplicate_qs.exclude(id=customer.id)
    if duplicate_qs.exists():
        return None, "این شماره موبایل برای مشتری دیگری ثبت شده است."
    if not is_valid_optional_national_code(national_id):
        return None, "کد ملی باید دقیقاً ۱۰ رقم و فقط عدد باشد."

    try:
        customer_location = canonical_person_location(
            province=request.POST.get("province"),
            city=request.POST.get("city"),
            address=normalize_digits(request.POST.get("address", "")).strip(),
            latitude=request.POST.get("latitude"),
            longitude=request.POST.get("longitude"),
        )
    except ValidationError as exc:
        return None, exc.messages[0]

    if customer is None:
        customer = Customer(name=name, phone=phone)
    customer.name = name
    customer.phone = phone
    customer.gender = request.POST.get("gender") or customer.gender or "male"
    customer.is_colleague = request.POST.get("is_colleague") == "on"
    customer.shop_name = normalize_digits(request.POST.get("shop_name", "")).strip()
    customer.landline = normalize_phone(request.POST.get("landline", ""))
    customer.second_phone = normalize_phone(request.POST.get("second_phone", ""))
    customer.postal_code = normalize_digits(request.POST.get("postal_code", "")).strip()
    for field, value in customer_location.items():
        setattr(customer, field, value)
    # There is one physical address. ``map_address`` remains only as a legacy
    # compatibility field and must never drift from the canonical address.
    customer.map_address = customer_location["address"]
    customer.national_id = national_id
    customer.email = request.POST.get("email", "").strip()
    customer.birth_date = normalize_digits(request.POST.get("birth_date", "")).strip()
    customer.status = request.POST.get("status") or "active"
    customer.source = request.POST.get("source") or "walkin"
    customer.tags = normalize_digits(request.POST.get("tags", "")).strip()
    customer.credit_limit = normalize_money(request.POST.get("credit_limit"))
    customer.note = normalize_digits(request.POST.get("note", "")).strip()
    customer.save()
    sync_person_location(
        customer.phone, customer_location, organization_id=getattr(customer, "organization_id", None)
    )

    if request.POST.get("also_party") == "on":
        role = "colleague" if customer.is_colleague else "customer"
        target_kind = "colleague" if customer.is_colleague else "customer"
        party = AccountParty.objects.filter(
            phone=normalize_phone(customer.phone),
            kind=target_kind,
            external_organization_id__isnull=True,
        ).order_by("id").first()
        if party is None:
            party = AccountParty(phone=customer.phone, kind=target_kind)
            # Opening balance is intentionally zero here unless a dedicated
            # first-registration field is supplied. Empty means settled.
            party.opening_balance = signed_opening_balance(request.POST)
        party.name = customer.name
        if not getattr(party, "ledger_only", False):
            party.kind = target_kind
        party.note = customer.note
        party.save()
    return customer, None

def customers_advanced(request):
    if request.method == "POST":
        customer, error = _save_customer_from_post(request)
        if error:
            messages.error(request, error)
            return redirect("repairs:customers_advanced")
        messages.success(request, "پرونده مشتری ساخته شد.")
        return redirect("repairs:customer_profile", customer_id=customer.id)

    q = normalize_digits(request.GET.get("q", "")).strip()
    crm_status = request.GET.get("crm_status") or request.GET.get("status") or ""
    financial_status = request.GET.get("financial_status") or ""
    source = request.GET.get("source") or ""
    tag = normalize_digits(request.GET.get("tag", "")).strip()
    debt_only = request.GET.get("debt") == "1"
    if debt_only and not financial_status:
        financial_status = "debtor"

    qs = Customer.objects.annotate(
        device_count=Count("device", distinct=True),
        repair_count=Count("device__repair", distinct=True),
        open_repair_count=Count("device__repair", filter=~Q(device__repair__status__in=["delivered", "returned"]), distinct=True),
        last_repair_at=Max("device__repair__created_at"),
    ).order_by("name", "phone")
    if q:
        qs = qs.filter(
            Q(name__icontains=q) | Q(phone__icontains=q) | Q(second_phone__icontains=q) |
            Q(shop_name__icontains=q) | Q(national_id__icontains=q) | Q(email__icontains=q) |
            Q(tags__icontains=q) | Q(device__imei__icontains=q) | Q(device__serial_number__icontains=q) | Q(device__brand__icontains=q) |
            Q(device__model__icontains=q)
        ).distinct()
    if crm_status:
        qs = qs.filter(status=crm_status)
    if source:
        qs = qs.filter(source=source)
    if tag:
        qs = qs.filter(tags__icontains=tag)

    matched_customer_count = qs.count()
    customer_page = Paginator(qs, 20).get_page(request.GET.get("page") or 1)
    page_params = request.GET.copy()
    page_params.pop("page", None)
    rows = []
    total_debt = Decimal("0")
    total_credit = Decimal("0")
    vip_count = 0
    for customer in customer_page.object_list:
        finance = customer_financial_numbers(customer)
        if financial_status and finance["financial_status"] != financial_status:
            continue
        total_debt += finance["debt"]
        total_credit += finance["credit"]
        if customer.status == "vip":
            vip_count += 1
        rows.append({
            "customer": customer,
            "finance": finance,
            "status_label": _customer_status_label(customer),
            "source_label": _customer_source_label(customer),
        })

    iran_provinces, iran_city_map = province_city_choices()
    context = {
        "rows": rows,
        "filters": {"q": q, "crm_status": crm_status, "financial_status": financial_status, "source": source, "tag": tag, "debt": "1" if debt_only else ""},
        "status_choices": Customer.STATUS_CHOICES,
        "financial_status_choices": customer_financial_status_choices(),
        "source_choices": Customer.SOURCE_CHOICES,
        "gender_choices": Customer.GENDER_CHOICES,
        "iran_provinces": iran_provinces,
        "iran_city_map": iran_city_map,
        "customers_count": Customer.objects.count(),
        "advanced_count": matched_customer_count,
        "customer_page": customer_page,
        "page_query": page_params.urlencode(),
        "vip_count": vip_count,
        "total_debt": total_debt,
        "total_credit": total_credit,
        "blocked_count": Customer.objects.filter(status="blocked").count(),
    }
    return render(request, "repairs/customers_advanced.html", context)

def customer_debtors(request):
    """General subledger for every debtor and creditor person.

    The historical URL is kept for backward compatibility, while the screen is
    now the accounting "معین اشخاص" and includes customers, suppliers, staff
    and other counterparties.
    """
    reminder_bank = (
        BankAccount.objects.filter(is_active=True)
        .exclude(card_number="")
        .order_by("-is_sms_default", "id")
        .first()
    )
    if request.method == "POST" and request.POST.get("action") == "send_debt_sms":
        source = request.POST.get("source")
        object_id = request.POST.get("object_id")
        person = None
        finance = None
        if source == "party":
            person = AccountParty.objects.filter(pk=object_id).first()
            finance = party_financial_numbers(person) if person else None
        elif source == "customer":
            person = Customer.objects.filter(pk=object_id).first()
            finance = customer_financial_numbers(person) if person else None
        phone = normalize_phone(getattr(person, "phone", ""))
        if not person or not finance or finance["debt"] <= 0:
            messages.error(request, "این شخص مانده بدهی قابل ارسال ندارد.")
        elif not re.fullmatch(r"09\d{9}", phone or ""):
            messages.error(request, "شماره موبایل معتبر برای این بدهکار ثبت نشده است.")
        elif not reminder_bank:
            messages.error(request, "برای پیام بدهی، حساب فعال دارای کارت ۱۶ رقمی را در بخش حساب‌ها و بانک‌ها به‌عنوان پیش‌فرض انتخاب کنید.")
        else:
            organization = getattr(request, "organization", None)
            if not sms_event_is_enabled_for_recipient(
                organization,
                "card_transfer_account",
                customer=person if source == "customer" else None,
                phone=phone,
            ):
                messages.error(request, "ارسال پیامک اطلاعات پرداخت کارت‌به‌کارت برای این تعمیرگاه یا مشتری غیرفعال است.")
                return redirect(request.get_full_path())
            workshop = WorkshopProfile.current()
            workshop_name = workshop.brand_name or workshop.name or "تعمیرگاه"
            bank_name = reminder_bank.bank_ref.name if reminder_bank.bank_ref_id else reminder_bank.name
            account_holder = reminder_bank.name or workshop_name
            body = (f"{person.name} عزیز؛ مبلغ بدهی شما {int(finance['debt']):,} تومان است. "
                    f"شماره کارت {reminder_bank.card_number} به نام {account_holder} ({bank_name}). {workshop_name}")
            rendered = render_configured_sms(
                "card_transfer_account",
                {
                    "customer_name": person.name,
                    "amount_due": f"{int(finance['debt']):,}",
                    "repair_code": "حساب معین",
                    "bank_name": bank_name,
                    "card_number": reminder_bank.card_number,
                    "account_holder": account_holder,
                    "workshop_name": workshop_name,
                },
                fallback_body=body,
            )
            # Record this manually-triggered debt SMS in the tenant SMS outbox
            # before calling the provider, then persist the actual outcome.
            notification = RepairNotification.objects.create(
                kind="card_transfer_account",
                channel="sms",
                recipient=phone,
                message=rendered.body,
                template_code="card_transfer_account",
                send_mode="pattern" if rendered.pattern_code else "text",
                pattern_code=rendered.pattern_code,
                pattern_params=rendered.pattern_params or {},
                delivery_status="queued",
                is_sent=False,
            )
            try:
                result = send_sms(
                    SmsProviderSetting.current(), phone, rendered.body,
                    refresh_balance=True, organization=organization,
                    pattern_code=rendered.pattern_code,
                    pattern_params=rendered.pattern_params,
                )
            except Exception as exc:
                logger.exception("Debt SMS send failed for notification %s", notification.pk)
                notification.delivery_status = "failed"
                notification.failed_at = timezone.now()
                notification.error_message = str(exc)[:300]
                notification.save(update_fields=["delivery_status", "failed_at", "error_message"])
                messages.error(request, "ارسال پیامک انجام نشد؛ رویداد ناموفق در گزارش پیامک ثبت شد.")
                return redirect(request.get_full_path())

            if result.success:
                notification.delivery_status = "submitted"
                notification.sent_at = timezone.now()
                notification.provider_message_id = (result.message_id or "")[:120]
                notification.provider_cost_toman = result.provider_cost_toman or 0
                notification.wallet_charged_toman = result.charged_amount_toman or 0
                notification.wallet_balance_before_toman = result.wallet_balance_before_toman
                notification.wallet_balance_after_toman = result.wallet_balance_after_toman
                if notification.wallet_charged_toman > 0:
                    notification.wallet_charged_at = timezone.now()
                notification.provider_balance_before = result.balance_before
                notification.provider_balance_after = result.balance
                notification.provider_balance_unit = result.balance_unit or ""
                notification.save(update_fields=[
                    "delivery_status", "sent_at", "provider_message_id", "provider_cost_toman",
                    "wallet_charged_toman", "wallet_charged_at", "provider_balance_before", "provider_balance_after",
                    "provider_balance_unit", "wallet_balance_before_toman", "wallet_balance_after_toman",
                ])
                messages.success(request, "الگوی «ارسال هزینه تعمیر و شماره کارت برای پرداخت کارت‌به‌کارت» همراه مبلغ بدهی ارسال شد.")
            else:
                notification.delivery_status = "failed"
                notification.failed_at = timezone.now()
                notification.error_message = (result.error or "ارسال پیامک ناموفق بود")[:300]
                notification.save(update_fields=["delivery_status", "failed_at", "error_message"])
                messages.error(request, result.error or "ارسال پیامک انجام نشد.")
        return redirect(request.get_full_path())

    q = normalize_digits(request.GET.get("q", "")).strip()
    financial_status = (request.GET.get("financial_status") or "open").strip()
    kind = (request.GET.get("kind") or "").strip()
    sort_key = (request.GET.get("sort") or "updated").strip()

    party_qs = AccountParty.objects.all().order_by("name", "id")
    if q:
        party_qs = party_qs.filter(Q(name__icontains=q) | Q(phone__icontains=q) | Q(note__icontains=q))
    if kind:
        party_qs = party_qs.filter(kind=kind)

    rows = []
    for party in party_qs.iterator(chunk_size=1000):
        finance = party_financial_numbers(party)
        if financial_status == "open" and finance["financial_status"] == "settled":
            continue
        if financial_status in {"debtor", "creditor", "settled"} and finance["financial_status"] != financial_status:
            continue
        rows.append({
            "source": "party",
            "object_id": party.id,
            "name": party.name,
            "phone": party.phone,
            "kind": party.kind,
            "kind_label": party.get_kind_display(),
            "note": party.note,
            "finance": finance,
            "last_activity": finance.get("last_activity"),
        })

    # Customers created before the accounting module may not have an AccountParty
    # row.  Show them without mutating data during a GET request.
    party_phones = AccountParty.objects.exclude(phone="").values("phone")
    money_field = DecimalField(max_digits=20, decimal_places=2)
    money_zero = Value(Decimal("0"), output_field=money_field)
    legacy_invoice_ids = legacy_financial_invoice_ids(getattr(request.organization, "id", None))
    live_invoice_filter = ~Q(device__repair__invoice__id__in=legacy_invoice_ids)
    customer_qs = (
        Customer.objects.exclude(phone__in=party_phones)
        .annotate(
            finance_total=Coalesce(Sum("device__repair__invoice__total_cost", filter=live_invoice_filter), money_zero),
            finance_paid=Coalesce(
                Sum(
                    F("device__repair__invoice__paid_amount") + F("device__repair__invoice__deposit_amount"),
                    filter=live_invoice_filter,
                ),
                money_zero,
            ),
            finance_discount=Coalesce(
                Sum("device__repair__invoice__discount_amount", filter=live_invoice_filter), money_zero
            ),
            finance_balance=Coalesce(
                Sum(
                    F("device__repair__invoice__total_cost")
                    - F("device__repair__invoice__discount_amount")
                    - F("device__repair__invoice__paid_amount")
                    - F("device__repair__invoice__deposit_amount"),
                    filter=live_invoice_filter,
                ),
                money_zero,
            ),
            last_repair_activity=Max("device__repair__updated_at"),
        )
        .order_by("name", "id")
    )
    if q:
        customer_qs = customer_qs.filter(
            Q(name__icontains=q) | Q(phone__icontains=q) | Q(shop_name__icontains=q) |
            Q(national_id__icontains=q)
        )
    if kind and kind != "customer":
        customer_qs = customer_qs.none()
    for customer in customer_qs.iterator(chunk_size=1000):
        finance = annotated_customer_financial_numbers(customer)
        if financial_status == "open" and finance["financial_status"] == "settled":
            continue
        if financial_status in {"debtor", "creditor", "settled"} and finance["financial_status"] != financial_status:
            continue
        last_activity = customer.last_repair_activity or customer.updated_at
        rows.append({
            "source": "customer",
            "object_id": customer.id,
            "name": customer.name,
            "phone": customer.phone,
            "kind": "customer",
            "kind_label": "مشتری",
            "note": customer.shop_name or customer.note,
            "finance": finance,
            "last_activity": last_activity,
        })

    if sort_key == "debt":
        rows.sort(key=lambda row: (row["finance"]["debt"], row["name"]), reverse=True)
    elif sort_key == "credit":
        rows.sort(key=lambda row: (row["finance"]["credit"], row["name"]), reverse=True)
    elif sort_key == "name":
        rows.sort(key=lambda row: (row["name"], row["kind_label"]))
    else:
        rows.sort(key=lambda row: (row.get("last_activity") or timezone.now() - timedelta(days=36500), row["name"]), reverse=True)

    # Filter first and paginate the one final result set.  The former two
    # independent paginators filtered each 30-row slice afterwards, producing
    # empty or tiny pages even when many matching parties existed later.
    debtor_count = sum(1 for row in rows if row["finance"]["financial_status"] == "debtor")
    creditor_count = sum(1 for row in rows if row["finance"]["financial_status"] == "creditor")
    total_debt = sum((row["finance"]["debt"] for row in rows), Decimal("0"))
    total_credit = sum((row["finance"]["credit"] for row in rows), Decimal("0"))
    rows_paginator = Paginator(rows, 20)
    rows_page = rows_paginator.get_page(request.GET.get("page") or 1)

    page_params = request.GET.copy()
    page_params.pop("page", None)
    context = {
        "rows": rows_page.object_list,
        "filters": {"q": q, "financial_status": financial_status, "kind": kind, "sort": sort_key},
        "financial_status_choices": [
            ("open", "بدهکار و بستانکار"),
            ("debtor", "فقط بدهکار"),
            ("creditor", "فقط بستانکار"),
            ("settled", "تسویه‌شده"),
            ("all", "همه اشخاص"),
        ],
        "kind_choices": AccountParty.KIND,
        "total_debt": total_debt,
        "total_credit": total_credit,
        "rows_count": len(rows),
        "debtor_count": debtor_count,
        "creditor_count": creditor_count,
        "reminder_bank": reminder_bank,
        "page_query": page_params.urlencode(),
        "page_number": rows_page.number,
        "page_count": rows_paginator.num_pages,
        "has_previous": rows_page.has_previous(),
        "has_next": rows_page.has_next(),
    }
    return render(request, "repairs/customer_debtors.html", context)

def customer_profile(request, customer_id):
    customer = get_object_or_404(Customer, id=customer_id)
    if request.method == "POST":
        saved, error = _save_customer_from_post(request, customer)
        if error:
            messages.error(request, error)
            return redirect("repairs:customer_profile", customer_id=customer.id)
        messages.success(request, "پرونده مشتری ذخیره شد.")
        return redirect("repairs:customer_profile", customer_id=saved.id)

    devices = Device.objects.filter(customer=customer).order_by("brand", "model")
    repairs = (Repair.objects.filter(device__customer=customer).select_related("device").prefetch_related("issue_costs").order_by("-created_at"))
    invoices = Invoice.objects.filter(repair__device__customer=customer).select_related("repair", "repair__device").order_by("-id")
    party = account_party_for_phone_role(customer.phone, "customer")
    tx_q = Q(invoice__repair__device__customer=customer)
    if party:
        tx_q |= Q(party=party)
    transactions = FinancialTransaction.objects.filter(tx_q).select_related("invoice", "party", "bank").distinct().order_by("-transaction_date", "-id")[:80]
    activity = []
    invoice_map = {inv.repair_id: inv for inv in invoices}
    for repair_item in repairs[:60]:
        inv = invoice_map.get(repair_item.id)
        activity.append({"at": repair_item.created_at, "kind": "repair", "icon": "file-text", "title": f"گزارش پذیرش {repair_item.code}", "subtitle": f"{repair_item.device} · {status_label(repair_item.status)}", "description": repair_item.problem, "amount": safe_money(inv.total_cost) if inv else None, "url": reverse("repairs:case_report", args=[repair_item.id]), "action_label": "مشاهده گزارش", "tone": "brand"})
    grouped_transactions = {}
    for tx in transactions:
        key = str(tx.settlement_group) if tx.settlement_group else f"tx-{tx.pk}"
        tx_at = _financial_transaction_event_at(tx)
        bucket = grouped_transactions.setdefault(key, {"rows": [], "at": tx_at, "amount": Decimal("0"), "invoice": tx.invoice, "is_in": tx.kind in {"receipt", "sale", "petty_in"}})
        bucket["rows"].append(tx)
        bucket["amount"] += safe_money(tx.amount)
        if tx_at and (not bucket["at"] or tx_at > bucket["at"]): bucket["at"] = tx_at
    for key, group in grouped_transactions.items():
        rows = group["rows"]
        methods = "، ".join(f"{row.get_method_display()}: {money_display(row.amount)}" for row in rows)
        title = "تسویه چندروشی" if len(rows) > 1 else rows[0].get_kind_display()
        activity.append({"at": group["at"], "kind": "transaction_group", "icon": "wallet-cards" if len(rows) > 1 else ("arrow-down-circle" if group["is_in"] else "arrow-up-circle"), "title": title, "subtitle": f"{len(rows)} روش پرداخت" if len(rows) > 1 else rows[0].get_method_display(), "description": rows[0].description or "سند مالی", "amount": group["amount"], "url": "", "tone": "success" if group["is_in"] else "danger", "details": [{"method": row.get_method_display(), "amount": safe_money(row.amount), "bank": getattr(row.bank, "name", "") or "", "description": row.description} for row in rows]})
    activity.sort(key=lambda row: row["at"] or timezone.now(), reverse=True)
    finance = customer_financial_numbers(customer)
    iran_provinces, iran_city_map = province_city_choices()
    context = {
        "customer": customer, "devices": devices, "repairs_count": repairs.count(),
        "open_repairs_count": repairs.exclude(status__in=["delivered", "returned"]).count(),
        "finance": finance, "activity": activity[:100],
        "status_choices": Customer.STATUS_CHOICES, "source_choices": Customer.SOURCE_CHOICES, "gender_choices": Customer.GENDER_CHOICES,
        "iran_provinces": iran_provinces, "iran_city_map": iran_city_map,
        "latest_repair": repairs.first(),
    }
    return render(request, "repairs/customer_profile.html", context)

@login_required
def repair_case_report(request, repair_id):
    """Read-only acceptance report for CRM and customer history."""
    repair = get_object_or_404(
        Repair.objects.select_related("device", "device__customer"),
        pk=repair_id,
    )
    invoice = Invoice.objects.filter(repair=repair).first()
    issue_costs = list(
        repair.issue_costs.select_related("technician").order_by("id")
    )
    transactions = []
    if invoice:
        try:
            from billing.models import FinancialTransaction
            transactions = list(
                FinancialTransaction.objects.filter(invoice=invoice)
                .select_related("bank", "party")
                .order_by("created_at")
            )
        except Exception:
            transactions = []
    return render(
        request,
        "repairs/repair_case_report.html",
        {
            "repair": repair,
            "invoice": invoice,
            "issue_costs": issue_costs,
            "transactions": transactions,
            "amounts": invoice_amounts(invoice, repair) if invoice else {},
        },
    )

def technician_item_bucket(item):
    repair = item.repair
    result = getattr(repair, "repair_result", "pending")
    status = getattr(repair, "status", "")
    if status == "returned":
        return "returned"
    if result == "success" or (item.is_done and status in {"done", "delivered"}):
        return "success"
    if result in {"failed", "no_action"}:
        return "failed"
    return "open"

def technician_item_service_base(item):
    # پایه درصدی فقط اجرت خدمات است؛ قطعه و خرید قطعه وارد سهم تعمیرکار نمی‌شود.
    return max_zero(safe_money(item.technician_fee) + safe_money(item.shop_profit))

def technician_item_payable(technician, item):
    bucket = technician_item_bucket(item)
    if bucket != "success":
        return Decimal("0")
    method = getattr(technician, "settlement_method", "per_case") or "per_case"
    manual_fee = safe_money(item.technician_fee)
    default_fee = safe_money(getattr(technician, "default_fee", Decimal("0")))
    percent = safe_money(getattr(technician, "commission_percent", Decimal("0")))
    service_base = technician_item_service_base(item)

    if method == "fixed_salary":
        amount = Decimal("0")
    elif method == "percent":
        amount = service_base * percent / Decimal("100")
    elif method == "mixed":
        per_case_amount = manual_fee if manual_fee > 0 else default_fee
        amount = per_case_amount + (safe_money(item.shop_profit) * percent / Decimal("100"))
    else:
        amount = manual_fee if manual_fee > 0 else default_fee
    return max_zero(amount).quantize(Decimal("1"))

def technician_settlement_rule_text(technician):
    method = getattr(technician, "settlement_method", "per_case")
    percent = safe_money(getattr(technician, "commission_percent", Decimal("0")))
    if method == "percent":
        return f"فقط کارهای موفق تسویه می‌شوند؛ سهم تعمیرکار {money_display(percent)}٪ از اجرت خدمات است و قطعه/خرید قطعه وارد سهم نمی‌شود."
    if method == "fixed_salary":
        return "این تعمیرکار حقوق ثابت دارد؛ کارهای موفق فقط برای عملکرد ثبت می‌شوند و اجرت هر پرونده به بدهی قابل پرداخت اضافه نمی‌شود."
    if method == "mixed":
        return f"حقوق ثابت ماهانه + کارانه: برای هر کار موفق اجرت موردی ثبت‌شده/پیش‌فرض و {money_display(percent)}٪ از سود خدمات لحاظ می‌شود."
    return "فقط کارهای موفق تسویه می‌شوند؛ مبلغ قابل پرداخت از اجرت ثبت‌شده روی هر آیتم یا اجرت پیش‌فرض تعمیرکار محاسبه می‌شود."

def _technician_financial_numbers(technician):
    from django.db.models import Case, DecimalField, ExpressionWrapper, When
    from django.db.models.functions import Coalesce

    qs = RepairIssueCost.objects.filter(technician=technician)
    month_start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    money = DecimalField(max_digits=20, decimal_places=2)
    zero = Value(Decimal("0"), output_field=money)
    success = Q(repair__repair_result="success") | Q(is_done=True, repair__status__in={"done", "delivered"})
    returned = Q(repair__status="returned")
    failed = ~returned & Q(repair__repair_result__in={"failed", "no_action"})
    success = success & ~returned & ~failed
    open_items = ~(returned | failed | success)
    method = getattr(technician, "settlement_method", "per_case") or "per_case"
    default_fee = safe_money(getattr(technician, "default_fee", Decimal("0")))
    percent = safe_money(getattr(technician, "commission_percent", Decimal("0")))
    if method == "fixed_salary":
        payable = zero
    elif method == "percent":
        payable = ExpressionWrapper(
            (F("technician_fee") + F("shop_profit")) * Value(percent) / Value(Decimal("100")),
            output_field=money,
        )
    elif method == "mixed":
        per_case = Case(
            When(technician_fee__gt=0, then=F("technician_fee")),
            default=Value(default_fee),
            output_field=money,
        )
        payable = ExpressionWrapper(
            per_case + F("shop_profit") * Value(percent) / Value(Decimal("100")),
            output_field=money,
        )
    else:
        payable = Case(
            When(technician_fee__gt=0, then=F("technician_fee")),
            default=Value(default_fee),
            output_field=money,
        )
    metrics = qs.aggregate(
        total_manual_fee=Coalesce(Sum("technician_fee"), zero),
        month_manual_fee=Coalesce(Sum("technician_fee", filter=Q(updated_at__gte=month_start)), zero),
        total_payable=Coalesce(Sum(payable, filter=success), zero),
        month_payable=Coalesce(Sum(payable, filter=success & Q(updated_at__gte=month_start)), zero),
        service_base_total=Coalesce(Sum(F("technician_fee") + F("shop_profit"), filter=success), zero),
        items_count=Count("id"),
        success_count=Count("id", filter=success),
        failed_count=Count("id", filter=failed),
        returned_count=Count("id", filter=returned),
        open_count=Count("id", filter=open_items),
    )
    total_manual_fee = metrics["total_manual_fee"]
    month_manual_fee = metrics["month_manual_fee"]
    total_payable = metrics["total_payable"]
    month_payable = metrics["month_payable"]
    service_base_total = metrics["service_base_total"]
    monthly_salary = safe_money(getattr(technician, "monthly_salary", Decimal("0")))
    return {
        "total_fee": total_manual_fee,
        "month_fee": month_manual_fee,
        "total_payable": total_payable,
        "month_payable": month_payable,
        "monthly_salary": monthly_salary,
        "month_settlement_total": month_payable + monthly_salary if getattr(technician, "settlement_method", "") in {"fixed_salary", "mixed"} else month_payable,
        "service_base_total": service_base_total,
        "items_count": metrics["items_count"],
        "done_count": metrics["success_count"],
        "success_count": metrics["success_count"],
        "failed_count": metrics["failed_count"],
        "returned_count": metrics["returned_count"],
        "open_count": metrics["open_count"],
        "rule_text": technician_settlement_rule_text(technician),
    }

def _save_technician_from_post(request, technician=None):
    name = normalize_digits(request.POST.get("name", "")).strip()
    national_id = optional_national_code(request.POST.get("national_id", ""))
    if not name:
        return None, "نام تعمیرکار الزامی است."
    if not is_valid_optional_national_code(national_id):
        return None, "کد ملی باید دقیقاً ۱۰ رقم و فقط عدد باشد."
    profile_image = request.FILES.get("profile_image")
    upload_error = validate_image_upload(profile_image) if profile_image else ""
    if upload_error:
        return None, upload_error
    if technician is None:
        technician = Technician(name=name, organization=getattr(request, "organization", None))
    elif not technician.organization_id:
        technician.organization = getattr(request, "organization", None)
    technician.name = name
    technician.skills = normalize_digits(request.POST.get("skills", "")).strip()
    if profile_image:
        technician.profile_image = profile_image
    elif request.POST.get("remove_profile_image") == "on":
        technician.profile_image = None
    technician.phone = normalize_phone(request.POST.get("phone", ""))
    technician.second_phone = normalize_phone(request.POST.get("second_phone", ""))
    technician.national_id = national_id
    technician.email = request.POST.get("email", "").strip()
    organization = getattr(request, "organization", None)
    is_workshop_owner = bool(
        technician.user_id
        and organization
        and technician.user_id == getattr(organization, "owner_id", None)
    )
    # The workshop owner is the mandatory default technician and therefore
    # cannot be made inactive or converted to another employment type.
    technician.status = "active" if is_workshop_owner else (request.POST.get("status") or "active")
    technician.employment_type = "owner" if is_workshop_owner else (request.POST.get("employment_type") or "inhouse")
    technician.settlement_method = request.POST.get("settlement_method") or "per_case"
    technician.commission_percent = normalize_money(request.POST.get("commission_percent"))
    technician.default_fee = normalize_money(request.POST.get("default_fee"))
    technician.monthly_salary = normalize_money(request.POST.get("monthly_salary"))
    technician.bank_card = normalize_digits(request.POST.get("bank_card", "")).strip()
    try:
        technician_location = canonical_person_location(
            province=request.POST.get("province"), city=request.POST.get("city"),
            address=request.POST.get("address"), latitude=request.POST.get("latitude"),
            longitude=request.POST.get("longitude"),
        )
    except ValidationError as exc:
        return None, exc.messages[0]
    for field, value in technician_location.items():
        setattr(technician, field, value)
    technician.settlement_note = normalize_digits(request.POST.get("settlement_note", "")).strip()
    technician.note = normalize_digits(request.POST.get("note", "")).strip()
    technician.save()
    sync_person_location(
        technician.phone, technician_location, organization_id=getattr(technician, "organization_id", None)
    )

    if request.POST.get("also_party") == "on" and technician.phone:
        party = account_party_for_phone_role(technician.phone, "technician", allow_fallback=False)
        if party is None:
            party = AccountParty(phone=technician.phone, kind="colleague")
            party.opening_balance = signed_opening_balance(request.POST)
        party.name = technician.name
        if not getattr(party, "ledger_only", False):
            party.kind = "colleague"
        party.note = technician.note
        party.save()
    return technician, None

def _technician_management_access(request):
    organization = getattr(request, "organization", None)
    if not organization or organization.organization_type != Organization.TYPE_WORKSHOP:
        messages.error(request, "صفحه تعمیرکاران فقط داخل پنل فعال تعمیرگاه در دسترس است.")
        return None, redirect("repairs:list")
    capabilities = panel_capabilities_for_user(request.user)
    if not capabilities.get("technicians"):
        return None, HttpResponseForbidden("شما اجازه مدیریت تعمیرکاران این تعمیرگاه را ندارید.")
    return organization, None

@login_required
def technicians_management(request):
    organization, access_response = _technician_management_access(request)
    if access_response:
        return access_response
    organization_id = organization.id
    organization_schema = organization.schema_name

    try:
        workshop = WorkshopProfile.current()
        configured_name = (workshop.brand_name or "").strip()
        if not configured_name and (workshop.name or "").strip() not in {"", "ایران فیکسیت"}:
            configured_name = workshop.name.strip()
        updates = {
            "name": configured_name or organization.name,
            "phone": workshop.mobile or workshop.phone or organization.phone,
            "email": workshop.email or organization.email,
            "province": workshop.province or organization.province,
            "city": workshop.city or organization.city,
            "address": workshop.address or organization.address,
        }
        # Organization and membership metadata live in the public schema.  Do
        # not save the request.organization instance from a tenant request;
        # django-tenants correctly rejects that operation.  Update the shared
        # row directly and take a public snapshot for owner reconciliation.
        with public_schema_context():
            public_organization = (
                Organization.objects.select_related("owner", "owner__saas_profile")
                .filter(pk=organization_id)
                .first()
            )
            if public_organization:
                shared_updates = {
                    field: value
                    for field, value in updates.items()
                    if value and getattr(public_organization, field) != value
                }
                if shared_updates:
                    shared_updates["updated_at"] = timezone.now()
                    Organization.objects.filter(pk=organization_id).update(**shared_updates)
        ensure_workshop_owner_technician(organization)

        # Repair active public memberships whose tenant Technician row was
        # deleted or lost during a previous update.  The list page becomes the
        # self-healing point and keeps existing historical work records intact.
        with public_schema_context():
            active_membership_ids = list(
                OrganizationMembership.objects.filter(
                    organization_id=organization_id,
                    role="technician",
                    status="active",
                    created_by_id__isnull=False,
                    is_primary=False,
                ).values_list("id", flat=True)
            )
        reconcile_result = reconcile_active_workshop_technicians(organization)
        cleanup_cross_workshop_owner_technicians(organization)
        restored_count = reconcile_result["restored"]
        if restored_count:
            messages.success(
                request,
                f"پرونده {restored_count} تعمیرکار عضو که در بروزرسانی قبلی از لیست حذف شده بود، بازیابی شد.",
            )
    except Exception:
        # A stale profile row must never make the entire technicians page unavailable.
        messages.warning(request, "اطلاعات مالک نمایش داده می‌شود، اما همگام‌سازی خودکار پروفایل او کامل نشد.")

    if request.method == "POST":
        username = (request.POST.get("technician_username") or "").strip().lower()
        if not username:
            messages.error(request, "برای افزودن تعمیرکار، username ثبت‌شده او را وارد کنید.")
            return redirect("repairs:technicians")
        if request.POST.get("confirm_invite") != "on":
            messages.error(request, "پیش از ارسال دعوت، هشدار استقلال تعمیرکار و امکان قطع همکاری را تأیید کنید.")
            return redirect("repairs:technicians")
        with public_schema_context():
            user = User.objects.filter(username__iexact=username).first()
            profile = (
                AccountProfile.objects.select_related("user").filter(user_id=user.id).first()
                if user
                else None
            )
        if not user or not profile or profile.public_role not in {"technician", "workshop_owner"}:
            messages.error(request, "تعمیرکاری با این username در سامانه پیدا نشد.")
            return redirect("repairs:technicians")
        if profile.status != "active":
            messages.error(request, "حساب این تعمیرکار هنوز توسط سوپرادمین فعال نشده است.")
            return redirect("repairs:technicians")
        if not organization or organization.organization_type != Organization.TYPE_WORKSHOP:
            messages.error(request, "برای افزودن تعمیرکار باید داخل پنل یک تعمیرگاه فعال باشید.")
            return redirect("repairs:technicians")
        if organization.owner_id == user.id:
            messages.error(request, "مالک همین پنل به صورت پیش‌فرض عضو تعمیرگاه است و نیازی به دعوت تعمیرکار ندارد.")
            return redirect("repairs:technicians")
        with public_schema_context(), transaction.atomic():
            membership, created = OrganizationMembership.objects.select_for_update().get_or_create(
                organization_id=organization_id,
                user_id=user.id,
                defaults={
                    "role": "technician",
                    "status": "pending",
                    "is_primary": False,
                    "is_internal_account": False,
                    "created_by_id": request.user.id,
                },
            )
            membership_id = membership.id
            membership_was_accepted = (
                membership.role == "technician"
                and membership.status == "active"
                and membership.created_by_id is not None
                and not membership.is_primary
            )

        if not created:
            if membership_was_accepted:
                result = reconcile_technician_membership_record(membership_id, force_active=True)
                if result.get("status") in {"created", "relinked"}:
                    append_technician_relationship_alert(
                        organization_id,
                        event="technician_record_restored",
                        message=f"پرونده تعمیرکار {profile.full_name} برای عضویت فعال قبلی بازیابی شد.",
                        actor=request.user,
                        technician_user=user,
                    )
                    messages.success(request, "عضویت فعال بود و پرونده حذف‌شده تعمیرکار در این تعمیرگاه بازیابی شد.")
                else:
                    messages.info(request, "این تعمیرکار هم‌اکنون عضو فعال این تعمیرگاه است.")
            else:
                with public_schema_context():
                    OrganizationMembership.objects.filter(pk=membership_id).update(
                        role="technician",
                        status="pending",
                        created_by_id=request.user.id,
                        is_primary=False,
                        is_internal_account=False,
                        updated_at=timezone.now(),
                    )
                append_technician_relationship_alert(
                    organization_id,
                    event="technician_reinvited",
                    message=f"دعوت همکاری دوباره برای {profile.full_name} توسط {request.user.get_full_name() or request.user.username} ارسال شد.",
                    actor=request.user,
                    technician_user=user,
                )
                messages.success(request, "دعوت عضویت دوباره برای تعمیرکار ثبت شد.")
            return redirect("repairs:technicians")
        with public_schema_context(), transaction.atomic():
            locked_profile = AccountProfile.objects.select_for_update().get(pk=profile.pk)
            meta = dict(locked_profile.metadata or {})
            invitations = meta.get("workshop_invitations") if isinstance(meta.get("workshop_invitations"), list) else []
            invitations.append({"organization_id": organization_id, "organization_name": organization.name, "membership_id": membership_id, "status": "pending", "created_at": timezone.now().isoformat()})
            meta["workshop_invitations"] = invitations[-20:]
            AccountProfile.objects.filter(pk=locked_profile.pk).update(
                metadata=meta,
                updated_at=timezone.now(),
            )
        append_technician_relationship_alert(
            organization_id,
            event="technician_invited",
            message=f"دعوت همکاری برای {profile.full_name} توسط {request.user.get_full_name() or request.user.username} ارسال شد. تعمیرکار می‌تواند دعوت را رد کند یا بعداً همکاری را قطع کند؛ سوابق قبلی حذف نخواهد شد.",
            actor=request.user,
            technician_user=user,
        )
        messages.success(request, f"دعوت عضویت برای {profile.full_name} ارسال شد. بعد از تأیید تعمیرکار، او در این تعمیرگاه فعال می‌شود.")
        return redirect("repairs:technicians")

    q = normalize_digits(request.GET.get("q", "")).strip()
    status = request.GET.get("status") or ""
    settlement = request.GET.get("settlement") or ""
    sort_key = (request.GET.get("sort") or "updated").strip()
    rows = []
    total_month_fee = Decimal("0")
    total_open = 0
    active_count = 0
    technicians_count = 0
    relationship_alerts = []
    pending_invitations = []
    page_data_error = ""
    try:
        with public_schema_context():
            pending_invitations = list(
                OrganizationMembership.objects.select_related("user", "user__saas_profile")
                .filter(
                    organization_id=organization_id,
                    role="technician",
                    status="pending",
                    created_by_id__isnull=False,
                    is_primary=False,
                )
                .order_by("-updated_at")
            )
            active_user_ids = list(
                OrganizationMembership.objects.filter(
                    organization_id=organization_id,
                    role="technician",
                    status="active",
                    created_by_id__isnull=False,
                    is_primary=False,
                ).values_list("user_id", flat=True)
            )
            owner_id = Organization.objects.filter(pk=organization_id).values_list(
                "owner_id", flat=True
            ).first()
        eligible_user_ids = set(active_user_ids)
        if owner_id:
            eligible_user_ids.add(owner_id)
        # Only the mandatory owner and technicians with an accepted invitation
        # belong in the operational list. Historical/imported local rows remain
        # in the database for audit history but are not selectable or displayed.
        with public_schema_context():
            membership_state_by_user = dict(
                OrganizationMembership.objects.filter(
                    organization_id=organization_id, role="technician"
                ).values_list("user_id", "status")
            )
            public_image_by_user = {}
            for profile_row in AccountProfile.objects.filter(
                user_id__in=list(membership_state_by_user.keys()),
                public_role="technician",
                profile_image_status="approved",
            ).exclude(profile_image=""):
                try:
                    public_image_by_user[profile_row.user_id] = profile_row.profile_image.url
                except Exception:
                    pass
        technician_order = {
            "updated": ("-updated_at", "-id"),
            "newest": ("-created_at", "-id"),
            "name": ("name", "id"),
            "status": ("status", "name"),
            "settlement": ("settlement_method", "name"),
        }.get(sort_key, ("-updated_at", "-id"))
        qs = Technician.all_objects.filter(
            organization_id=organization.id,
            user_id__in=eligible_user_ids,
        ).order_by(*technician_order)
        eligible_qs = Technician.all_objects.filter(
            organization_id=organization.id,
            user_id__in=eligible_user_ids,
        )
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(username__icontains=q) | Q(phone__icontains=q) | Q(skills__icontains=q) | Q(national_id__icontains=q))
        if status:
            qs = qs.filter(status=status)
        if settlement:
            qs = qs.filter(settlement_method=settlement)
        for technician in qs:
            try:
                finance = _technician_financial_numbers(technician)
            except Exception as exc:
                logger.exception("Could not calculate technician finance", extra={"technician_id": technician.pk, "organization_id": organization.pk})
                finance = {
                    "total_fee": Decimal("0"), "month_fee": Decimal("0"),
                    "total_payable": Decimal("0"), "month_payable": Decimal("0"),
                    "monthly_salary": technician.monthly_salary or Decimal("0"),
                    "month_settlement_total": technician.monthly_salary or Decimal("0"),
                    "service_base_total": Decimal("0"), "items_count": 0,
                    "done_count": 0, "success_count": 0, "failed_count": 0,
                    "returned_count": 0, "open_count": 0,
                    "rule_text": "محاسبه مالی این تعمیرکار نیاز به بررسی دارد.",
                    "error_code": exc.__class__.__name__,
                }
            total_month_fee += finance["month_settlement_total"]
            total_open += finance["open_count"]
            membership_state = (
                "owner"
                if technician.user_id == owner_id
                else membership_state_by_user.get(technician.user_id, "missing")
            )
            rows.append({
                "technician": technician,
                "finance": finance,
                "membership_state": membership_state or "missing",
                "public_profile_image_url": public_image_by_user.get(technician.user_id, ""),
            })
        active_count = eligible_qs.filter(status="active").count()
        technicians_count = eligible_qs.count()
        relationship_alerts = consume_technician_relationship_alerts(organization)
    except Exception as exc:
        logger.exception("Technicians management page could not load", extra={"organization_id": organization.pk, "user_id": request.user.pk})
        page_data_error = (
            "اطلاعات تعمیرکاران این تعمیرگاه از دیتابیس خوانده نشد. صفحه برای جلوگیری از خطای ۵۰۰ باز مانده است؛ "
            f"کد خطا: {exc.__class__.__name__}. وضعیت migrationهای schema این تعمیرگاه را بررسی کنید."
        )
        messages.error(request, page_data_error)

    context = {
        "rows": rows,
        "filters": {"q": q, "status": status, "settlement": settlement, "sort": sort_key},
        "status_choices": Technician.STATUS_CHOICES,
        "employment_type_choices": Technician.EMPLOYMENT_TYPE_CHOICES,
        "settlement_method_choices": Technician.SETTLEMENT_METHOD_CHOICES,
        "active_count": active_count,
        "technicians_count": technicians_count,
        "total_month_fee": total_month_fee,
        "total_open": total_open,
        "relationship_alerts": relationship_alerts,
        "pending_invitations": pending_invitations,
        "page_data_error": page_data_error,
    }
    return render(request, "repairs/technicians.html", context)

@login_required
def technician_profile(request, technician_id):
    organization, access_response = _technician_management_access(request)
    if access_response:
        return access_response
    technician = get_object_or_404(
        Technician.all_objects,
        id=technician_id,
        organization=organization,
        user_id__in=eligible_technician_user_ids_for_workshop(organization),
    )
    if request.method == "POST":
        saved, error = _save_technician_from_post(request, technician)
        if error:
            messages.error(request, error)
            return redirect("repairs:technician_profile", technician_id=technician.id)
        messages.success(request, "پرونده تعمیرکار ذخیره شد.")
        return redirect("repairs:technician_profile", technician_id=saved.id)

    issue_costs_qs = (
        RepairIssueCost.objects.filter(technician=technician)
        .select_related("repair", "repair__device", "repair__device__customer")
        .order_by("-updated_at")
    )
    issue_costs = list(issue_costs_qs[:120])
    buckets = {"open": [], "success": [], "failed": [], "returned": []}
    for item in issue_costs:
        item.technician_bucket = technician_item_bucket(item)
        item.payable_amount = technician_item_payable(technician, item)
        buckets.setdefault(item.technician_bucket, []).append(item)
    finance = _technician_financial_numbers(technician)
    iran_provinces, iran_city_map = province_city_choices()
    context = {
        "technician": technician,
        "issue_costs": issue_costs[:80],
        "open_items": buckets["open"][:30],
        "success_items": buckets["success"][:30],
        "failed_items": buckets["failed"][:30],
        "returned_items": buckets["returned"][:30],
        "finance": finance,
        "status_choices": Technician.STATUS_CHOICES,
        "employment_type_choices": Technician.EMPLOYMENT_TYPE_CHOICES,
        "settlement_method_choices": Technician.SETTLEMENT_METHOD_CHOICES,
        "iran_provinces": iran_provinces,
        "iran_city_map": iran_city_map,
    }
    return render(request, "repairs/technician_profile.html", context)

def _private_customer_organization(request):
    """Return the active organization for private customer APIs.

    PanelSecurityMiddleware already checks the ``api_private`` capability, but
    these views enforce authentication and tenant ownership themselves as a
    defence-in-depth boundary.  Explicit ``all_objects`` queries avoid relying
    on ambient ContextVar state for sensitive customer data.
    """
    organization = getattr(request, "organization", None)
    if organization is None:
        raise Http404("سازمان فعال برای این درخواست پیدا نشد.")
    return organization

@login_required(login_url="/login/")
@require_http_methods(["GET"])
def customer_devices(request, customer_id):
    organization = _private_customer_organization(request)
    customer = get_object_or_404(
        Customer.all_objects,
        pk=customer_id,
        organization_id=organization.pk,
    )
    devices = Device.all_objects.filter(
        customer=customer,
        organization_id=organization.pk,
    ).order_by("brand", "model")
    return JsonResponse(
        [{"id": device.id, "text": str(device)} for device in devices],
        safe=False,
    )

def _phone_direct_variants(value):
    """Database-friendly exact variants without SQL-side normalization.

    The common case stays indexable/simple. Legacy presentation formats that
    contain spaces, Persian digits or punctuation are handled by the Python
    fallback below rather than a backend-specific chain of SQL REPLACE calls.
    """
    canonical = canonical_iran_mobile(value)
    variants = list(iran_mobile_search_variants(value))
    if re.fullmatch(r"09\d{9}", canonical or ""):
        national = canonical[1:]
        variants.append(f"+98{national}")
    # Exact legacy rows may contain Persian/Arabic digits but no separators.
    ascii_to_persian = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
    ascii_to_arabic = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
    for item in tuple(variants):
        variants.extend((item.translate(ascii_to_persian), item.translate(ascii_to_arabic)))
    return tuple(dict.fromkeys(item for item in variants if item))


def _phone_exact_query(value, *field_names):
    variants = _phone_direct_variants(value)
    query = Q()
    for field_name in field_names:
        query |= Q(**{f"{field_name}__in": variants})
    return query


def _phone_search_fragments(value):
    digits = only_digits(value)
    canonical = canonical_iran_mobile(digits)
    candidates = [digits]
    if re.fullmatch(r"09\d{9}", canonical or ""):
        national = canonical[1:]
        candidates.extend([canonical, national, f"98{national}", f"0098{national}"])
    elif digits.startswith("0") and len(digits) > 3:
        candidates.append(digits[1:])
    elif digits.startswith("98") and len(digits) > 4:
        candidates.append(digits[2:])
    return tuple(dict.fromkeys(item for item in candidates if len(item) >= 3))


def _phone_contains_query(value, *field_names):
    """Fast common-case phone search using ordinary field lookups only."""
    fragments = _phone_search_fragments(value)
    query = Q()
    for field_name in field_names:
        for fragment in fragments:
            query |= Q(**{f"{field_name}__icontains": fragment})
    return query


def _phone_value_matches(value, query_value, *, contains=False):
    stored_digits = only_digits(value)
    if not stored_digits:
        return False
    if contains:
        fragments = _phone_search_fragments(query_value)
        canonical = canonical_iran_mobile(stored_digits)
        searchable = [stored_digits]
        if re.fullmatch(r"09\d{9}", canonical or ""):
            national = canonical[1:]
            searchable.extend([canonical, national, f"98{national}", f"0098{national}"])
        return any(fragment in candidate for fragment in fragments for candidate in searchable)
    return canonical_iran_mobile(stored_digits) == canonical_iran_mobile(query_value)


def _first_phone_match(queryset, value, *field_names):
    """Resolve one exact phone robustly across current and legacy formats."""
    direct = queryset.filter(_phone_exact_query(value, *field_names)).order_by("id").first()
    if direct is not None:
        return direct

    # Slow path is only used when a normalized/index-friendly match was absent.
    # It keeps old imported rows such as "+98 913 ..." and Persian-digit phones
    # searchable without relying on database-specific SQL string functions.
    for obj in queryset.only("id", *field_names).order_by("id").iterator(chunk_size=1000):
        if any(_phone_value_matches(getattr(obj, field_name, ""), value) for field_name in field_names):
            return queryset.filter(pk=obj.pk).first()
    return None


def _phone_search_matches(queryset, value, *field_names, limit=20):
    """Return phone matches, falling back to Python normalization when needed."""
    direct_query = _phone_contains_query(value, *field_names)
    direct = list(queryset.filter(direct_query).order_by("id")[:limit]) if direct_query else []
    if direct or len(only_digits(value)) < 7:
        return direct

    matched_ids = []
    for obj in queryset.only("id", *field_names).order_by("id").iterator(chunk_size=1000):
        if any(
            _phone_value_matches(getattr(obj, field_name, ""), value, contains=True)
            for field_name in field_names
        ):
            matched_ids.append(obj.pk)
            if len(matched_ids) >= limit:
                break
    if not matched_ids:
        return []
    objects = {obj.pk: obj for obj in queryset.filter(pk__in=matched_ids)}
    return [objects[pk] for pk in matched_ids if pk in objects]


@login_required(login_url="/login/")
@require_http_methods(["GET"])
def customer_lookup(request):
    organization = _private_customer_organization(request)
    phone = canonical_iran_mobile(request.GET.get("phone"))
    if not re.fullmatch(r"09\d{9}", phone or ""):
        return JsonResponse(
            {"valid": False, "found": False, "message": "شماره موبایل معتبر نیست."},
            status=400,
        )

    customer = _first_phone_match(
        Customer.all_objects.filter(organization_id=organization.pk),
        phone,
        "phone",
        "second_phone",
    )
    if not customer:
        # A colleague may have been created from the unified people/ledger
        # module before their first reception. Reuse that identity instead of
        # presenting them as an unknown customer.
        person = _first_phone_match(
            PersonProfile.all_objects.filter(organization_id=organization.pk, is_active=True),
            phone,
            "phone",
            "second_phone",
        )
        party = _first_phone_match(
            AccountParty.all_objects.filter(organization_id=organization.pk),
            phone,
            "phone",
        )
        if person or party:
            display_name = person.full_name if person else party.name
            is_colleague = bool(
                (person and person.kind in {"colleague", "technician", "supplier"})
                or (party and party.kind in {"colleague", "internal_seller"})
            )
            is_company = bool(party and party.kind == "company")
            family_name = (person.family_name if person else "") or display_name.split()[-1]
            return JsonResponse({
                "valid": True,
                "found": True,
                "identity_source": "person" if person else "party",
                "customer": {
                    "id": None,
                    "name": display_name,
                    "phone": phone,
                    "gender": "company" if is_company else "male",
                    "is_colleague": is_colleague,
                    "shop_name": family_name if is_colleague else "",
                    "landline": "",
                    "second_phone": getattr(person, "second_phone", "") or "",
                    "postal_code": "",
                    "province": getattr(person, "province", "") or "",
                    "city": getattr(person, "city", "") or "",
                    "address": getattr(person, "address", "") or "",
                    "map_address": getattr(person, "address", "") or "",
                    "latitude": getattr(person, "latitude", None),
                    "longitude": getattr(person, "longitude", None),
                },
                "opening_balance_allowed": party is None,
                "summary": {
                    "device_count": 0,
                    "active_repairs": 0,
                    **(party_financial_numbers(party) if party else {
                        "debt": Decimal("0"), "credit": Decimal("0"), "balance": Decimal("0"),
                        "financial_status": "settled", "financial_status_label": "تسویه",
                    }),
                    "last_payment_date": "",
                },
            })
        return JsonResponse(
            {
                "valid": True,
                "found": False,
                "message": "مشتری جدید است. اطلاعات تکمیلی را وارد کنید.",
            }
        )

    summary = customer_summary(customer)
    summary.update(customer_financial_numbers(customer))
    # This reviewed legacy identity has two financial subledgers in this workshop.
    # Reception shows their aggregate, while future transactions resolve to the
    # non-external primary account through account_party_for_phone_role().
    if organization.pk == 680 and phone == "09370083095":
        account_balances = AccountParty.all_objects.filter(
            organization_id=organization.pk,
            phone=phone,
        ).values_list("current_balance", flat=True)
        combined_balance = sum((Decimal(value or 0) for value in account_balances), Decimal("0"))
        if combined_balance > 0:
            status, status_label = "debtor", "بدهکار"
        elif combined_balance < 0:
            status, status_label = "creditor", "بستانکار"
        else:
            status, status_label = "settled", "تسویه"
        summary.update({
            "balance": combined_balance,
            "debt": max_zero(combined_balance),
            "credit": max_zero(-combined_balance),
            "financial_status": status,
            "financial_status_label": status_label,
        })
    financial_party_exists = _first_phone_match(
        AccountParty.all_objects.filter(organization_id=organization.pk),
        phone,
        "phone",
    ) is not None
    return JsonResponse(
        {
            "valid": True,
            "found": True,
            "opening_balance_allowed": not financial_party_exists,
            "customer": {
                "id": customer.id,
                "name": customer.name,
                "phone": customer.phone,
                "gender": customer.gender,
                "is_colleague": customer.is_colleague,
                "shop_name": customer.shop_name,
                "landline": customer.landline,
                "second_phone": customer.second_phone,
                "postal_code": customer.postal_code,
                "province": customer.province,
                "city": customer.city,
                "address": customer.address,
                "map_address": customer.address,
                "latitude": customer.latitude,
                "longitude": customer.longitude,
            },
            "summary": summary,
        }
    )


@login_required(login_url="/login/")
@require_http_methods(["GET"])
def customer_search(request):
    """Tenant-scoped smart lookup for reception.

    A family name is never auto-selected. The endpoint returns several compact
    candidates so the operator can disambiguate people with similar names by
    mobile, role, city and account state. Exact phone selection is then resolved
    through ``customer_lookup`` before the reception form is populated.
    """
    organization = _private_customer_organization(request)
    raw = normalize_digits(request.GET.get("q") or "").strip()
    compact = re.sub(r"\s+", " ", raw)
    digits = only_digits(compact)
    if len(compact) < 3 and len(digits) < 3:
        return JsonResponse({"ok": True, "results": []})

    customer_qs = Customer.all_objects.filter(organization_id=organization.pk)
    person_qs = PersonProfile.all_objects.filter(
        organization_id=organization.pk,
        is_active=True,
        kind__in=["customer", "colleague", "technician", "supplier"],
    )
    party_qs = AccountParty.all_objects.filter(organization_id=organization.pk)

    customers = []
    persons = []
    parties = []

    if len(digits) >= 3:
        customers.extend(_phone_search_matches(customer_qs, digits, "phone", "second_phone", limit=20))
        persons.extend(_phone_search_matches(person_qs, digits, "phone", "second_phone", limit=20))
        parties.extend(_phone_search_matches(party_qs, digits, "phone", limit=20))

    if len(compact) >= 3 and not compact.isdigit():
        customers.extend(customer_qs.filter(Q(name__icontains=compact) | Q(shop_name__icontains=compact)).order_by("name", "id")[:20])
        persons.extend(person_qs.filter(Q(name__icontains=compact) | Q(family_name__icontains=compact)).order_by("family_name", "name", "id")[:20])
        parties.extend(party_qs.filter(name__icontains=compact).order_by("name", "id")[:20])

    def unique_objects(rows):
        selected = {}
        for row in rows:
            selected.setdefault(row.pk, row)
        return list(selected.values())

    customers = unique_objects(customers)
    persons = unique_objects(persons)
    parties = unique_objects(parties)

    candidates = {}

    def put(phone, *, name, role, shop_name="", city="", source_rank=0, party=None, customer=None):
        normalized_phone = canonical_iran_mobile(phone)
        if not re.fullmatch(r"09\d{9}", normalized_phone or ""):
            return
        existing = candidates.get(normalized_phone)
        if existing and existing["_rank"] > source_rank:
            return
        if customer:
            summary = customer_summary(customer)
            summary.update(customer_financial_numbers(customer))
        elif party:
            summary = {
                "active_repairs": 0,
                **party_financial_numbers(party),
            }
        else:
            linked_party = _first_phone_match(
                AccountParty.all_objects.filter(organization_id=organization.pk),
                normalized_phone,
                "phone",
            )
            summary = {
                "active_repairs": 0,
                **(party_financial_numbers(linked_party) if linked_party else {
                    "balance": Decimal("0"), "debt": Decimal("0"), "credit": Decimal("0"),
                    "financial_status_label": "تسویه",
                }),
            }
        balance = safe_money(summary.get("balance"))
        candidates[normalized_phone] = {
            "phone": normalized_phone,
            "name": name or normalized_phone,
            "role": role,
            "role_label": {"colleague": "همکار", "company": "شرکت", "customer": "مشتری"}.get(role, "مشتری"),
            "shop_name": shop_name or "",
            "city": city or "",
            "financial_status_label": summary.get("financial_status_label") or ("بدهکار" if balance > 0 else "بستانکار" if balance < 0 else "تسویه"),
            "balance": int(abs(balance)),
            "active_repairs": int(summary.get("active_repairs") or 0),
            "_rank": source_rank,
        }

    for customer in customers:
        put(
            customer.phone,
            name=customer.name,
            role="colleague" if customer.is_colleague else ("company" if customer.gender == "company" else "customer"),
            shop_name=customer.shop_name,
            city=customer.city,
            source_rank=30,
            customer=customer,
        )
    for person in persons:
        role = "colleague" if person.kind in {"colleague", "technician", "supplier"} else "customer"
        put(
            person.phone or person.second_phone,
            name=person.full_name,
            role=role,
            shop_name="",
            city=person.city,
            source_rank=20,
        )
    for party in parties:
        role = "company" if party.kind == "company" else ("colleague" if party.kind in {"colleague", "internal_seller"} else "customer")
        put(
            party.phone,
            name=party.name,
            role=role,
            city="",
            source_rank=10,
            party=party,
        )

    results = list(candidates.values())
    for row in results:
        row.pop("_rank", None)
    # Exact mobile prefix first, then role-aware names. Never choose one result
    # server-side just because a family name happens to be unique today.
    canonical_query_phone = canonical_iran_mobile(digits) if digits else ""
    role_priority = {"colleague": 0, "company": 1, "customer": 2}
    results.sort(key=lambda row: (
        0 if canonical_query_phone and row["phone"] == canonical_query_phone else 1,
        role_priority.get(row["role"], 9),
        0 if digits and digits in iran_mobile_search_variants(row["phone"]) else 1,
        row["name"],
        row["phone"],
    ))
    return JsonResponse({"ok": True, "results": results[:10]})

__all__ = ['people_financial_payload', 'PEOPLE_ROLE_PRIORITY', 'PEOPLE_SOURCE_PRIORITY', '_people_identity_key', '_deduplicate_people_rows', 'people_rows_for_params', 'people_filter_context', 'reconcile_active_workshop_technicians', 'ensure_workshop_owner_technician', 'cleanup_cross_workshop_owner_technicians', 'people_management', '_people_get_object', 'people_statement', 'people_edit', 'people_delete', 'people_vcf_export', '_customer_status_label', '_customer_source_label', 'party_financial_numbers', 'customer_financial_numbers', 'customer_financial_status_choices', 'filter_customer_rows_by_financial_status', '_save_customer_from_post', 'customers_advanced', 'customer_debtors', 'customer_profile', 'repair_case_report', 'technician_item_bucket', 'technician_item_service_base', 'technician_item_payable', 'technician_settlement_rule_text', '_technician_financial_numbers', '_save_technician_from_post', '_technician_management_access', 'technicians_management', 'technician_profile', '_private_customer_organization', 'customer_devices', 'customer_lookup', 'customer_search']
