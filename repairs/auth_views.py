"""Public login, OTP, registration, and password recovery.

Generated from the former monolithic ``repairs.views`` module.
"""

from .view_support import *
from config.client_ip import client_ip_address

def _credit_signup_referral_reward(*, referrer, referred_profile):
    """Credit the configured one-time reward once, in the registration transaction."""
    if not referrer or not referred_profile or referred_profile.referred_by_id != referrer.pk:
        return Decimal("0")
    if referred_profile.user_id == referrer.pk:
        return Decimal("0")

    from saas.models import ReferralProgramSetting, ReferralSignupReward

    setting = ReferralProgramSetting.current()
    reward_amount = Decimal(setting.signup_reward_toman or 0)
    if not setting.signup_reward_enabled or reward_amount <= 0:
        return Decimal("0")

    reward, created = ReferralSignupReward.objects.get_or_create(
        referred_profile=referred_profile,
        defaults={"referrer": referrer, "reward_toman": reward_amount},
    )
    if not created:
        return Decimal("0")

    referrer_profile, _ = AccountProfile.objects.select_for_update().get_or_create(
        user=referrer,
        defaults={"phone": "", "status": "active"},
    )
    referrer_profile.referral_balance_toman = Decimal(referrer_profile.referral_balance_toman or 0) + reward_amount
    referrer_profile.save(update_fields=["referral_balance_toman", "updated_at"])
    return reward.reward_toman


def registration_city_map():
    _provinces, city_map = province_city_choices()
    return city_map

def registration_provinces():
    provinces, _city_map = province_city_choices()
    return [(province.name, province.name) for province in provinces]

def _auth_phone_variants(phone):
    """Return exact legacy/mobile presentations worth checking with indexed lookups."""
    canonical = canonical_iran_mobile(phone)
    if not re.fullmatch(r"09\d{9}", canonical or ""):
        return ()
    national = canonical[1:]
    variants = [canonical, national, f"98{national}", f"0098{national}", f"+98{national}"]
    ascii_to_persian = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
    ascii_to_arabic = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
    for value in tuple(variants):
        variants.extend((value.translate(ascii_to_persian), value.translate(ascii_to_arabic)))
    return tuple(dict.fromkeys(value for value in variants if value))


def users_for_phone(phone, *, limit=25):
    """Resolve every account that belongs to one Iranian mobile number.

    Old production imports contain +98/0098 prefixes, Persian digits and, in a
    few cases, more than one account with the same mobile.  Returning all
    candidates lets login verify the supplied password instead of blindly
    selecting the first row and rejecting a valid user.
    """
    canonical = canonical_iran_mobile(phone)
    if not re.fullmatch(r"09\d{9}", canonical or ""):
        return []

    variants = _auth_phone_variants(canonical)
    found = {}

    for profile in (
        AccountProfile.objects.select_related("user")
        .filter(phone__in=variants)
        .order_by("id")[:limit]
    ):
        found.setdefault(profile.user_id, profile.user)
    for user in User.objects.filter(username__in=variants).order_by("id")[:limit]:
        found.setdefault(user.id, user)

    # Slow compatibility path only when exact/index-friendly values did not
    # resolve the account.  The final four digits keep the candidate set small
    # while Python canonicalization handles spaces, punctuation and old +98 rows.
    if len(found) < limit:
        tail = canonical[-4:]
        profile_candidates = (
            AccountProfile.objects.select_related("user")
            .filter(phone__icontains=tail)
            .order_by("id")[: max(limit * 4, 60)]
        )
        for profile in profile_candidates:
            if canonical_iran_mobile(profile.phone) == canonical:
                found.setdefault(profile.user_id, profile.user)
                if len(found) >= limit:
                    break

    if len(found) < limit:
        tail = canonical[-4:]
        for user in User.objects.filter(username__icontains=tail).order_by("id")[: max(limit * 4, 60)]:
            if canonical_iran_mobile(user.username) == canonical:
                found.setdefault(user.id, user)
                if len(found) >= limit:
                    break

    return list(found.values())


def user_for_phone(phone):
    """Compatibility helper: return the first account for a mobile number."""
    users = users_for_phone(phone, limit=25)
    return users[0] if users else None


def recoverable_users_for_phone(phone):
    """Accounts allowed to use public password recovery for this mobile."""
    return [user for user in users_for_phone(phone, limit=25) if not user.is_superuser]


def recoverable_user_for_phone(phone):
    """Return a unique recoverable account, never guess between duplicates."""
    users = recoverable_users_for_phone(phone)
    return users[0] if len(users) == 1 else None


def users_for_login_identifier(identifier):
    identifier = (identifier or "").strip()
    if not identifier:
        return []
    candidates = []
    seen = set()

    # An exact username is always first; this preserves explicit usernames even
    # when another imported profile happens to share the same mobile.
    direct = User.objects.filter(username__iexact=identifier).order_by("id").first()
    if direct:
        candidates.append(direct)
        seen.add(direct.id)

    canonical = canonical_iran_mobile(identifier)
    if re.fullmatch(r"09\d{9}", canonical or ""):
        for user in users_for_phone(canonical):
            if user.id not in seen:
                candidates.append(user)
                seen.add(user.id)
    return candidates


def user_for_login_identifier(identifier):
    """Compatibility helper used by older callers."""
    users = users_for_login_identifier(identifier)
    return users[0] if users else None

def public_login(request):
    if request.user.is_authenticated:
        return redirect(role_home_url(request.user))
    errors = {}
    next_url = request.GET.get("next") or request.POST.get("next") or ""
    if request.method == "POST":
        identifier = (request.POST.get("identifier") or request.POST.get("phone") or "").strip()
        password = request.POST.get("password", "")
        remember = request.POST.get("remember") == "on"
        if len(identifier) < 3:
            errors["identifier"] = "نام کاربری یا شماره موبایل را وارد کنید."
        if not password:
            errors["password"] = "رمز عبور را وارد کنید."
        candidates = users_for_login_identifier(identifier) if not errors else []
        user = None
        password_reset_required = False
        inactive_password_match = False
        if candidates and not errors:
            for candidate in candidates:
                if not candidate.has_usable_password():
                    continue
                authenticated = authenticate(request, username=candidate.username, password=password)
                if authenticated is not None:
                    user = authenticated
                    break
                # ModelBackend rejects inactive users before returning them. If
                # the password itself is correct, expose an account-status error
                # instead of misleading the user with "wrong password".
                if not candidate.is_active and candidate.check_password(password):
                    inactive_password_match = True

            password_reset_required = bool(candidates) and all(
                not candidate.has_usable_password() for candidate in candidates
            )

        if user is None and not errors:
            if password_reset_required:
                errors["global"] = "این حساب از نسخه قدیمی مهاجرت شده و هنوز رمز قابل ورود ندارد. با تأیید شماره موبایل، یک رمز جدید تعیین کنید."
                errors["password_reset_required"] = True
            elif inactive_password_match:
                errors["global"] = "رمز صحیح است اما حساب ورود غیرفعال است. وضعیت حساب باید توسط مدیر بررسی شود."
            else:
                errors["global"] = "نام کاربری، شماره موبایل یا رمز عبور صحیح نیست."
        if user is not None:
            login(request, user)
            if not remember:
                request.session.set_expiry(0)
            profile = getattr(user, "saas_profile", None)
            target = role_home_url(user)
            if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
                if next_url.startswith("/auctions/") or user.is_superuser or target == "/panel/":
                    target = next_url
            return redirect(target)
    login_identifier = (request.POST.get("identifier") or request.POST.get("phone") or "").strip()
    return render(request, "auth/login.html", {
        "errors": errors,
        "next": next_url,
        "form_data": request.POST,
        "login_identifier": login_identifier,
    })

@require_http_methods(["GET", "POST"])
def public_logout(request):
    if request.method == "GET":
        return render(request, "auth/logout_confirm.html")
    logout(request)
    messages.success(request, "با موفقیت خارج شدید.")
    return redirect("public_home")

@never_cache
def public_captcha(request):
    if request.method != "GET":
        return JsonResponse({"ok": False, "error": "درخواست نامعتبر است."}, status=405)
    response = JsonResponse({"ok": True, **issue_captcha()})
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    return response

def public_otp_send(request):
    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "درخواست نامعتبر است."}, status=405)
    if not verify_captcha(request.POST.get("captcha_token"), request.POST.get("captcha_answer")):
        return JsonResponse({"ok": False, "error": "پاسخ کپچای امنیتی صحیح نیست. کپچا را تازه کنید."}, status=400)
    phone = normalize_phone(request.POST.get("phone"))
    purpose = request.POST.get("purpose") or "register"
    if purpose not in {"register", "password_reset", "theft_report", "auction_seller"}:
        return JsonResponse({"ok": False, "error": "نوع درخواست تایید معتبر نیست."}, status=400)
    if purpose == "auction_seller":
        profile = _auction_account_profile(request.user)
        account_phone = normalize_phone(getattr(profile, "phone", "") or getattr(request.user, "username", "")) if profile else ""
        if not request.user.is_authenticated or not account_phone or account_phone != phone:
            return JsonResponse({"ok": False, "error": "ارسال کد مزایده فقط برای شماره موبایل حساب فعال مجاز است."}, status=403)
    if not re.fullmatch(r"09\d{9}", phone or ""):
        return JsonResponse({"ok": False, "error": "شماره موبایل معتبر وارد کنید."}, status=400)
    if purpose == "register" and user_for_phone(phone):
        return JsonResponse({"ok": False, "error": "این شماره قبلاً ثبت شده است."}, status=400)
    if purpose == "password_reset":
        recoverable = recoverable_users_for_phone(phone)
        if not recoverable:
            return JsonResponse({"ok": False, "error": "کاربری با این شماره پیدا نشد."}, status=400)
        if len(recoverable) > 1:
            return JsonResponse({"ok": False, "error": "برای این شماره بیش از یک حساب وجود دارد. برای جلوگیری از تغییر رمز حساب اشتباه، از مدیر سامانه بخواهید حساب‌های تکراری را بررسی کند."}, status=409)
    result = create_and_send_otp(request, phone, purpose)
    if not result.success:
        status_code = 429 if result.retry_after or "زیادی" in result.error else 502
        payload = {"ok": False, "error": result.error}
        if result.retry_after:
            payload["retry_after"] = result.retry_after
        return JsonResponse(payload, status=status_code)
    payload = {"ok": True, "token": result.token, "expires_in": result.expires_in, "retry_after": 120, "message": "کد تایید ارسال شد."}
    if result.debug_code:
        payload["debug_code"] = result.debug_code
        payload["message"] = "کد در حالت تست ساخته شد."
    return JsonResponse(payload)

def public_otp_verify(request):
    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "درخواست نامعتبر است."}, status=405)
    phone = normalize_phone(request.POST.get("phone"))
    purpose = request.POST.get("purpose") or "register"
    token = (request.POST.get("token") or "").strip()
    code = only_digits(request.POST.get("code"))
    result = verify_otp(token, phone, purpose, code)
    return JsonResponse({"ok": result.success, "token": result.token, "error": result.error}, status=200 if result.success else 400)

def public_register(request):
    errors = {}
    public_roles = {
        "individual": "کاربر عادی",
        "workshop_owner": "تعمیرگاه",
        "supplier": "تأمین‌کننده",
        "warranty_company": "شرکت‌ها",
        "courier": "پیک",
    }
    selected_role = (request.GET.get("role") or "").strip()
    form_data = request.POST if request.method == "POST" else {
        "public_role": selected_role if selected_role in public_roles else "",
        "first_name": (request.GET.get("first_name") or "").strip(),
        "last_name": (request.GET.get("last_name") or "").strip(),
        "phone": normalize_phone(request.GET.get("phone")),
        "province": (request.GET.get("province") or "").strip(),
        "city": (request.GET.get("city") or "").strip(),
        "referral_code": (request.GET.get("ref") or request.GET.get("referral") or "").strip().lstrip("@"),
    }
    organization_roles = {"workshop_owner", "supplier", "warranty_company"}
    manual_approval_roles = {"warranty_company", "courier"}
    if request.method == "POST":
        public_role = request.POST.get("public_role") or ""
        first_name, first_name_error = validate_plain_text(
            request.POST.get("first_name"), field_label="نام", max_length=80, multiline=False
        )
        last_name, last_name_error = validate_plain_text(
            request.POST.get("last_name"), field_label="نام خانوادگی", max_length=100, multiline=False
        )
        gender = request.POST.get("gender") or "male"
        national_code = only_digits(request.POST.get("national_code"))
        phone = normalize_phone(request.POST.get("phone"))
        email = (request.POST.get("email") or "").strip()
        password = request.POST.get("password") or ""
        confirm_password = request.POST.get("confirm_password") or ""
        province = request.POST.get("province") or ""
        city = request.POST.get("city") or ""
        address, address_error = validate_plain_text(
            request.POST.get("address"), field_label="نشانی", max_length=700, multiline=True
        )
        postal_code = only_digits(request.POST.get("postal_code"))
        latitude_raw = (request.POST.get("latitude") or "").strip()
        longitude_raw = (request.POST.get("longitude") or "").strip()
        organization_name, organization_name_error = validate_plain_text(
            request.POST.get("organization_name"), field_label="نام مجموعه", max_length=180, multiline=False
        )
        license_number = only_digits(request.POST.get("license_number"))
        license_file = request.FILES.get("license_file")
        expertise, expertise_error = validate_plain_text(
            request.POST.get("expertise"), field_label="تخصص", max_length=800, multiline=True
        )
        vehicle_plate, vehicle_plate_error = validate_plain_text(
            request.POST.get("vehicle_plate"), field_label="پلاک وسیله نقلیه", max_length=80, multiline=False
        )
        otp_token = (request.POST.get("otp_token") or "").strip()
        referral_code = (request.POST.get("referral_code") or "").strip().lstrip("@").lower()
        referrer = None
        if referral_code:
            referrer = User.objects.filter(username__iexact=referral_code, is_active=True, is_superuser=False).first()
            if not referrer:
                errors["referral_code"] = "کد معرف معتبر نیست. کد معرف همان نام کاربری شخص معرف است."

        for field_name, field_error in {
            "first_name": first_name_error,
            "last_name": last_name_error,
            "address": address_error,
            "organization_name": organization_name_error,
            "expertise": expertise_error,
            "vehicle_plate": vehicle_plate_error,
        }.items():
            if field_error:
                errors[field_name] = field_error

        if public_role not in public_roles:
            errors["public_role"] = "نوع حساب را انتخاب کنید."
        if len(first_name) < 2:
            errors["first_name"] = "نام را کامل وارد کنید."
        elif not is_persian_person_name(first_name):
            errors["first_name"] = "نام باید فقط با حروف فارسی وارد شود."
        if len(last_name) < 2:
            errors["last_name"] = "نام خانوادگی را کامل وارد کنید."
        elif not is_persian_person_name(last_name):
            errors["last_name"] = "نام خانوادگی باید فقط با حروف فارسی وارد شود."
        if gender not in {"male", "female"}:
            errors["gender"] = "جنسیت معتبر نیست."
        if not re.fullmatch(r"\d{10}", national_code or ""):
            errors["national_code"] = "کد ملی باید دقیقاً ۱۰ رقم باشد."
        if not re.fullmatch(r"09\d{9}", phone or ""):
            errors["phone"] = "شماره موبایل باید با 09 شروع شود و 11 رقم باشد."
        if phone and user_for_phone(phone):
            errors["phone"] = "این شماره قبلاً ثبت شده است."
        if referrer and referral_code == phone.lower():
            errors["referral_code"] = "نمی‌توانید خودتان را به‌عنوان معرف ثبت کنید."
        if password != confirm_password:
            errors["confirm_password"] = "رمز عبور و تکرار آن یکسان نیست."
        if len(password) < 8:
            errors["password"] = "رمز عبور حداقل ۸ کاراکتر باشد."
        elif public_role in public_roles:
            candidate = User(username=phone, first_name=first_name, last_name=last_name, email=email)
            try:
                validate_password(password, user=candidate)
            except ValidationError as exc:
                errors["password"] = " ".join(exc.messages)
        if not province:
            errors["province"] = "استان را انتخاب کنید."
        if not city:
            errors["city"] = "شهرستان را انتخاب کنید."
        canonical_province, canonical_city = canonical_iran_location(province, city)
        if province and city and not (canonical_province and canonical_city):
            errors["city"] = "شهر انتخاب‌شده با استان مطابقت ندارد."
        elif canonical_province and canonical_city:
            province, city = canonical_province, canonical_city
        if public_role in organization_roles and len(organization_name) < 2:
            errors["organization_name"] = "نام مجموعه را وارد کنید."
        latitude = longitude = None
        if public_role in organization_roles and len(organization_name) >= 2 and not is_persian_business_name(organization_name):
            errors["organization_name"] = "نام مغازه یا مجموعه فقط می‌تواند شامل حروف فارسی یا انگلیسی، عدد و علائم معمول باشد."
        if latitude_raw or longitude_raw:
            try:
                latitude = Decimal(latitude_raw)
                longitude = Decimal(longitude_raw)
                if not (Decimal("24") <= latitude <= Decimal("40") and Decimal("43") <= longitude <= Decimal("64")):
                    raise InvalidOperation
            except (InvalidOperation, TypeError):
                latitude = longitude = None
                if public_role in organization_roles:
                    errors["map_location"] = "موقعیت دقیق محل فعالیت را روی نقشه انتخاب کنید."
        elif public_role in organization_roles:
            errors["map_location"] = "موقعیت دقیق محل فعالیت را روی نقشه انتخاب کنید."
        if public_role in organization_roles and len(address) < 8:
            if latitude is not None and longitude is not None:
                address = f"مختصات دقیق انتخاب‌شده روی نقشه: {latitude}, {longitude}"
            else:
                errors["address"] = "نشانی محل فعالیت را از نقشه انتخاب کنید؛ اگر نشانی خوانده نشد، مختصات دقیق ذخیره می‌شود."
        if public_role == "courier" and len(vehicle_plate) < 3:
            errors["vehicle_plate"] = "پلاک یا شناسه وسیله نقلیه را وارد کنید."
        if license_file:
            upload_error = validate_image_upload(license_file)
            if upload_error:
                errors["license_file"] = upload_error

        challenge = verified_challenge(otp_token, phone, "register") if phone and otp_token else None
        if not challenge:
            errors["otp_code"] = "شماره موبایل هنوز با کد یکبار مصرف تایید نشده است."
        if request.POST.get("registration_terms_accepted") != "on":
            errors["registration_terms_accepted"] = "مطالعه و پذیرش قوانین ثبت‌نام الزامی است."

        if not errors:
            with transaction.atomic():
                login_username = phone
                user = User.objects.create_user(username=login_username, password=password, first_name=first_name, last_name=last_name, email=email)
                profile_status = "pending" if public_role in manual_approval_roles else "active"
                profile = AccountProfile.objects.create(
                    user=user,
                    public_role=public_role,
                    status=profile_status,
                    phone=phone,
                    national_code=national_code,
                    gender=gender,
                    province=province,
                    city=city,
                    address=address,
                    postal_code=postal_code,
                    latitude=latitude,
                    longitude=longitude,
                    organization_name=organization_name,
                    license_number=license_number,
                    license_image=license_file,
                    expertise=expertise,
                    vehicle_plate=vehicle_plate,
                    referred_by=referrer,
                    referred_at=timezone.now() if referrer else None,
                    metadata={
                        "registration_source": "public_web",
                        "registration_success_sms_required": True,
                        "provisioning_state": "pending" if public_role in organization_roles else "ready",
                        "signup_referral_username": referrer.username if referrer else "",
                        "login_username": user.username,
                        "registration_terms_version": "1.0",
                        "registration_terms_accepted_at": timezone.now().isoformat(),
                    },
                )
                _credit_signup_referral_reward(referrer=referrer, referred_profile=profile)
                legacy_type = "workshop" if public_role == "workshop_owner" else public_role
                PublicRegistrationRequest.objects.create(
                    user=user,
                    user_type=legacy_type,
                    first_name=first_name,
                    last_name=last_name,
                    gender=gender,
                    national_code=national_code,
                    phone=phone,
                    email=email,
                    province=province,
                    city=city,
                    workshop_name=organization_name,
                    has_license=bool(license_file or license_number),
                    license_image=license_file,
                    status="approved" if profile_status == "active" else "pending",
                    note=f"ثبت‌نام نقش‌محور مرکز کنترل | نقش: {public_roles[public_role]} | نشانی: {address or '-'} | مختصات: {latitude_raw or '-'}, {longitude_raw or '-'} | تخصص: {expertise} | پلاک: {vehicle_plate}",
                )
                # فعال‌سازی عضویت نیازمند تأیید دستی نیست؛ ایجاد schema برای نقش‌های کسب‌وکاری خارج از درخواست وب انجام می‌شود.
                consume_challenge(challenge)
                login(request, user)
            if public_role == "individual":
                try:
                    link_online_leads_to_user(phone, user)
                except Exception:
                    logger.exception("Could not attach online repair leads after individual signup", extra={"user_id": user.pk})

            if profile.status == "active":
                from saas.services import activate_profile_without_blocking

                if public_role in organization_roles:
                    try:
                        # Account activation is immediate; expensive tenant DDL/migrations
                        # are handled by the provisioning worker after this response.
                        activate_profile_without_blocking(
                            profile,
                            approved_by=None,
                            ip_address=client_ip_address(request),
                        )
                    except Exception:
                        logger.exception(
                            "Could not queue workspace provisioning after public registration",
                            extra={"user_id": user.pk, "public_role": public_role},
                        )
                        metadata = dict(profile.metadata or {})
                        metadata.update({
                            "provisioning_state": "failed",
                            "provisioning_error": "workspace_queue_failed",
                        })
                        AccountProfile.objects.filter(pk=profile.pk).update(metadata=metadata)
                    messages.info(
                        request,
                        "اطلاعات ثبت‌نام ذخیره شد. فضای کاری و جدول‌های موردنیاز در حال آماده‌سازی هستند؛ لازم نیست دوباره ثبت‌نام کنید. پس از تکمیل، پیامک موفقیت برای شما ارسال می‌شود.",
                    )
                    return redirect("saas:account_status")

                activate_profile_without_blocking(
                    profile,
                    approved_by=None,
                    ip_address=client_ip_address(request),
                )
            if public_role in manual_approval_roles:
                messages.success(request, "ثبت‌نام شما ثبت شد و بعد از تایید سوپرادمین فعال می‌شود.")
                return redirect("saas:account_status")
            messages.success(request, "عضویت شما فعال شد و اکنون می‌توانید وارد پنل شوید.")
            return redirect(role_home_url(user))

    return render(request, "auth/register.html", {
        "errors": errors,
        "form_data": form_data,
        "provinces": registration_provinces(),
        "city_map_json": json.dumps(registration_city_map(), ensure_ascii=False),
        "public_roles": public_roles,
    })

def public_forgot_password(request):
    errors = {}
    step = request.POST.get("step") or request.GET.get("step") or "phone"
    phone = canonical_iran_mobile(
        request.POST.get("phone") or request.GET.get("phone") or request.session.get("reset_phone") or ""
    )
    if request.method == "GET" or "forgot_captcha" not in request.session:
        request.session["forgot_captcha"] = "".join(random.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4))

    if request.method == "POST":
        if step == "phone":
            captcha_input = (request.POST.get("captcha") or "").strip().upper()
            expected = (request.session.get("forgot_captcha") or "").upper()
            if not re.fullmatch(r"09\d{9}", phone or ""):
                errors["phone"] = "شماره موبایل باید با 09 شروع شود و 11 رقم باشد."
            if captcha_input != expected:
                errors["captcha"] = "کد امنیتی صحیح نیست."
            recoverable = recoverable_users_for_phone(phone)
            if not recoverable:
                errors["phone"] = "کاربری با این شماره پیدا نشد."
            elif len(recoverable) > 1:
                errors["phone"] = "برای این شماره بیش از یک حساب وجود دارد. برای امنیت، ابتدا حساب تکراری توسط مدیر سامانه بررسی شود."
            if not errors:
                result = create_and_send_otp(request, phone, "password_reset")
                if result.success:
                    request.session["reset_phone"] = phone
                    request.session["reset_otp_token"] = result.token
                    step = "otp"
                    messages.success(request, "کد بازیابی رمز پیامک شد.")
                else:
                    errors["global"] = result.error
        elif step == "otp":
            token = request.session.get("reset_otp_token") or ""
            otp_code = only_digits(request.POST.get("otp_code"))
            result = verify_otp(token, phone, "password_reset", otp_code)
            if not result.success:
                errors["otp_code"] = result.error
                step = "otp"
            else:
                request.session["reset_verified_token"] = result.token
                step = "password"
        elif step == "password":
            token = request.session.get("reset_verified_token") or ""
            challenge = verified_challenge(token, phone, "password_reset")
            if not challenge:
                errors["global"] = "ابتدا شماره موبایل را با کد پیامکی تایید کنید."
                step = "phone"
            else:
                new_password = request.POST.get("new_password") or ""
                confirm_password = request.POST.get("confirm_password") or ""
                if len(new_password) < 8:
                    errors["new_password"] = "رمز عبور جدید حداقل ۸ کاراکتر باشد."
                else:
                    try:
                        validate_password(new_password, user=recoverable_user_for_phone(phone))
                    except ValidationError as exc:
                        errors["new_password"] = " ".join(exc.messages)
                if new_password != confirm_password:
                    errors["confirm_password"] = "رمز عبور و تکرار آن یکسان نیست."
                if not errors:
                    user = recoverable_user_for_phone(phone)
                    if not user:
                        errors["global"] = "حساب مرتبط با این شماره پیدا نشد."
                        step = "phone"
                        return render(request, "auth/forgot_password.html", {
                            "errors": errors,
                            "step": step,
                            "phone": phone,
                            "captcha_code": request.session.get("forgot_captcha", ""),
                        })
                    user.set_password(new_password)
                    profile = getattr(user, "saas_profile", None)
                    # Legacy workshop owners were imported with unusable
                    # passwords and may also carry an inactive auth flag. A
                    # verified reset must restore login when the SaaS profile
                    # itself is not suspended.
                    if profile and profile.status == "active":
                        user.is_active = True
                        user.save(update_fields=["password", "is_active"])
                    else:
                        user.save(update_fields=["password"])
                    if profile:
                        profile.must_change_password = False
                        profile.password_changed_at = timezone.now()
                        profile.save(update_fields=["must_change_password", "password_changed_at", "updated_at"])
                    consume_challenge(challenge)
                    for key in ["reset_phone", "reset_otp_token", "reset_verified_token"]:
                        request.session.pop(key, None)
                    messages.success(request, "رمز عبور با موفقیت تغییر کرد. اکنون وارد شوید.")
                    return redirect("public_login")
    reset_otp_seconds_left = 0
    if step == "otp":
        try:
            challenge = OtpChallenge.objects.filter(
                token=request.session.get("reset_otp_token"),
                phone=phone,
                purpose="password_reset",
            ).values("expires_at").first()
        except (TypeError, ValueError):
            challenge = None
        if challenge:
            reset_otp_seconds_left = max(0, int((challenge["expires_at"] - timezone.now()).total_seconds()))
    return render(request, "auth/forgot_password.html", {
        "errors": errors,
        "step": step,
        "phone": phone,
        "captcha_code": request.session.get("forgot_captcha", ""),
        "reset_otp_seconds_left": reset_otp_seconds_left,
    })

@login_required(login_url="/login/")
@require_GET
def session_activity(request):
    response = JsonResponse({"ok": True, "ts": int(timezone.now().timestamp())})
    response["Cache-Control"] = "no-store, max-age=0"
    return response

def public_signup(request):
    return public_register(request)

__all__ = ['registration_city_map', 'registration_provinces', 'user_for_phone', 'user_for_login_identifier', 'public_login', 'public_logout', 'public_captcha', 'public_otp_send', 'public_otp_verify', 'public_register', 'public_forgot_password', 'session_activity', 'public_signup']
