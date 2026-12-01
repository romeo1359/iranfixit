"""Canonical, user-facing SMS event catalogue.

Legacy template rows and codes remain available to old in-flight workflows,
but only these events are exposed by the platform pattern editor and tenant
event settings.
"""

SMS_PATTERN_CATEGORIES = (
    ("repair", "پذیرش و تعمیر"),
    ("finance", "مالی و پرداخت"),
    ("platform", "سامانه"),
    ("courier", "پیک و تحویل"),
    ("warranty", "گارانتی"),
    ("support", "پشتیبانی"),
    ("market", "مزایده و سرقت"),
    ("security", "احراز هویت و امنیت"),
)

# code, visible title, category. Order is intentional and matches the requested
# operational sequence within each section.
SMS_PATTERN_EVENTS = (
    ("repair_received", "پذیرش جدید", "repair"),
    ("repair_received_multi", "پذیرش چند دستگاه", "repair"),
    ("repair_failed_ready", "تعمیر ناموفق و آماده تحویل", "repair"),
    ("repair_coordination", "نیاز به هماهنگی برای تعمیر", "repair"),
    ("waiting_part_customer", "اطلاع نیاز به قطعه برای مشتری", "repair"),
    ("repair_no_action_ready", "تعمیر بدون اقدام و آماده تحویل", "repair"),
    ("repair_success_colleague_with_amount", "تعمیر موفق و آماده تحویل با قیمت برای همکار", "repair"),
    ("repair_success_colleague_without_amount", "تعمیر موفق و آماده تحویل بدون قیمت برای همکار", "repair"),
    ("repair_success_customer_with_amount", "تعمیر موفق و آماده تحویل با قیمت برای مشتری", "repair"),
    ("repair_success_customer_without_amount", "تعمیر موفق و آماده تحویل بدون قیمت برای مشتری", "repair"),
    ("card_transfer_account", "ارسال هزینه تعمیر و شماره کارت برای پرداخت کارت‌به‌کارت", "repair"),
    ("outsource_referred", "دریافت گوشی واسپاری از همکار", "repair"),
    ("delivery_customer_with_amount", "تحویل گوشی به مشتری با مبلغ دریافتی", "repair"),
    ("delivery_customer_without_amount", "تحویل گوشی به مشتری بدون مبلغ", "repair"),
    ("delivery_colleague_with_amount", "تحویل گوشی به همکار با مبلغ دریافتی", "repair"),
    ("delivery_colleague_without_amount", "تحویل گوشی به همکار بدون مبلغ دریافتی", "repair"),
    ("customer_survey_invite", "دعوت مشتری به نظرسنجی پس از تحویل", "repair"),
    ("repair_failed_auction", "دعوت مشتری برای شرکت در مزایده هنگام تحویل", "repair"),

    ("check_due_week", "اعلام سررسید چک یک هفته قبل", "finance"),
    ("check_returned", "اعلام برگشت شدن چک", "finance"),
    ("check_collected", "اعلام وصول چک", "finance"),
    ("account_settled", "تشکر از تسویه‌شدن حساب", "finance"),
    ("personal_payment_success", "پرداخت موفق درگاه شخصی تعمیرگاه", "finance"),
    ("saas_payment_success", "پرداخت موفق خرید از SaaS", "finance"),
    ("customer_account_payment_link", "ارسال خلاصه حساب مشتری با لینک پرداخت شخصی", "finance"),
    ("delivery_account_summary", "خلاصه حساب هنگام تحویل", "finance"),
    ("debt_reminder", "اعلان بدهی خودکار", "finance"),
    ("account_balance", "اعلان وضعیت معین شخص پس از تراکنش مالی", "finance"),

    ("workshop_information_customer", "ارسال اطلاعات تعمیرگاه به مشتری", "platform"),
    ("subscription_expiring", "نزدیک‌شدن به پایان دوره یا ماژول", "platform"),

    ("courier_handoff_workshop", "تحویل به پیک و حرکت پیک", "courier"),
    ("courier_customer_delivered", "تحویل کالا به مشتری", "courier"),
    ("courier_request_workshop", "درخواست ارسال با پیک برای تعمیرگاه", "courier"),
    ("courier_request_driver", "درخواست ارسال با پیک برای پیک", "courier"),

    ("warranty_expiring", "اعلان پایان گارانتی", "warranty"),
    ("warranty_voided", "اعلان ابطال گارانتی", "warranty"),

    ("ticket_created", "ثبت تیکت پشتیبانی", "support"),
    ("ticket_closed", "بسته‌شدن تیکت پشتیبانی", "support"),
    ("ticket_reply_admin", "پاسخ ادمین به تیکت پشتیبانی", "support"),

    ("auction_status", "اعلان وضعیت مزایده", "market"),
    ("theft_status", "اعلان وضعیت سرقت", "market"),

    ("otp_registration", "کد احراز ثبت‌نام", "security"),
    ("auction_seller_verification", "کد احراز مزایده", "security"),
    ("theft_report_verification", "کد احراز سرقت", "security"),
    ("password_reset_code", "کد فراموشی رمز ورود", "security"),
    ("repair_estimate_verification", "کد احراز استعلام هزینه", "security"),
    ("delivery_proxy_verification", "کد تحویل دستگاه به غیر", "security"),
    ("theft_report_tracking", "لینک پیگیری سرقت پس از ثبت موفق", "security"),
    ("auction_registered", "لینک پیگیری مزایده پس از ثبت موفق", "security"),
    ("online_repair_registered", "لینک پیگیری استعلام هزینه پس از ثبت موفق", "security"),
)

SMS_PATTERN_CODES = frozenset(code for code, _title, _category in SMS_PATTERN_EVENTS)
SMS_PATTERN_CATEGORY_LABELS = dict(SMS_PATTERN_CATEGORIES)
SMS_PATTERN_TITLE_BY_CODE = {code: title for code, title, _category in SMS_PATTERN_EVENTS}
SMS_PATTERN_CATEGORY_BY_CODE = {code: category for code, _title, category in SMS_PATTERN_EVENTS}

# One-time codes, account recovery and security tracking are platform-owned;
# tenants may not disable or alter their delivery policy.
SMS_PLATFORM_CONTROLLED_CODES = frozenset(
    code for code, _title, category in SMS_PATTERN_EVENTS if category == "security"
)


def sms_event_enabled_for_customer(tenant_enabled: bool, customer_state: str = "inherit") -> bool:
    """Resolve only the tenant event switch; customer overrides are legacy."""
    return bool(tenant_enabled)
