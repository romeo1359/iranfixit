"""Public and panel auction workflows.

Generated from the former monolithic ``repairs.views`` module.
"""

from .view_support import *
from saas.services import public_schema_context
from saas.models import AuctionSellerMonthlyQuota
from .imei_views import *
from config.client_ip import client_ip_address

def _parse_auction_datetime(value):
    raw = normalize_digits(value or "").strip()
    if not raw:
        return None
    jalali_match = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})(?:[ T]+(\d{1,2}):(\d{2}))?", raw)
    if jalali_match and int(jalali_match.group(1)) < 1700:
        try:
            gy, gm, gd = jalali_to_gregorian(
                int(jalali_match.group(1)),
                int(jalali_match.group(2)),
                int(jalali_match.group(3)),
            )
            parsed = datetime(gy, gm, gd, int(jalali_match.group(4) or 0), int(jalali_match.group(5) or 0))
            return timezone.make_aware(parsed, timezone.get_current_timezone())
        except (TypeError, ValueError):
            return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed

def _auction_account_profile(user):
    if not getattr(user, "is_authenticated", False):
        return None
    return AccountProfile.objects.filter(user=user, status="active").first()

def _auction_user_is_platform_admin(user):
    """Platform administrators moderate auctions and may never be sellers."""
    if not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False) or getattr(user, "is_staff", False):
        return True
    return AccountProfile.objects.filter(user=user, public_role="platform_admin").exists()

def _auction_identity_hash(national_code):
    normalized = only_digits(national_code)
    if not re.fullmatch(r"\d{10}", normalized or ""):
        return ""
    payload = f"auction-owner:v1:{settings.SECRET_KEY}:{normalized}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()

def _lock_auction_identity(identity_hash):
    if connection.vendor == "postgresql" and identity_hash:
        lock_id = int(identity_hash[:16], 16)
        if lock_id >= 2**63:
            lock_id -= 2**64
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock_id])


def _auction_identity_has_monthly_listing(identity_hash, now=None):
    if not identity_hash:
        return False
    local_now = timezone.localtime(now or timezone.now())
    jalali_year, jalali_month, _day = gregorian_to_jalali(local_now.year, local_now.month, local_now.day)
    with public_schema_context():
        return AuctionSellerMonthlyQuota.objects.filter(
            identity_hash=identity_hash,
            jalali_year=jalali_year,
            jalali_month=jalali_month,
        ).exists()


def _auction_user_is_owner(user, item, profile=None):
    if not getattr(user, "is_authenticated", False):
        return False
    profile = profile or _auction_account_profile(user)
    user_phone = normalize_phone(getattr(profile, "phone", "") or getattr(user, "username", ""))
    seller_phone = normalize_phone(item.seller_phone)
    if item.seller_user_id and item.seller_user_id == user.id:
        return True
    if user_phone and seller_phone and secrets.compare_digest(user_phone, seller_phone):
        return True
    bidder_identity_hash = _auction_identity_hash(getattr(profile, "national_code", ""))
    if bidder_identity_hash and item.seller_identity_hash and secrets.compare_digest(bidder_identity_hash, item.seller_identity_hash):
        return True
    if item.repair_id:
        repair_phone = normalize_phone(getattr(getattr(getattr(item.repair, "device", None), "customer", None), "phone", ""))
        if user_phone and repair_phone and user_phone == repair_phone:
            return True
    if item.organization_id:
        if item.organization.owner_id == user.id:
            return True
        if OrganizationMembership.objects.filter(organization_id=item.organization_id, user_id=user.id, status="active").exists():
            return True
    return False

def _auction_text(post, name, label, *, max_length=4000, required=False, multiline=True, errors=None):
    value, error = validate_plain_text(post.get(name), field_label=label, max_length=max_length, multiline=multiline)
    if errors is not None:
        if error:
            errors[name] = error
        elif required and not value:
            errors[name] = f"{label} الزامی است."
    return value

def _auction_valuation_safe_text(value, *, max_length=2000):
    """Keep technical notes useful while stripping common personal identifiers."""
    value = safe_user_text(value, max_length=max_length, multiline=True)
    if not value:
        return ""
    value = re.sub(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[اطلاعات تماس حذف شد]", value)
    value = re.sub(r"(?<!\d)(?:\+?98|0098|0)?9\d{9}(?!\d)", "[شماره تماس حذف شد]", value)
    value = re.sub(r"(?<!\d)\d{10}(?!\d)", "[شناسه هویتی حذف شد]", value)
    value = re.sub(r"(?<!\d)\d{15}(?!\d)", "[IMEI ماسک شد]", value)
    return value

def _auction_device_snapshot(item):
    images = []
    for image in item.images.all().order_by("sort_order", "id"):
        images.append({
            "type": image.image_type,
            "label": image.get_image_type_display() if image.image_type else "تصویر دستگاه",
            "url": image.image.url if image.image else "",
        })
    imei = only_digits(item.imei)
    masked_imei = f"{imei[:8]}***{imei[-4:]}" if len(imei) == 15 else ""
    return {
        # Deliberately exclude seller name, phone, identity, exact location and
        # user-authored title. Valuers only receive device facts and evidence.
        "brand": item.device_brand,
        "model": item.device_model,
        "imei": masked_imei,
        "device_condition": item.get_device_condition_display(),
        "power_status": item.get_power_status_display(),
        "color": item.color,
        "storage_capacity": item.storage_capacity,
        "ram_capacity": item.ram_capacity,
        "battery_health": item.battery_health,
        "screen_status": item.screen_status,
        "lock_status": item.lock_status,
        "defect_summary": _auction_valuation_safe_text(item.defect_summary),
        "issue_type": _auction_valuation_safe_text(item.issue_type, max_length=120),
        "issue_description": _auction_valuation_safe_text(item.issue_description),
        "unrepaired_defect": _auction_valuation_safe_text(item.unrepaired_defect, max_length=300),
        "bundle_contents": item.bundle_contents or ["گوشی", "نمایشگر (LCD)", "مادربرد", "جعبه گوشی"],
        "images": images,
    }

def _assign_auction_valuation_requests(item):
    """Assign only device data to up to three workshops, prioritising the seller city."""
    snapshot = _auction_device_snapshot(item)
    source_schema = getattr(connection, "schema_name", "public") or "public"
    assigned = []
    with public_schema_context():
        seller_org = business_organization_for_user(item.seller_user) if item.seller_user_id else None
        candidates = Organization.objects.filter(
            organization_type=Organization.TYPE_WORKSHOP,
            status__in=["trial", "active"],
        ).exclude(schema_name="")
        if seller_org:
            candidates = candidates.exclude(pk=seller_org.pk)
        same_city = list(candidates.filter(city__iexact=item.seller_city).order_by("-updated_at", "id")[:3]) if item.seller_city else []
        assigned.extend(same_city)
        if len(assigned) < 3:
            excluded_ids = [row.pk for row in assigned]
            assigned.extend(list(candidates.exclude(pk__in=excluded_ids).order_by("-updated_at", "id")[: 3 - len(assigned)]))
        for organization in assigned:
            AuctionValuationAssignment.objects.get_or_create(
                auction_schema_name=source_schema,
                auction_public_id=item.public_id,
                assigned_organization=organization,
                defaults={
                    "city_match": bool(item.seller_city and organization.city and item.seller_city.strip().casefold() == organization.city.strip().casefold()),
                    "device_snapshot": snapshot,
                    "expires_at": timezone.now() + timedelta(hours=48),
                },
            )
    item.valuation_status = "assigned" if assigned else "unavailable"
    item.save(update_fields=["valuation_status", "updated_at"])
    for organization in assigned:
        publish(
            [organization_group(organization.id)],
            title="درخواست کارشناسی مزایده",
            message=f"برای {item.device_brand} {item.device_model} یک درخواست قیمت‌گذاری جدید ثبت شده است.",
            level="info",
            link="/repairs/auction/valuations/",
            event="auction_valuation_request",
        )
    return len(assigned)

def _refresh_auction_valuation_summary(auction_public_id, auction_schema_name):
    with public_schema_context():
        assignments = list(
            AuctionValuationAssignment.objects.filter(
                auction_schema_name=auction_schema_name,
                auction_public_id=auction_public_id,
            ).values("status", "quoted_price")
        )
    prices = [Decimal(str(row["quoted_price"])) for row in assignments if row["status"] == "responded" and row["quoted_price"] > 0]
    total = len(assignments)
    if not prices:
        return None
    average = sum(prices, Decimal("0")) / Decimal(len(prices))
    with tenant_schema_context(auction_schema_name):
        item = AuctionItem.all_objects.filter(public_id=auction_public_id).first()
        if not item:
            return None
        item.valuation_count = len(prices)
        item.valuation_low = min(prices)
        item.valuation_high = max(prices)
        item.valuation_average = average
        item.workshop_valuation = average
        item.valuation_status = "valued" if len(prices) >= min(3, total) else "assigned"
        # The seller's opening price is independent from expert valuation.
        # Workshop averages fill the expert price only when a superadmin has not
        # explicitly set an official value.
        update_fields = [
            "valuation_count", "valuation_low", "valuation_high", "valuation_average",
            "workshop_valuation", "valuation_status", "updated_at",
        ]
        if item.expert_price_source != "superadmin":
            item.expert_price = average
            item.expert_price_source = "workshop"
            item.expert_price_set_by_label = "میانگین کارشناسی تعمیرگاه‌ها"
            item.expert_price_set_at = timezone.now()
            update_fields.extend([
                "expert_price", "expert_price_source",
                "expert_price_set_by_label", "expert_price_set_at",
            ])
        item.save(update_fields=update_fields)
        return item

def public_auctions(request):
    workshop = WorkshopProfile.current()
    account_profile = _auction_account_profile(request.user)
    seller_repair_code = normalize_digits(request.GET.get("repair_code", "")).strip()
    seller_source_repair = None
    if seller_repair_code and account_profile:
        seller_source_repair = (
            Repair.all_objects.select_related("device", "device__customer")
            .filter(code=seller_repair_code, device__customer__phone=account_profile.phone, repair_result__in=["failed", "no_action"])
            .first()
        )

    if request.method == "POST" and request.POST.get("action") == "seller_submit":
        if not request.user.is_authenticated:
            messages.error(request, "برای ثبت مزایده ابتدا ثبت‌نام و وارد حساب خود شوید.")
            return redirect(f"/login/?next={reverse('public_auctions')}?sell=1")
        if _auction_user_is_platform_admin(request.user):
            messages.error(request, "حساب مدیریتی فقط برای نظارت و تأیید مزایده‌هاست و اجازه ثبت آگهی فروش ندارد.")
            return redirect(reverse("public_auctions"))
        errors = {}
        profile_any = AccountProfile.objects.filter(user=request.user).first()
        imei = only_digits(request.POST.get("imei"))
        detection_payload = load_imei_detection_token(
            request.POST.get("imei_detection_token"), expected_imei=imei
        )
        if len(imei) != 15:
            errors["imei"] = "ثبت IMEI پانزده‌رقمی برای مزایده الزامی است."
        elif imei == "000000000000000":
            errors["imei"] = "IMEI پیش‌فرض یا نامعتبر قابل ثبت در مزایده نیست."
        if not detection_payload:
            errors["imei_detection"] = "برند و مدل باید از API یا مخزن تأییدشده سامانه تشخیص داده شود؛ فروش با مدل نامشخص مجاز نیست."
        brand = (detection_payload or {}).get("brand", "")
        model = (detection_payload or {}).get("marketing_name") or (detection_payload or {}).get("technical_model", "")
        title = _auction_text(request.POST, "title", "عنوان مزایده", max_length=180, multiline=False, errors=errors)
        title = title or (f"{brand} {model}".strip() if brand and model else "")
        if not title:
            errors["title"] = "عنوان مزایده الزامی است."
        description = _auction_text(request.POST, "description", "توضیحات تکمیلی", max_length=3000, errors=errors)
        issue_description = _auction_text(request.POST, "issue_description", "توضیحات مشکل", max_length=3000, errors=errors)
        required_parts = _auction_text(request.POST, "required_parts", "قطعات مورد نیاز", max_length=260, multiline=False, errors=errors)
        unrepaired_defect = _auction_text(request.POST, "unrepaired_defect", "عیب تعمیر نشده", max_length=260, multiline=False, errors=errors)
        device_condition = request.POST.get("device_condition") or "used"
        power_status = request.POST.get("power_status") or "on"
        offline_condition = request.POST.get("offline_condition") or ""
        issue_type = safe_user_text(request.POST.get("issue_type"), max_length=80, multiline=False)
        base_price = normalize_money(request.POST.get("base_price"))
        min_increment = normalize_money(request.POST.get("min_increment")) or max((base_price // Decimal("100")), Decimal("10000"))
        starts_at = _parse_auction_datetime(
            request.POST.get("starts_at") or f"{request.POST.get('starts_at_date', '')} {request.POST.get('starts_at_time', '')}"
        )
        ends_at = _parse_auction_datetime(
            request.POST.get("ends_at") or f"{request.POST.get('ends_at_date', '')} {request.POST.get('ends_at_time', '')}"
        )
        warranty_status = request.POST.get("warranty_status") or "none"
        sim_count = request.POST.get("sim_count") or "dual"
        ownership_confirmed = request.POST.get("ownership_confirmed") == "on"
        sale_purpose = (request.POST.get("sale_purpose") or "").strip()
        hamta_transfer_confirmed = request.POST.get("hamta_transfer_confirmed") == "on"
        terms_accepted = request.POST.get("terms_accepted") == "on"
        box_contents = [safe_user_text(x, max_length=80, multiline=False) for x in request.POST.getlist("box_contents") if safe_user_text(x, max_length=80, multiline=False)]
        healthy_parts = [safe_user_text(x, max_length=80, multiline=False) for x in request.POST.getlist("healthy_parts") if safe_user_text(x, max_length=80, multiline=False)]
        criminal_liability_confirmed = request.POST.get("criminal_liability_confirmed") == "on"
        phone = normalize_phone((getattr(profile_any, "phone", "") or request.POST.get("seller_phone") or request.user.username))
        national_code = only_digits(getattr(profile_any, "national_code", ""))
        seller_province = safe_user_text((getattr(profile_any, "province", "") or request.POST.get("seller_province")), max_length=80, multiline=False)
        seller_city = safe_user_text((getattr(profile_any, "city", "") or request.POST.get("seller_city")), max_length=80, multiline=False)
        if not is_valid_iranian_national_code(national_code):
            errors["national_code"] = "برای ثبت آگهی، کد ملی معتبر باید در پروفایل کاربر ثبت شده باشد."
        if not seller_province:
            errors["seller_province"] = "استان مزایده‌دهنده الزامی است."
        if not seller_city:
            errors["seller_city"] = "شهر مزایده‌دهنده برای ارجاع کارشناسی الزامی است."
        if not re.fullmatch(r"09\d{9}", phone or ""):
            errors["seller_phone"] = "شماره موبایل معتبر برای ساخت پنل کاربری الزامی است."
        otp_token = (request.POST.get("seller_otp_token") or "").strip()
        otp_challenge = verified_challenge(otp_token, phone, "auction_seller") if otp_token else None

        required_images = [
            ("imei_screen", "imei_screen_image", "تصویر صفحه نمایش IMEI پس از شماره‌گیری *#06#"),
            ("phone_with_box", "phone_with_box_image", "تصویر گوشی همراه جعبه"),
            ("box_imei", "box_imei_image", "تصویر برچسب IMEI روی جعبه"),
        ]
        image_payload = []
        for image_type, field_name, label in required_images:
            uploaded = request.FILES.get(field_name)
            if not uploaded:
                errors[field_name] = f"{label} الزامی است."
                continue
            suffix = Path(uploaded.name or "").suffix.lower()
            if suffix not in {".jpg", ".jpeg", ".png"}:
                errors[field_name] = f"{label} باید JPG یا PNG باشد."
                continue
            upload_error = validate_image_upload(uploaded, max_bytes=5 * 1024 * 1024)
            if upload_error:
                errors[field_name] = upload_error
                continue
            image_payload.append((image_type, uploaded, label))

        if not otp_challenge:
            errors["seller_otp"] = "شماره موبایل مزایده‌دهنده باید پس از حل کپچا با کد یکبارمصرف تأیید شود."
        if device_condition not in {"new", "used"}:
            errors["device_condition"] = "وضعیت سلامت دستگاه معتبر نیست."
        if power_status not in {"on", "off"}:
            errors["power_status"] = "وضعیت روشن یا خاموش معتبر نیست."
        if imei and ImeiReport.objects.filter(imei=imei, report_type=ImeiReport.THEFT, is_active=True).filter(Q(valid_until__isnull=True) | Q(valid_until__gt=timezone.now())).exists():
            errors["imei"] = "این IMEI دارای گزارش فعال سرقت است و امکان ورود به مزایده ندارد."
        if base_price <= 0:
            errors["base_price"] = "قیمت پیشنهادی فروشنده باید بزرگ‌تر از صفر باشد."
        if not starts_at:
            errors["starts_at"] = "تاریخ و ساعت شروع معتبر نیست."
        if not ends_at:
            errors["ends_at"] = "تاریخ و ساعت پایان معتبر نیست."
        if starts_at and starts_at < timezone.now() - timedelta(minutes=5):
            errors["starts_at"] = "زمان شروع نمی‌تواند در گذشته باشد."
        if starts_at and ends_at and ends_at <= starts_at:
            errors["ends_at"] = "زمان پایان باید بعد از زمان شروع باشد."
        if ends_at and starts_at and ends_at - starts_at > timedelta(days=30):
            errors["ends_at"] = "حداکثر مدت یک مزایده ۳۰ روز است."
        if warranty_status not in {"has", "none", "expired"}:
            errors["warranty_status"] = "وضعیت گارانتی معتبر نیست."
        if sim_count not in {"single", "dual"}:
            errors["sim_count"] = "تعداد سیم‌کارت معتبر نیست."
        battery_digits = only_digits(request.POST.get("battery_health"))
        if battery_digits and not 0 <= int(battery_digits) <= 100:
            errors["battery_health"] = "سلامت باتری باید عددی بین صفر تا ۱۰۰ باشد."
        if power_status == "off":
            if offline_condition not in {"needs_repair", "not_repairable"}:
                errors["offline_condition"] = "وضعیت دستگاه خاموش را مشخص کنید."
            elif offline_condition == "needs_repair" and (not issue_type or not issue_description):
                errors["issue_description"] = "نوع و توضیحات مشکل برای دستگاه نیازمند تعمیر الزامی است."
            elif offline_condition == "not_repairable":
                if not unrepaired_defect:
                    errors["unrepaired_defect"] = "عیب تعمیر نشده الزامی است."
                if not healthy_parts:
                    errors["healthy_parts"] = "برای دستگاه غیرقابل تعمیر، حداقل یک قطعه سالم را مشخص کنید."
                if any(part in {"مادربرد", "برد", "برد اصلی"} for part in healthy_parts) and "جعبه اصلی" not in box_contents:
                    errors["healthy_parts"] = "مادربرد فقط همراه جعبه اصلی و مدارک مالکیت قابل عرضه است؛ جعبه اصلی را انتخاب کنید."
        if sale_purpose not in {"for_use", "for_parts"}:
            errors["sale_purpose"] = "هدف فروش را مشخص کنید: استفاده یا قطعات."
        if not ownership_confirmed:
            errors["ownership_confirmed"] = "تأیید مالکیت دستگاه الزامی است."
        if "جعبه اصلی" not in box_contents:
            errors["box_contents"] = "طبق ضوابط، جعبه اصلی دستگاه الزامی است."
        if not hamta_transfer_confirmed:
            errors["hamta_transfer_confirmed"] = "تأیید ثبت دستگاه در همتا و تعهد انتقال مالکیت الزامی است."
        if not terms_accepted:
            errors["terms_accepted"] = "پذیرش شرایط مزایده الزامی است."
        if not criminal_liability_confirmed:
            errors["criminal_liability_confirmed"] = "پذیرش مسئولیت قانونی درباره مالکیت و کالای سرقتی الزامی است."

        if errors:
            for error in list(dict.fromkeys(errors.values()))[:8]:
                messages.error(request, error)
            return redirect(f"{reverse('public_auctions')}?sell=1#sell-device")

        if profile_any and profile_any.status == "suspended":
            messages.error(request, "حساب شما تعلیق شده و امکان ثبت مزایده ندارد.")
            return redirect("saas:account_status")
        account_profile, created_profile = AccountProfile.objects.get_or_create(
            user=request.user,
            defaults={
                "phone": phone, "public_role": "individual", "status": "active",
                "province": seller_province, "city": seller_city,
            },
        )
        profile_updates = []
        if account_profile.public_role == "individual" and account_profile.status == "pending":
            account_profile.status = "active"
            profile_updates.append("status")
        for field_name, field_value in (("phone", phone), ("province", seller_province), ("city", seller_city)):
            if field_value and getattr(account_profile, field_name) != field_value:
                setattr(account_profile, field_name, field_value)
                profile_updates.append(field_name)
        if profile_updates:
            account_profile.save(update_fields=list(dict.fromkeys(profile_updates + ["updated_at"])))

        repair_code = normalize_digits(request.POST.get("repair_code", "")).strip()
        source_repair = (
            Repair.all_objects.select_related("device", "device__customer")
            .filter(code=repair_code, device__customer__phone=phone, repair_result__in=["failed", "no_action"])
            .first()
            if repair_code else None
        )
        with transaction.atomic():
            seller_identity_hash = _auction_identity_hash(national_code)
            _lock_auction_identity(seller_identity_hash)
            if _auction_identity_has_monthly_listing(seller_identity_hash):
                messages.error(request, "برای هر کد ملی در هر ماه شمسی فقط یک آگهی قابل ثبت است.")
                return redirect(f"{reverse('public_auctions')}?sell=1#sell-device")
            auction_schema_name = getattr(connection, "schema_name", "")
            item = AuctionItem.objects.create(
                repair=source_repair,
                seller_user=request.user,
                seller_phone=phone,
                seller_identity_hash=seller_identity_hash,
                sale_purpose=sale_purpose,
                hamta_transfer_confirmed=True,
                seller_province=seller_province,
                seller_city=seller_city,
                imei=imei,
                imei_verified=True,
                imei_source=detection_payload["source"],
                seller_otp_verified_at=timezone.now(),
                sale_bundle=False,
                bundle_contents=box_contents,
                device_brand=brand,
                device_model=model,
                title=title,
                description=description,
                defect_summary=issue_description or unrepaired_defect or description,
                healthy_parts=healthy_parts if power_status == "off" and offline_condition == "not_repairable" else [],
                seller_expected_price=base_price,
                base_price=base_price,
                min_increment=min_increment,
                source_type="device",
                source_flow=("workshop_failed_repair" if source_repair else "public_seller"),
                ownership_confirmed=True,
                theft_checked_at=timezone.now(),
                theft_check_clear=True,
                terms_accepted_at=timezone.now(),
                submitted_for_review_at=timezone.now(),
                status="draft",
                device_condition=device_condition,
                power_status=power_status,
                color=safe_user_text(request.POST.get("color"), max_length=40, multiline=False),
                storage_capacity=safe_user_text(request.POST.get("storage_capacity"), max_length=30, multiline=False),
                ram_capacity=safe_user_text(request.POST.get("ram_capacity"), max_length=30, multiline=False),
                battery_health=(int(battery_digits) if battery_digits else None),
                screen_status=safe_user_text(request.POST.get("screen_status"), max_length=40, multiline=False),
                lock_status=safe_user_text(request.POST.get("lock_status"), max_length=30, multiline=False),
                offline_condition=offline_condition if power_status == "off" else "",
                issue_type=issue_type if power_status == "off" else "",
                required_parts=required_parts if power_status == "off" else "",
                issue_description=issue_description if power_status == "off" else "",
                unrepaired_defect=unrepaired_defect if offline_condition == "not_repairable" else "",
                warranty_status=warranty_status,
                sim_count=sim_count,
                box_contents=box_contents,
                starts_at=starts_at,
                ends_at=ends_at,
            )
            local_now = timezone.localtime(timezone.now())
            jalali_year, jalali_month, _day = gregorian_to_jalali(
                local_now.year, local_now.month, local_now.day
            )
            with public_schema_context():
                AuctionSellerMonthlyQuota.objects.create(
                    identity_hash=seller_identity_hash,
                    jalali_year=jalali_year,
                    jalali_month=jalali_month,
                    auction_schema_name=auction_schema_name,
                    auction_public_id=item.public_id,
                )
            for index, (image_type, uploaded, label) in enumerate(image_payload):
                AuctionImage.objects.create(
                    auction=item, image=uploaded, image_type=image_type, caption=label, sort_order=index
                )
            consume_challenge(otp_challenge)
        assigned_count = _assign_auction_valuation_requests(item)
        if assigned_count:
            messages.success(request, f"درخواست مزایده ثبت شد، پنل کاربر عادی فعال است و برای کارشناسی به {assigned_count} تعمیرگاه ارسال شد.")
        else:
            messages.warning(request, "درخواست ثبت شد؛ تعمیرگاه فعالی برای کارشناسی خودکار پیدا نشد و سوپرادمین آن را پیگیری می‌کند.")
        return redirect(f"{reverse('public_auctions')}?mine=1#my-auctions")

    if request.method == "POST" and request.POST.get("action") == "public_bid":
        if not request.user.is_authenticated:
            messages.error(request, "برای شرکت در مزایده ابتدا ثبت‌نام و وارد حساب خود شوید.")
            return redirect(f"/login/?next={reverse('public_auctions')}?status=open")
        if not account_profile:
            messages.error(request, "حساب شما برای شرکت در مزایده فعال نیست.")
            return redirect("saas:account_status")
        if not is_valid_iranian_national_code(account_profile.national_code):
            messages.error(request, "برای ثبت پیشنهاد، کد ملی معتبر باید در پروفایل ثبت شده باشد.")
            return redirect("saas:account_status")
        bidder_name = account_profile.full_name
        bidder_phone = normalize_phone(account_profile.phone or request.user.username)
        bid_amount = normalize_money(request.POST.get("amount"))
        note, note_error = validate_plain_text(request.POST.get("note"), field_label="توضیح پیشنهاد", max_length=260)
        item_id = request.POST.get("item_id")
        with transaction.atomic():
            item = get_object_or_404(
                AuctionItem.objects.select_for_update().select_related(
                    "seller_user", "organization", "organization__owner", "repair", "repair__device", "repair__device__customer"
                ),
                id=item_id,
                status="open",
            )
            now = timezone.now()
            if note_error:
                messages.error(request, note_error)
            elif _auction_user_is_owner(request.user, item, account_profile):
                messages.error(request, "مالک، فروشنده یا برگزارکننده مزایده نمی‌تواند در مزایده خودش پیشنهاد ثبت کند.")
            elif item.starts_at and item.starts_at > now:
                messages.error(request, "زمان شروع این مزایده هنوز نرسیده است.")
            elif item.ends_at and item.ends_at <= now:
                item.status = "closed"
                item.save(update_fields=["status", "updated_at"])
                messages.error(request, "مهلت این مزایده پایان یافته است.")
            elif not re.fullmatch(r"09\d{9}", bidder_phone or ""):
                messages.error(request, "شماره موبایل حساب کاربری معتبر نیست؛ ابتدا اطلاعات حساب را اصلاح کنید.")
            elif bid_amount < item.minimum_public_bid:
                messages.error(request, f"مبلغ پیشنهادی باید حداقل {money_display(item.minimum_public_bid)} تومان باشد.")
            else:
                AuctionBid.objects.create(
                    auction=item,
                    bidder_user=request.user,
                    bidder_name=bidder_name,
                    bidder_phone=bidder_phone,
                    amount=bid_amount,
                    note=note,
                    ip_address=client_ip_address(request),
                    user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:260],
                )
                item.current_bid = bid_amount
                item.bidder_name = bidder_name
                item.bidder_phone = bidder_phone
                item.save(update_fields=["current_bid", "bidder_name", "bidder_phone", "updated_at"])
                messages.success(request, "پیشنهاد شما با موفقیت ثبت شد.")
        return redirect(f"{reverse('public_auctions')}?status=open#auction-{item.id}")

    status = (request.GET.get("status") or "").strip()
    sort = (request.GET.get("sort") or "updated").strip()
    query = normalize_digits(request.GET.get("q", "")).strip()
    province_filter = safe_user_text(request.GET.get("province"), max_length=80, multiline=False)
    city_filter = safe_user_text(request.GET.get("city"), max_length=80, multiline=False)
    brand_filter = safe_user_text(request.GET.get("brand"), max_length=100, multiline=False)
    price_min = normalize_money(request.GET.get("price_min"))
    price_max = normalize_money(request.GET.get("price_max"))
    now = timezone.now()
    AuctionItem.objects.filter(status="open", ends_at__isnull=False, ends_at__lte=now).update(status="closed", ended_at=now)
    auctions_qs = (
        AuctionItem.objects
        .select_related("repair", "repair__device", "repair__device__customer", "seller_user", "organization", "organization__owner")
        .prefetch_related("bids", "images")
        .annotate(bid_total=models.Count("bids"))
        .exclude(status="draft")
    )
    if status:
        auctions_qs = auctions_qs.filter(status=status)
    if query:
        auctions_qs = auctions_qs.filter(
            models.Q(title__icontains=query)
            | models.Q(device_brand__icontains=query)
            | models.Q(device_model__icontains=query)
            | models.Q(seller_city__icontains=query)
            | models.Q(description__icontains=query)
        )
    if province_filter:
        auctions_qs = auctions_qs.filter(seller_province__iexact=province_filter)
    if city_filter:
        auctions_qs = auctions_qs.filter(seller_city__iexact=city_filter)
    if brand_filter:
        auctions_qs = auctions_qs.filter(device_brand__iexact=brand_filter)
    if price_min > 0:
        auctions_qs = auctions_qs.filter(models.Q(current_bid__gte=price_min) | models.Q(current_bid=0, base_price__gte=price_min))
    if price_max > 0:
        auctions_qs = auctions_qs.filter(models.Q(current_bid__lte=price_max) | models.Q(current_bid=0, base_price__lte=price_max))
    ordering = {
        "updated": ("-updated_at", "-created_at"),
        "newest": ("-created_at",),
        "ending": ("ends_at", "-updated_at"),
        "popular": ("-view_count", "-bid_total", "-updated_at"),
        "price_low": ("current_bid", "base_price", "-updated_at"),
        "price_high": ("-current_bid", "-base_price", "-updated_at"),
    }.get(sort, ("-updated_at", "-created_at"))
    auctions_qs = auctions_qs.order_by(*ordering)
    counts = {
        "total": AuctionItem.objects.exclude(status="draft").count(),
        "open": AuctionItem.objects.filter(status="open").count(),
        "closed": AuctionItem.objects.filter(status="closed").count(),
        "sold": AuctionItem.objects.filter(status="sold").count(),
    }
    auctions = list(auctions_qs[:120])
    for auction in auctions:
        auction.recent_public_bids = list(auction.bids.all()[:3])
        for bid in auction.recent_public_bids:
            bid.bidder_name = "پیشنهاددهندهٔ تأییدشده"
        auction.is_current_user_seller = _auction_user_is_owner(request.user, auction, account_profile)
        auction.primary_image = next(iter(auction.images.all()), None)
        auction.remaining_seconds = max(int((auction.ends_at - now).total_seconds()), 0) if auction.ends_at else None
    return render(request, "public_auctions.html", {
        "workshop": workshop,
        "auctions": auctions,
        "counts": counts,
        "status": status,
        "sort": sort,
        "query": query,
        "province_filter": province_filter,
        "city_filter": city_filter,
        "brand_filter": brand_filter,
        "price_min": request.GET.get("price_min", ""),
        "price_max": request.GET.get("price_max", ""),
        "province_options": AuctionItem.objects.exclude(seller_province="").values_list("seller_province", flat=True).distinct().order_by("seller_province"),
        "city_options": AuctionItem.objects.exclude(seller_city="").values_list("seller_city", flat=True).distinct().order_by("seller_city"),
        "brand_options": AuctionItem.objects.exclude(device_brand="").values_list("device_brand", flat=True).distinct().order_by("device_brand"),
        "account_profile": account_profile,
        "seller_name_default": account_profile.full_name if account_profile else (request.user.get_full_name() or request.user.username if request.user.is_authenticated else ""),
        "seller_phone_default": (account_profile.phone if account_profile else request.user.username) if request.user.is_authenticated else "",
        "seller_province_default": account_profile.province if account_profile else "",
        "seller_city_default": account_profile.city if account_profile else "",
        "can_create_auction": bool(request.user.is_authenticated and not _auction_user_is_platform_admin(request.user)),
        "auction_creation_block_reason": (
            "حساب مدیریتی برای نظارت، بررسی و انتشار مزایده‌هاست و امکان ثبت آگهی فروش ندارد."
            if _auction_user_is_platform_admin(request.user) else ""
        ),
        "my_submissions": AuctionItem.objects.filter(seller_user=request.user).prefetch_related("buyer_inquiries").order_by("-updated_at", "-created_at")[:20] if request.user.is_authenticated and not _auction_user_is_platform_admin(request.user) else [],
        "my_inquiries": AuctionBuyerInquiry.objects.filter(buyer_user=request.user).select_related("auction").order_by("-updated_at")[:30] if request.user.is_authenticated else [],
        "seller_repair_code": seller_repair_code,
        "seller_source_repair": seller_source_repair,
        "seller_source_payload": ({
            "imei": seller_source_repair.device.imei or "",
            "title": " ".join(filter(None, [seller_source_repair.device.brand, seller_source_repair.device.model])),
            "description": seller_source_repair.device.problem or "",
            "unrepaired_defect": seller_source_repair.result_note or seller_source_repair.device.problem or "",
        } if seller_source_repair else None),
        "auction_start_jalali": format_jalali_date(timezone.localtime(now + timedelta(hours=1))),
        "auction_start_time": timezone.localtime(now + timedelta(hours=1)).strftime("%H:%M"),
        "auction_end_jalali": format_jalali_date(timezone.localtime(now + timedelta(days=3))),
        "auction_end_time": timezone.localtime(now + timedelta(days=3)).strftime("%H:%M"),
    })

def _auction_view_fingerprint(request, item):
    if not request.session.session_key:
        request.session.create()
    raw = "|".join([
        str(item.public_id),
        str(getattr(request.user, "pk", "") or ""),
        request.session.session_key or "",
        client_ip_address(request) or "",
        (request.META.get("HTTP_USER_AGENT") or "")[:160],
        str(timezone.localdate()),
    ])
    return hashlib.sha256(f"auction-view:{settings.SECRET_KEY}:{raw}".encode("utf-8")).hexdigest()

def public_auction_detail(request, public_id):
    account_profile = _auction_account_profile(request.user)
    item = get_object_or_404(
        AuctionItem.objects.select_related(
            "seller_user", "organization", "organization__owner", "repair", "repair__device", "repair__device__customer"
        ).prefetch_related("images", "bids", "buyer_inquiries"),
        public_id=public_id,
    )
    if item.status == "draft" and not _auction_user_is_owner(request.user, item, account_profile):
        raise Http404("مزایده هنوز منتشر نشده است.")

    viewer_province = getattr(account_profile, "province", "") if account_profile else ""
    viewer_city = getattr(account_profile, "city", "") if account_profile else ""
    fingerprint = _auction_view_fingerprint(request, item)
    try:
        _view, created = AuctionView.objects.get_or_create(
            auction=item,
            fingerprint_hash=fingerprint,
            viewed_on=timezone.localdate(),
            defaults={
                "viewer_user": request.user if request.user.is_authenticated else None,
                "province": viewer_province,
                "city": viewer_city,
            },
        )
        if created:
            AuctionItem.objects.filter(pk=item.pk).update(view_count=F("view_count") + 1)
            item.view_count += 1
    except IntegrityError:
        pass

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "seller_cancel":
            if not _auction_user_is_owner(request.user, item, account_profile):
                return HttpResponseForbidden("فقط فروشنده می‌تواند آگهی خود را لغو کند.")
            with transaction.atomic():
                locked = AuctionItem.objects.select_for_update().filter(pk=item.pk).first()
                if not locked or locked.status not in {"draft", "open"}:
                    messages.error(request, "این آگهی در وضعیت فعلی قابل لغو نیست.")
                elif locked.bids.exists():
                    messages.error(request, "پس از ثبت پیشنهاد خرید، لغو مستقیم آگهی ممکن نیست؛ برای تعیین تکلیف با پشتیبانی تماس بگیرید.")
                else:
                    locked.status = "cancelled"
                    locked.ended_at = timezone.now()
                    locked.review_note = "لغو توسط فروشنده"
                    locked.save(update_fields=["status", "ended_at", "review_note", "updated_at"])
                    messages.success(request, "آگهی لغو شد و از فهرست عمومی خارج شد.")
            return redirect("public_auction_detail", public_id=item.public_id)
        if action == "buyer_inquiry":
            if not request.user.is_authenticated:
                messages.error(request, "برای درخواست ارتباط با فروشنده ابتدا وارد حساب شوید.")
                return redirect(f"/login/?next={request.path}")
            if not account_profile:
                messages.error(request, "برای ارتباط با فروشنده، پنل کاربری فعال لازم است.")
                return redirect("saas:account_status")
            if _auction_user_is_owner(request.user, item, account_profile):
                messages.error(request, "مالک مزایده نمی‌تواند برای آگهی خودش درخواست خرید ثبت کند.")
            elif item.status not in {"open", "closed"}:
                messages.error(request, "درخواست ارتباط برای این وضعیت مزایده فعال نیست.")
            else:
                message, error = validate_plain_text(
                    request.POST.get("message"), field_label="پیام خریدار", max_length=500
                )
                if error:
                    messages.error(request, error)
                else:
                    inquiry = (
                        AuctionBuyerInquiry.objects.filter(
                            auction=item,
                            buyer_user=request.user,
                            status__in=["pending", "approved"],
                        )
                        .order_by("-updated_at")
                        .first()
                    )
                    if inquiry:
                        inquiry.message = message
                        inquiry.buyer_name = account_profile.full_name
                        inquiry.buyer_phone = normalize_phone(account_profile.phone or request.user.username)
                        inquiry.save(update_fields=["message", "buyer_name", "buyer_phone", "updated_at"])
                        messages.info(request, "درخواست قبلی شما به‌روزرسانی شد.")
                    else:
                        AuctionBuyerInquiry.objects.create(
                            auction=item,
                            buyer_user=request.user,
                            buyer_name=account_profile.full_name,
                            buyer_phone=normalize_phone(account_profile.phone or request.user.username),
                            message=message,
                        )
                        messages.success(request, "درخواست ارتباط برای فروشنده ارسال شد. شماره‌ها تا تأیید فروشنده مخفی می‌مانند.")
            return redirect("public_auction_detail", public_id=item.public_id)

        if action == "seller_inquiry_action":
            if not _auction_user_is_owner(request.user, item, account_profile):
                return HttpResponseForbidden("فقط فروشنده می‌تواند درخواست‌های ارتباط را مدیریت کند.")
            inquiry = get_object_or_404(AuctionBuyerInquiry, public_id=request.POST.get("inquiry_id"), auction=item)
            decision = request.POST.get("decision")
            response_text, error = validate_plain_text(
                request.POST.get("seller_response"), field_label="پاسخ فروشنده", max_length=500
            )
            if error:
                messages.error(request, error)
            elif decision == "approve":
                inquiry.status = "approved"
                inquiry.seller_response = response_text
                inquiry.approved_at = timezone.now()
                inquiry.save(update_fields=["status", "seller_response", "approved_at", "updated_at"])
                messages.success(request, "ارتباط تأیید شد؛ اطلاعات تماس فقط برای همین خریدار نمایش داده می‌شود.")
            elif decision == "reject":
                inquiry.status = "rejected"
                inquiry.seller_response = response_text
                inquiry.save(update_fields=["status", "seller_response", "updated_at"])
                messages.warning(request, "درخواست خریدار رد شد.")
            return redirect("public_auction_detail", public_id=item.public_id)

    item.is_current_user_seller = _auction_user_is_owner(request.user, item, account_profile)
    my_inquiry = None
    if request.user.is_authenticated:
        my_inquiry = item.buyer_inquiries.filter(buyer_user=request.user).order_by("-updated_at").first()
    seller_inquiries = item.buyer_inquiries.select_related("buyer_user").order_by("-created_at") if item.is_current_user_seller else []
    item.recent_public_bids = list(item.bids.all()[:10])
    for bid in item.recent_public_bids:
        bid.bidder_name = "پیشنهاددهندهٔ تأییدشده"
    return render(request, "public_auction_detail.html", {
        "item": item,
        "account_profile": account_profile,
        "my_inquiry": my_inquiry,
        "seller_inquiries": seller_inquiries,
    })

def auction_management(request):
    organization = getattr(request, "organization", None)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "auction_expert_quote":
            if not organization:
                messages.error(request, "پنل تعمیرگاه برای ثبت کارشناسی مشخص نیست.")
                return redirect("repairs:auction")
            assignment_id = (request.POST.get("assignment_id") or "").strip()
            quoted_price = normalize_money(request.POST.get("quoted_price"))
            condition_note, note_error = validate_plain_text(
                request.POST.get("condition_note"), field_label="گزارش کارشناسی", max_length=2000
            )
            if quoted_price <= 0:
                messages.error(request, "قیمت کارشناسی باید بیشتر از صفر باشد.")
                return redirect("repairs:auction")
            if note_error:
                messages.error(request, note_error)
                return redirect("repairs:auction")
            with public_schema_context():
                assignment = get_object_or_404(
                    AuctionValuationAssignment.objects.select_for_update(),
                    public_id=assignment_id,
                    assigned_organization_id=organization.id,
                    status__in=["pending", "responded"],
                )
                assignment.quoted_price = quoted_price
                assignment.condition_note = condition_note
                assignment.status = "responded"
                assignment.responded_by = request.user
                assignment.responded_at = timezone.now()
                assignment.save(update_fields=[
                    "quoted_price", "condition_note", "status", "responded_by", "responded_at", "updated_at"
                ])
                auction_public_id = assignment.auction_public_id
                auction_schema_name = assignment.auction_schema_name
            _refresh_auction_valuation_summary(auction_public_id, auction_schema_name)
            messages.success(request, "قیمت کارشناسی ثبت شد؛ فقط اطلاعات گوشی برای مالک و سوپرادمین تجمیع می‌شود.")
            return redirect("repairs:auction")
        if action == "auction_create":
            messages.error(request, "ثبت آگهی باید از فرم عمومی و پس از احراز شماره، کد ملی و کنترل IMEI انجام شود.")
            return redirect("repairs:auction")
        elif action == "auction_bid":
            messages.error(request, "ثبت پیشنهاد فقط از فرم عمومی مزایده و با حساب احرازشده مجاز است.")
            return redirect("repairs:auction")
        elif action == "auction_valuation":
            item = get_object_or_404(AuctionItem, id=request.POST.get("item_id"))
            item.workshop_valuation = normalize_money(request.POST.get("workshop_valuation"))
            item.base_price = item.workshop_valuation or item.base_price
            item.defect_summary = normalize_digits(request.POST.get("defect_summary", "")).strip() or item.defect_summary
            item.healthy_parts = [normalize_digits(x).strip() for x in request.POST.getlist("healthy_parts") if normalize_digits(x).strip()]
            item.description = normalize_digits(request.POST.get("description", "")).strip() or item.description
            item.submitted_for_review_at = item.submitted_for_review_at or timezone.now()
            item.save(update_fields=["workshop_valuation", "base_price", "defect_summary", "healthy_parts", "description", "submitted_for_review_at", "updated_at"])
            messages.success(request, "ارزش‌گذاری و قطعات سالم ثبت شد؛ آیتم در انتظار تأیید سوپرادمین است.")
        elif action == "auction_status":
            item = get_object_or_404(AuctionItem, id=request.POST.get("item_id"))
            target_status = (request.POST.get("status") or "").strip()
            allowed_transitions = {"open": {"closed", "sold"}, "closed": {"sold"}, "sold": set(), "cancelled": set(), "draft": set()}
            if target_status not in allowed_transitions.get(item.status, set()):
                messages.error(request, "این تغییر وضعیت مجاز نیست؛ انتشار فقط با تأیید سوپرادمین انجام می‌شود.")
                return redirect("repairs:auction")
            item.status = target_status
            if item.status == "sold":
                item.winner_name = request.POST.get("winner_name", "").strip() or item.bidder_name
                item.winner_phone = normalize_phone(request.POST.get("winner_phone")) or item.bidder_phone
                item.settlement_note = request.POST.get("settlement_note", "").strip()
            item.save(update_fields=["status", "winner_name", "winner_phone", "settlement_note", "updated_at"])
        return redirect("repairs:auction")
    auctions_qs = AuctionItem.objects.select_related("repair", "repair__device", "repair__device__customer").order_by("-created_at")
    auctions = list(auctions_qs[:80])
    counts = {
        "total": auctions_qs.count(),
        "open": AuctionItem.objects.filter(status="open").count(),
        "sold": AuctionItem.objects.filter(status="sold").count(),
        "draft": AuctionItem.objects.filter(status="draft").count(),
    }
    repairs = Repair.objects.select_related("device", "device__customer").exclude(status="delivered").order_by("-created_at")[:80]
    auction_matches = AuctionPartMatch.objects.select_related("auction", "part_request", "part_request__repair").exclude(status="dismissed").order_by("-created_at")[:80]
    valuation_request_count = 0
    if organization:
        with public_schema_context():
            valuation_request_count = AuctionValuationAssignment.objects.filter(
                assigned_organization_id=organization.id,
                status="pending",
            ).count()
    return render(request, "repairs/auction.html", {
        "auctions": auctions,
        "counts": counts,
        "repairs": repairs,
        "auction_matches": auction_matches,
        "valuation_request_count": valuation_request_count,
        "can_create_auction": not _auction_user_is_platform_admin(request.user),
        "today_jalali": format_jalali_date(timezone.localtime(timezone.now())),
    })

def auction_valuation_requests(request):
    organization = getattr(request, "organization", None)
    if not organization:
        messages.error(request, "پنل تعمیرگاه برای مشاهده ارجاع‌ها مشخص نیست.")
        return redirect("repairs:auction")
    now = timezone.now()
    if request.method == "POST":
        assignment_id = (request.POST.get("assignment_id") or "").strip()
        quoted_price = normalize_money(request.POST.get("quoted_price"))
        condition_note, note_error = validate_plain_text(
            request.POST.get("condition_note"), field_label="گزارش کارشناسی", max_length=2000
        )
        if quoted_price <= 0:
            messages.error(request, "قیمت کارشناسی باید بیشتر از صفر باشد.")
        elif note_error:
            messages.error(request, note_error)
        else:
            with public_schema_context(), transaction.atomic():
                assignment = get_object_or_404(
                    AuctionValuationAssignment.objects.select_for_update(),
                    public_id=assignment_id,
                    assigned_organization_id=organization.id,
                    status__in=["pending", "responded"],
                )
                if assignment.expires_at and assignment.expires_at <= now and assignment.status != "responded":
                    assignment.status = "expired"
                    assignment.save(update_fields=["status", "updated_at"])
                    messages.error(request, "مهلت این درخواست کارشناسی پایان یافته است.")
                    return redirect("repairs:auction_valuation_requests")
                assignment.quoted_price = quoted_price
                assignment.condition_note = condition_note
                assignment.status = "responded"
                assignment.responded_by = request.user
                assignment.responded_at = now
                assignment.viewed_at = assignment.viewed_at or now
                assignment.save(update_fields=[
                    "quoted_price", "condition_note", "status", "responded_by", "responded_at", "viewed_at", "updated_at"
                ])
                auction_public_id = assignment.auction_public_id
                auction_schema_name = assignment.auction_schema_name
            _refresh_auction_valuation_summary(auction_public_id, auction_schema_name)
            messages.success(request, "قیمت کارشناسی ثبت شد و در پرونده مزایده تجمیع شد.")
        return redirect("repairs:auction_valuation_requests")

    status = (request.GET.get("status") or "active").strip()
    query = normalize_digits(request.GET.get("q", "")).strip()
    with public_schema_context():
        AuctionValuationAssignment.objects.filter(
            assigned_organization_id=organization.id,
            status="pending",
            expires_at__isnull=False,
            expires_at__lte=now,
        ).update(status="expired", updated_at=now)
        qs = AuctionValuationAssignment.objects.filter(assigned_organization_id=organization.id)
        if status == "active":
            qs = qs.filter(status__in=["pending", "responded"])
        elif status:
            qs = qs.filter(status=status)
        if query:
            qs = qs.filter(
                models.Q(device_snapshot__brand__icontains=query)
                | models.Q(device_snapshot__model__icontains=query)
                | models.Q(device_snapshot__imei__icontains=query)
            )
        assignments = list(qs.select_related("responded_by").order_by("status", "-created_at")[:200])
        pending_ids = [row.pk for row in assignments if not row.viewed_at and row.status == "pending"]
        if pending_ids:
            AuctionValuationAssignment.objects.filter(pk__in=pending_ids).update(viewed_at=now)
            for row in assignments:
                if row.pk in pending_ids:
                    row.viewed_at = now
        counts = {
            "all": AuctionValuationAssignment.objects.filter(assigned_organization_id=organization.id).count(),
            "pending": AuctionValuationAssignment.objects.filter(assigned_organization_id=organization.id, status="pending").count(),
            "responded": AuctionValuationAssignment.objects.filter(assigned_organization_id=organization.id, status="responded").count(),
            "expired": AuctionValuationAssignment.objects.filter(assigned_organization_id=organization.id, status="expired").count(),
        }
    return render(request, "repairs/auction_valuation_requests.html", {
        "assignments": assignments,
        "counts": counts,
        "filters": {"status": status, "q": query},
        "now": now,
    })

__all__ = ['_parse_auction_datetime', '_auction_account_profile', '_auction_user_is_platform_admin', '_auction_identity_hash', '_auction_user_is_owner', '_auction_text', '_auction_valuation_safe_text', '_auction_device_snapshot', '_assign_auction_valuation_requests', '_refresh_auction_valuation_summary', 'public_auctions', '_auction_view_fingerprint', 'public_auction_detail', 'auction_management', 'auction_valuation_requests']
