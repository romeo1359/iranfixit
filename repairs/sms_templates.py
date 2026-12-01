from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from django.conf import settings

from .sms_catalog import (
    SMS_PATTERN_CODES,
    SMS_PATTERN_TITLE_BY_CODE,
    SMS_PLATFORM_CONTROLLED_CODES,
)


SMS_VARIABLE_LABELS = {
    "site_name": "نام سامانه",
    "workshop_name": "نام تعمیرگاه",
    "repairshop_name": "نام تعمیرگاه",
    "customer_name": "نام مشتری",
    "phone": "شماره موبایل",
    "customer_phone": "شماره تماس مشتری",
    "workshop_phone": "شماره تماس تعمیرگاه",
    "workshop_address": "نشانی تعمیرگاه",
    "contact_phone": "شماره تماس پاسخ‌گو",
    "verification_code": "کد اعتبارسنجی موبایل",
    "reset_code": "کد بازیابی رمز",
    "expires_minutes": "مدت اعتبار کد به دقیقه",
    "repair_code": "شماره پذیرش/قبض",
    "device_count": "تعداد دستگاه‌های پذیرش‌شده",
    "repair_codes": "شماره‌های پیگیری همه دستگاه‌های پذیرش‌شده",
    "device": "نام دستگاه",
    "device_name": "نام دستگاه",
    "device_brand": "برند دستگاه",
    "device_model": "مدل دستگاه",
    "repair_result": "نتیجه تعمیر",
    "repair_result_note": "توضیح نتیجه تعمیر",
    "coordination_reason": "علت هماهنگی",
    "amount_due": "مانده قابل پرداخت",
    "amount": "مبلغ",
    "balance": "مانده حساب",
    "payment_amount": "مبلغ پرداخت‌شده",
    "tracking_code": "کد رهگیری پرداخت",
    "est_code": "کد پیگیری استعلام هزینه تعمیر",
    "payment_date": "تاریخ پرداخت",
    "warranty_code": "کد گارانتی",
    "warranty_end": "تاریخ پایان گارانتی",
    "warranty_duration": "مدت گارانتی",
    "short_link": "مسیر پیگیری تعمیر (/r/کد پذیرش)",
    "payment_link": "لینک پرداخت شخصی تعمیرگاه",
    "online_link": "لینک کامل پیگیری؛ سازگاری نسخه‌های قبل",
    "auction_link": "لینک مزایده",
    "check_number": "شماره چک",
    "check_amount": "مبلغ چک",
    "check_due_date": "تاریخ سررسید چک",
    "check_owner": "نام صاحب چک",
    "check_return_reason": "علت برگشت چک",
    "estimated_customer_cost": "هزینه تقریبی اعلامی به مشتری",
    "reporter_name": "نام گزارش‌دهنده سرقت",
    "imei": "شماره IMEI",
    "theft_tracking_code": "کد پیگیری گزارش سرقت",
    "theft_tracking_link": "لینک پیگیری گزارش سرقت",
    "theft_link": "لینک پیگیری ثبت سرقت",
    "recipient_first_name": "نام مراجعه‌کننده تحویل‌گیرنده",
    "recipient_last_name": "نام خانوادگی مراجعه‌کننده تحویل‌گیرنده",
    "previous_balance": "مانده حساب قبلی مشتری",
    "current_invoice_amount": "مبلغ این قبض",
    "total_account_amount": "جمع حساب قبلی و این قبض",
    "technician_name": "نام تعمیرکار",
    "recipient_name": "نام تحویل‌گیرنده",
    "colleague_name": "نام همکار",
    "courier_name": "نام پیک",
    "courier_phone": "شماره پیک",
    "delivery_amount": "مبلغ هنگام تحویل",
    "current_status": "وضعیت فعلی تعمیر",
    "ticket_code": "کد تیکت",
    "ticket_title": "عنوان تیکت",
    "panel_name": "نام پنل ارسال‌کننده",
    "module_name": "نام ماژول یا پنل",
    "expiry_date": "تاریخ پایان دوره",
    "days_remaining": "روزهای باقی‌مانده",
    "days": "تعداد روز",
    "debt_schedule": "زمان‌بندی یادآوری بدهی",
    "account_status": "وضعیت حساب پس از پرداخت",
    "settlement_date": "تاریخ تسویه حساب",
    "courier_link": "لینک پیگیری پیک",
    "bank_name": "نام بانک مقصد",
    "card_number": "شماره کارت مقصد",
    "account_holder": "نام صاحب حساب",
}
SMS_ALLOWED_VARIABLES = frozenset(SMS_VARIABLE_LABELS)
PERCENT_VARIABLE_RE = re.compile(r"%([A-Za-z][A-Za-z0-9_]{2,39})%")
LEGACY_VARIABLE_RE = re.compile(r"\{([A-Za-z][A-Za-z0-9_]{2,39})\}")
VARIABLE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{2,39}$")
GENERIC_VARIABLE_NAMES = {"aaa", "bbb", "var", "value", "data", "test", "name", "text", "param", "parameter", "x", "y", "z"}


def sms_all_variable_rows() -> list[dict[str, str]]:
    """All selectable variables, with semantic aliases represented once."""
    preferred = {"نام تعمیرگاه": "workshop_name", "نام دستگاه": "device"}
    selected: dict[str, dict[str, str]] = {}
    for name, label in SMS_VARIABLE_LABELS.items():
        key = re.sub(r"[\s‌]+", "", label).casefold()
        row = {"name": name, "label": label}
        current = selected.get(key)
        if current is None or preferred.get(label) == name:
            selected[key] = row
    return list(selected.values())


@contextmanager
def global_sms_template_context():
    """Use one operational tenant schema as the platform pattern library.

    ``SmsTemplate`` is a tenant app, so PostgreSQL does not create its table
    in ``public``.  Platform patterns must consequently be stored in the
    default operational workspace and explicitly read there from every panel.
    SQLite/local tests keep their current connection unchanged.
    """
    if not getattr(settings, "ENABLE_DJANGO_TENANTS", False):
        yield
        return
    from saas.models import Organization
    from saas.services import public_schema_context, tenant_schema_context

    with public_schema_context():
        organization = (
            Organization.objects.filter(is_default=True, status__in=["trial", "active"]).first()
            or Organization.objects.filter(
                organization_type=Organization.TYPE_WORKSHOP,
                status__in=["trial", "active"],
            ).order_by("id").first()
        )
    if not organization or not organization.schema_name:
        yield
        return
    with tenant_schema_context(organization.schema_name):
        yield


DEFAULT_SMS_TEMPLATES = {
    "otp_registration": {
        "title": "ثبت‌نام و اعتبارسنجی موبایل",
        "body": "%verification_code% کد ورود %site_name% است. اعتبار: %expires_minutes% دقیقه.",
        "pattern_variables": "verification_code,site_name,expires_minutes",
    },
    "password_reset_code": {
        "title": "کد فراموشی رمز ورود",
        "body": "کد بازیابی رمز ایران فیکسیت: %verification_code%",
        "pattern_variables": "verification_code",
    },
    "theft_report_verification": {
        "title": "اعتبارسنجی ثبت گزارش سرقت",
        "body": "%verification_code% کد تایید گزارش سرقت در %site_name% است. اعتبار: %expires_minutes% دقیقه.",
        "pattern_variables": "verification_code,site_name,expires_minutes",
    },
    "theft_report_tracking": {
        "title": "لینک پیگیری گزارش سرقت",
        "body": "%reporter_name% عزیز؛ گزارش سرقت IMEI %imei% ثبت شد. کد پیگیری: %theft_tracking_code% %theft_tracking_link%",
        "pattern_variables": "reporter_name,imei,theft_tracking_code,theft_tracking_link",
    },
    "delivery_proxy_verification": {
        "title": "اعتبارسنجی تحویل به مراجعه‌کننده",
        "body": "%verification_code% کد تأیید تحویل قبض %repair_code% به %recipient_first_name% %recipient_last_name% است. این کد را فقط در صورت تأیید تحویل اعلام کنید.",
        "pattern_variables": "verification_code,repair_code,recipient_first_name,recipient_last_name",
    },
    "repair_received": {
        "title": "پذیرش جدید",
        "body": "پذیرش %device_count% دستگاه ثبت شد.\nشماره پذیرش: %repair_code%\nپیگیری: %short_link%",
        "pattern_variables": "device_count,repair_code,short_link",
    },
    "repair_received_multi": {
        "title": "پذیرش چند دستگاه",
        "body": "پذیرش %device_count% دستگاه ثبت شد.\nشماره‌های پیگیری: %repair_codes%",
        "pattern_variables": "device_count,repair_codes",
    },
    "repair_status_changed": {
        "title": "تغییر وضعیت پذیرش",
        "body": "%customer_name% عزیز؛ وضعیت قبض %repair_code% به «%current_status%» تغییر کرد. %short_link%",
        "pattern_variables": "customer_name,repair_code,current_status,short_link",
    },
    "repair_status_changed_with_amount": {
        "title": "تغییر وضعیت پذیرش با مبلغ",
        "body": "%customer_name% عزیز؛ وضعیت قبض %repair_code% به «%current_status%» تغییر کرد. مانده فعلی: %amount_due% تومان. %short_link%",
        "pattern_variables": "customer_name,repair_code,current_status,amount_due,short_link",
    },
    "repair_ready_without_amount": {
        "title": "آماده تحویل بدون مبلغ",
        "body": "%customer_name% عزیز؛ %device% با قبض %repair_code% آماده تحویل است. %short_link%",
        "pattern_variables": "customer_name,device,repair_code,short_link",
    },
    "repair_success_ready": {
        "title": "تعمیر موفق و آماده تحویل",
        "body": "%customer_name% عزیز؛ تعمیر %device% با قبض %repair_code% موفق و آماده تحویل است. مانده: %amount_due% تومان. %short_link%",
        "pattern_variables": "customer_name,device,repair_code,amount_due,short_link",
    },
    "repair_failed_ready": {
        "title": "تعمیر ناموفق و آماده تحویل",
        "body": "%customer_name% عزیز؛ تعمیر %device% با قبض %repair_code% ناموفق و دستگاه آماده تحویل است. %short_link%",
        "pattern_variables": "customer_name,device,repair_code,short_link",
    },
    "repair_failed_auction": {
        "title": "تعمیر ناموفق و شرکت در مزایده",
        "body": "%customer_name% عزیز؛ تعمیر %device% با قبض %repair_code% ناموفق بود. شرکت در مزایده: %auction_link%",
        "pattern_variables": "customer_name,device,repair_code,auction_link",
    },
    "payment_success": {
        "title": "پرداخت موفق",
        "body": "%customer_name% عزیز؛ پرداخت %payment_amount% تومان برای قبض %repair_code% با رهگیری %tracking_code% ثبت شد. %short_link%",
        "pattern_variables": "customer_name,payment_amount,repair_code,tracking_code,short_link",
    },
    "card_transfer_account": {
        "title": "اطلاعات کارت‌به‌کارت تعمیرگاه",
        "body": "%customer_name% عزیز؛ اطلاعات پرداخت قبض %repair_code%: %bank_name%، شماره کارت %card_number%، صاحب حساب %account_holder%. مانده فعلی: %amount_due% تومان.",
        "pattern_variables": "customer_name,repair_code,bank_name,card_number,account_holder,amount_due",
    },
    "personal_payment_success": {
        "title": "پرداخت موفق لینک شخصی",
        "body": "%customer_name% عزیز؛ پرداخت %payment_amount% تومان با رهگیری %tracking_code% ثبت شد. %account_status% مانده جدید: %amount_due% تومان.",
        "pattern_variables": "customer_name,payment_amount,tracking_code,account_status,amount_due",
    },
    "account_settled": {
        "title": "تشکر بابت تسویه حساب",
        "body": "%customer_name% عزیز؛ از تسویه کامل حساب قبض %repair_code% در %settlement_date% سپاسگزاریم. %workshop_name%",
        "pattern_variables": "customer_name,repair_code,settlement_date,workshop_name",
    },
    "check_due": {
        "title": "سررسید چک",
        "body": "چک %check_number% به مبلغ %check_amount% تومان در %check_due_date% سررسید می‌شود. صاحب چک: %check_owner%.",
        "pattern_variables": "check_number,check_amount,check_due_date,check_owner",
    },
    "check_returned": {
        "title": "اطلاع چک برگشتی",
        "body": "چک %check_number% به مبلغ %check_amount% تومان برگشت خورد. علت: %check_return_reason%. تماس: %workshop_name%.",
        "pattern_variables": "check_number,check_amount,check_return_reason,workshop_name",
    },
    "ready_customer": {
        "title": "یادآوری آماده تحویل دستگاه",
        "body": "%customer_name% عزیز؛ دستگاه شما با قبض %repair_code% آماده تحویل است. مانده: %amount_due% تومان. %short_link%",
        "pattern_variables": "customer_name,repair_code,amount_due,short_link",
    },
    "waiting_part_customer": {
        "title": "منتظر قطعه",
        "body": "تعمیر دستگاه شما نیاز به تأمین قطعه دارد.\nپیگیری: %short_link%",
        "pattern_variables": "short_link",
    },
    "delivered_warranty": {
        "title": "تحویل و گارانتی",
        "body": "%customer_name% عزیز؛ قبض %repair_code% تحویل شد. گارانتی %warranty_code% تا %warranty_end%. %short_link%",
        "pattern_variables": "customer_name,repair_code,warranty_code,warranty_end,short_link",
    },
    "delivery_account_summary": {
        "title": "خلاصه حساب هنگام تحویل",
        "body": "%customer_name% عزیز؛ حساب قبلی: %previous_balance% تومان، مبلغ قبض %repair_code%: %current_invoice_amount% تومان، جمع: %total_account_amount% تومان. %short_link%",
        "pattern_variables": "customer_name,previous_balance,repair_code,current_invoice_amount,total_account_amount,short_link",
    },
    "customer_survey_invite": {
        "title": "دعوت به نظرسنجی پس از تحویل",
        "body": "تجربه شما برای ایران فیکسیت مهم است. لطفاً امتیاز خود به این تعمیرگاه را ثبت کنید.\n%short_link%",
        "pattern_variables": "short_link",
    },
    "warranty_expiring": {
        "title": "یادآوری پایان گارانتی",
        "body": "%customer_name% عزیز؛ گارانتی %warranty_code% برای قبض %repair_code% در %warranty_end% پایان می‌یابد.",
        "pattern_variables": "customer_name,warranty_code,repair_code,warranty_end",
    },
    "warranty_renewed": {
        "title": "تمدید گارانتی",
        "body": "%customer_name% عزیز؛ گارانتی %warranty_code% برای قبض %repair_code% تا %warranty_end% تمدید شد.",
        "pattern_variables": "customer_name,warranty_code,repair_code,warranty_end",
    },
    "warranty_claim_registered": {
        "title": "ثبت مراجعه گارانتی",
        "body": "%customer_name% عزیز؛ مراجعه گارانتی %warranty_code% برای قبض %repair_code% ثبت شد. نتیجه بررسی از همین مسیر اطلاع‌رسانی می‌شود.",
        "pattern_variables": "customer_name,warranty_code,repair_code",
    },
    "warranty_voided": {
        "title": "ابطال گارانتی",
        "body": "%customer_name% عزیز؛ گارانتی %warranty_code% مربوط به قبض %repair_code% باطل شد. برای جزئیات با %workshop_name% تماس بگیرید.",
        "pattern_variables": "customer_name,warranty_code,repair_code,workshop_name",
    },
    "debt_reminder": {
        "title": "اعلان بدهی خودکار",
        "body": "%customer_name% عزیز؛ مانده بدهی شما %amount_due% تومان است. زمان یادآوری: %debt_schedule%. %workshop_name%",
        "pattern_variables": "customer_name,amount_due,debt_schedule,workshop_name",
    },
    "ticket_created": {
        "title": "ثبت تیکت پشتیبانی",
        "body": "تیکت جدید %ticket_code% از %panel_name% ثبت شد: %ticket_title%",
        "pattern_variables": "ticket_code,panel_name,ticket_title",
    },
    "ticket_reply": {
        "title": "پاسخ تیکت پشتیبانی",
        "body": "پاسخ جدید برای تیکت %ticket_code% با عنوان %ticket_title% ثبت شد.",
        "pattern_variables": "ticket_code,ticket_title",
    },
    "ticket_closed": {
        "title": "بسته‌شدن تیکت پشتیبانی",
        "body": "تیکت %ticket_code% با عنوان %ticket_title% بسته یا حل شد.",
        "pattern_variables": "ticket_code,ticket_title",
    },
    "repair_no_action_ready": {
        "title": "بدون اقدام و آماده تحویل",
        "body": "دستگاه شما بدون اقدام آماده تحویل است.\nپیگیری: %short_link%",
        "pattern_variables": "short_link",
    },
    "repair_coordination": {
        "title": "هماهنگی با مشتری برای تعمیر",
        "body": "برای ادامه تعمیر نیاز به هماهنگی با شماست.\nعلت: %coordination_reason%\nپیگیری: %short_link%",
        "pattern_variables": "coordination_reason,short_link",
    },
    "online_repair_verification": {
        "title": "اعتبارسنجی تعمیرات آنلاین",
        "body": "%verification_code% کد تایید درخواست تعمیر آنلاین در %site_name% است. اعتبار: %expires_minutes% دقیقه.",
        "pattern_variables": "verification_code,site_name,expires_minutes",
    },
    "theft_report_registered": {
        "title": "ثبت گزارش سرقت",
        "body": "%reporter_name% عزیز؛ گزارش سرقت IMEI %imei% در %site_name% ثبت شد. %theft_tracking_link%",
        "pattern_variables": "reporter_name,imei,site_name,theft_tracking_link",
    },
    "delivery_customer_with_amount": {
        "title": "تحویل به مشتری با مبلغ",
        "body": "%customer_name% عزیز؛ دستگاه قبض %repair_code% تحویل شد. مبلغ این قبض: %delivery_amount% تومان. %short_link%",
        "pattern_variables": "customer_name,repair_code,delivery_amount,short_link",
    },
    "delivery_customer_without_amount": {
        "title": "تحویل به مشتری بدون مبلغ",
        "body": "%customer_name% عزیز؛ دستگاه قبض %repair_code% تحویل شد. %short_link%",
        "pattern_variables": "customer_name,repair_code,short_link",
    },
    "delivery_colleague_with_amount": {
        "title": "تحویل به همکار با قیمت",
        "body": "%colleague_name% عزیز؛ قبض %repair_code% به مبلغ %delivery_amount% تومان تحویل شد. %short_link%",
        "pattern_variables": "colleague_name,repair_code,delivery_amount,short_link",
    },
    "courier_request": {
        "title": "درخواست پیک",
        "body": "درخواست پیک برای قبض %repair_code% ثبت شد. مشتری: %customer_name%. %short_link%",
        "pattern_variables": "repair_code,customer_name,short_link",
    },
    "courier_handoff_workshop": {
        "title": "تحویل دستگاه از تعمیرگاه به پیک",
        "body": "%customer_name% عزیز؛ دستگاه قبض %repair_code% به پیک %courier_name% تحویل شد. تماس پیک: %courier_phone%.",
        "pattern_variables": "customer_name,repair_code,courier_name,courier_phone",
    },
    "courier_pickup_customer": {
        "title": "تحویل دستگاه مشتری به پیک",
        "body": "%customer_name% عزیز؛ پیک %courier_name% برای دریافت دستگاه هماهنگ شده است. تماس: %courier_phone%.",
        "pattern_variables": "customer_name,courier_name,courier_phone",
    },
    "subscription_expiring": {
        "title": "نزدیک‌شدن پایان دوره پنل یا ماژول",
        "body": "اشتراک %module_name% شما تا %days_remaining% روز دیگر فعال است. تمدید: iranfixit.ir",
        "pattern_variables": "module_name,days_remaining",
    },
    "custom": {"title": "متن دستی", "body": "", "pattern_variables": ""},
    # Customer-approved messaging catalogue. These codes are also available
    # for manual/pattern configuration when a deployment does not yet have the
    # corresponding automated workflow.
    "signup_completed": {"title": "ثبت‌نام", "body": "ثبت‌نام شما در ایران فیکسیت با موفقیت انجام شد.\niranfixit.ir", "pattern_variables": ""},
    "verification_code_general": {"title": "کد اعتبارسنجی", "body": "کد تأیید ایران فیکسیت: %verification_code%", "pattern_variables": "verification_code"},
    "device_registration_verification": {"title": "کد اعتبارسنجی ثبت گوشی", "body": "کد تأیید ثبت گوشی شما در ایران فیکسیت: %verification_code%", "pattern_variables": "verification_code"},
    "repair_estimate_verification": {"title": "کد اعتبارسنجی استعلام هزینه تعمیر", "body": "کد تأیید استعلام هزینه تعمیر در ایران فیکسیت: %verification_code%", "pattern_variables": "verification_code"},
    "outsource_invite": {"title": "دعوت همکار واسپاری", "body": "تعمیرگاه %repairshop_name% درخواست همکاری واسپاری برای شما ارسال کرد.\niranfixit.ir", "pattern_variables": "repairshop_name"},
    "repair_success_customer_with_amount": {"title": "تعمیر موفق با مبلغ — مشتری", "body": "تعمیر دستگاه با موفقیت انجام شد. مبلغ: %amount% تومان\nپیگیری: %short_link%", "pattern_variables": "amount,short_link"},
    "repair_success_colleague_with_amount": {"title": "تعمیر موفق با مبلغ — همکار", "body": "تعمیر دستگاه با موفقیت انجام شد. مبلغ: %amount% تومان\nپیگیری: %short_link%", "pattern_variables": "amount,short_link"},
    "repair_success_customer_without_amount": {"title": "تعمیر موفق بدون مبلغ — مشتری", "body": "تعمیر دستگاه با موفقیت انجام شد.\nپیگیری: %short_link%", "pattern_variables": "short_link"},
    "repair_success_colleague_without_amount": {"title": "تعمیر موفق بدون مبلغ — همکار", "body": "تعمیر دستگاه با موفقیت انجام شد و مبلغی ندارد.\nپیگیری: %short_link%", "pattern_variables": "short_link"},
    "repair_failed_customer": {"title": "تعمیر ناموفق", "body": "تعمیر دستگاه انجام نشد و پذیرش در وضعیت تعمیر ناموفق قرار گرفت.\nپیگیری: iranfixit.ir/r/%repair_code%", "pattern_variables": "repair_code"},
    "outsource_referred": {"title": "واسپاری به همکار", "body": "دستگاه %device_name% از تعمیرگاه جهت واسپاری به شما ارجاع شد.\nپیگیری: %short_link%", "pattern_variables": "device_name,short_link"},
    "repair_warranty": {"title": "گارانتی", "body": "تعمیر دستگاه شما دارای %warranty_duration% گارانتی است.\nپیگیری: iranfixit.ir/r/%repair_code%", "pattern_variables": "warranty_duration,repair_code"},
    "account_credit_expiring": {"title": "یادآوری پایان اعتبار", "body": "اعتبار حساب ایران فیکسیت شما رو به پایان است.\niranfixit.ir", "pattern_variables": ""},
    "auction_registered": {"title": "لینک پیگیری ثبت مزایده", "body": "مزایده با موفقیت ثبت شد.\nپیگیری: %auction_link%", "pattern_variables": "auction_link"},
    "account_summary_received": {"title": "خلاصه حساب پس از دریافت مبلغ", "body": "مبلغ %amount% تومان دریافت شد. مانده حساب شما با تعمیرگاه %repairshop_name%: %balance% تومان\nایران فیکسیت", "pattern_variables": "amount,repairshop_name,balance"},
    "account_summary_paid": {"title": "خلاصه حساب پس از پرداخت مبلغ", "body": "مبلغ %amount% تومان پرداخت شد. مانده حساب شما با تعمیرگاه %repairshop_name%: %balance% تومان\nایران فیکسیت", "pattern_variables": "amount,repairshop_name,balance"},
    "account_balance": {"title": "اعلام مبلغ مانده حساب", "body": "مانده حساب شما با تعمیرگاه %repairshop_name%: %balance% تومان\nایران فیکسیت", "pattern_variables": "repairshop_name,balance"},
    "courier_request_customer": {"title": "درخواست سرویس پیک از مشتری", "body": "درخواست پیک شما ثبت شد.\nپیگیری: %courier_link%", "pattern_variables": "courier_link"},
    "courier_request_workshop": {"title": "درخواست سرویس پیک از تعمیرگاه", "body": "درخواست سرویس پیک برای شما ثبت شد.\nپیگیری: %courier_link%", "pattern_variables": "courier_link"},
    "courier_goods_received": {"title": "دریافت کالا توسط پیک", "body": "کالا توسط پیک دریافت شد.\nپیگیری: %courier_link%", "pattern_variables": "courier_link"},
    "courier_customer_delivered": {"title": "تحویل کالا به مشتری", "body": "%customer_name% عزیز؛ کالا با موفقیت تحویل شما شد. پیگیری: %short_link%", "pattern_variables": "customer_name,short_link"},
    "courier_request_cancelled": {"title": "لغو درخواست سرویس پیک", "body": "درخواست سرویس پیک شما لغو شد.\nپیگیری: %courier_link%", "pattern_variables": "courier_link"},
    "check_due_week": {"title": "اعلام سررسید چک یک هفته قبل", "body": "یادآوری: چک %check_number% به مبلغ %check_amount% تومان، یک هفته دیگر در %check_due_date% سررسید می‌شود.", "pattern_variables": "check_number,check_amount,check_due_date"},
    "check_collected": {"title": "اعلام وصول چک", "body": "چک %check_number% به مبلغ %check_amount% تومان از %check_owner% وصول شد.", "pattern_variables": "check_number,check_amount,check_owner"},
    "saas_payment_success": {"title": "پرداخت موفق خرید از SaaS", "body": "%customer_name% عزیز؛ پرداخت %payment_amount% تومان بابت %module_name% با موفقیت ثبت شد. کد پیگیری: %tracking_code%.", "pattern_variables": "customer_name,payment_amount,module_name,tracking_code"},
    "customer_account_payment_link": {"title": "خلاصه حساب مشتری همراه لینک پرداخت", "body": "%customer_name% عزیز؛ مانده حساب شما %amount_due% تومان است. پرداخت آنلاین: %payment_link%", "pattern_variables": "customer_name,amount_due,payment_link"},
    "workshop_information_customer": {"title": "اطلاعات تعمیرگاه برای مشتری", "body": "%customer_name% عزیز؛ تعمیرگاه %workshop_name%، نشانی: %workshop_address%، تماس: %workshop_phone%.", "pattern_variables": "customer_name,workshop_name,workshop_address,workshop_phone"},
    "courier_request_driver": {"title": "درخواست ارسال با پیک برای پیک", "body": "درخواست جدید ارسال کالا از %workshop_name% ثبت شد. کد پیگیری: %repair_code%، نشانی: %workshop_address%، تماس: %workshop_phone%.", "pattern_variables": "workshop_name,repair_code,workshop_address,workshop_phone"},
    "delivery_colleague_without_amount": {"title": "تحویل گوشی به همکار بدون مبلغ دریافتی", "body": "%colleague_name% عزیز؛ دستگاه با قبض %repair_code% بدون دریافت مبلغ تحویل شد. %short_link%", "pattern_variables": "colleague_name,repair_code,short_link"},
    "auction_status": {"title": "اعلان وضعیت مزایده", "body": "%customer_name% عزیز؛ وضعیت مزایده دستگاه شما: %current_status%. پیگیری: %auction_link%", "pattern_variables": "customer_name,current_status,auction_link"},
    "theft_status": {"title": "اعلان وضعیت سرقت", "body": "%reporter_name% عزیز؛ وضعیت گزارش سرقت IMEI %imei%: %current_status%. پیگیری: %theft_tracking_link%", "pattern_variables": "reporter_name,imei,current_status,theft_tracking_link"},
    "auction_seller_verification": {"title": "کد احراز مزایده", "body": "کد تأیید شرکت در مزایده ایران فیکسیت: %verification_code%", "pattern_variables": "verification_code"},
    "online_repair_registered": {"title": "کد و لینک پیگیری استعلام هزینه", "body": "درخواست ثبت شد. پیگیری: iranfixit.ir/er/%est_code%", "pattern_variables": "est_code"},
    "ticket_reply_admin": {"title": "پاسخ ادمین به تیکت پشتیبانی", "body": "پاسخ جدیدی برای تیکت %ticket_code% با عنوان %ticket_title% ثبت شد.", "pattern_variables": "ticket_code,ticket_title"},
}


def default_sms_templates() -> dict[str, dict[str, str]]:
    return {
        code: {**dict(DEFAULT_SMS_TEMPLATES[code]), "title": SMS_PATTERN_TITLE_BY_CODE.get(code, DEFAULT_SMS_TEMPLATES[code]["title"]),
               "control_policy": "platform" if code in SMS_PLATFORM_CONTROLLED_CODES else "tenant"}
        for code in SMS_PATTERN_CODES
        if code in DEFAULT_SMS_TEMPLATES
    }


SMS_QUICK_VARIABLE_CANDIDATES_BY_CODE = {
    # Repair lifecycle. Suggestions include useful fields not present in the
    # starter text so an administrator can add them without inventing tokens.
    "repair_received": ("device_count", "repair_code", "short_link"),
    "repair_received_multi": ("device_count", "repair_codes"),
    "repair_failed_ready": ("customer_name", "repair_code", "device", "device_brand", "device_model", "repair_result_note", "amount_due", "warranty_duration", "short_link"),
    "repair_coordination": ("customer_name", "repair_code", "device", "coordination_reason", "workshop_phone", "short_link"),
    "waiting_part_customer": ("customer_name", "repair_code", "device", "device_model", "short_link"),
    "repair_no_action_ready": ("customer_name", "repair_code", "device", "repair_result_note", "amount_due", "short_link"),
    "repair_success_colleague_with_amount": ("colleague_name", "repair_code", "device", "amount", "amount_due", "short_link", "warranty_duration"),
    "repair_success_colleague_without_amount": ("colleague_name", "repair_code", "device", "short_link", "warranty_duration"),
    "repair_success_customer_with_amount": ("customer_name", "repair_code", "device", "amount", "amount_due", "short_link", "warranty_duration"),
    "repair_success_customer_without_amount": ("customer_name", "repair_code", "device", "short_link", "warranty_duration"),
    "card_transfer_account": ("customer_name", "repair_code", "device", "amount_due", "estimated_customer_cost", "bank_name", "card_number", "account_holder", "payment_link"),
    "outsource_referred": ("colleague_name", "device_name", "device_brand", "device_model", "repair_code", "short_link"),
    "delivery_customer_with_amount": ("customer_name", "recipient_name", "recipient_first_name", "recipient_last_name", "repair_code", "device", "delivery_amount", "amount_due", "short_link"),
    "delivery_customer_without_amount": ("customer_name", "recipient_name", "repair_code", "device", "short_link"),
    "delivery_colleague_with_amount": ("colleague_name", "recipient_name", "repair_code", "device", "delivery_amount", "amount_due", "short_link"),
    "delivery_colleague_without_amount": ("colleague_name", "recipient_name", "repair_code", "device", "short_link"),
    "customer_survey_invite": ("customer_name", "workshop_name", "short_link", "repair_code"),
    "repair_failed_auction": ("customer_name", "repair_code", "device", "auction_link", "short_link"),
    # Finance and personal-account notifications.
    "check_due_week": ("check_owner", "check_number", "check_amount", "check_due_date", "days", "repairshop_name"),
    "check_returned": ("check_owner", "check_number", "check_amount", "check_return_reason", "repairshop_name"),
    "check_collected": ("check_owner", "check_number", "check_amount", "payment_date", "repairshop_name"),
    "account_settled": ("customer_name", "repairshop_name", "amount", "balance", "settlement_date"),
    "personal_payment_success": ("customer_name", "repairshop_name", "amount", "payment_amount", "tracking_code", "payment_date", "account_status"),
    "saas_payment_success": ("customer_name", "site_name", "panel_name", "module_name", "amount", "payment_amount", "tracking_code", "payment_date"),
    "customer_account_payment_link": ("customer_name", "repairshop_name", "amount_due", "balance", "payment_link", "short_link"),
    "debt_reminder": ("customer_name", "repairshop_name", "amount", "balance", "days", "debt_schedule", "workshop_name"),
    "account_balance": ("customer_name", "repairshop_name", "amount", "balance", "account_status", "payment_link"),
    # Platform, delivery, warranty, support and public-service events.
    "workshop_information_customer": ("customer_name", "workshop_name", "workshop_address", "workshop_phone", "contact_phone", "short_link"),
    "subscription_expiring": ("site_name", "panel_name", "module_name", "expiry_date", "days_remaining", "short_link"),
    "courier_handoff_workshop": ("customer_name", "repair_code", "device", "courier_name", "courier_phone", "courier_link", "workshop_address"),
    "courier_customer_delivered": ("customer_name", "repair_code", "device", "courier_name", "courier_link", "short_link"),
    "courier_request_workshop": ("customer_name", "repair_code", "device", "courier_name", "courier_phone", "courier_link"),
    "courier_request_driver": ("customer_name", "repair_code", "device", "workshop_name", "workshop_phone", "courier_link"),
    "warranty_expiring": ("customer_name", "repair_code", "device", "warranty_code", "warranty_end", "warranty_duration", "days_remaining", "short_link"),
    "warranty_voided": ("customer_name", "repair_code", "device", "warranty_code", "warranty_end", "repair_result_note", "short_link"),
    "ticket_created": ("ticket_code", "ticket_title", "panel_name", "site_name"),
    "ticket_closed": ("ticket_code", "ticket_title", "panel_name", "site_name"),
    "ticket_reply_admin": ("ticket_code", "ticket_title", "panel_name", "site_name"),
    "auction_status": ("customer_name", "device", "imei", "current_status", "auction_link"),
    "theft_status": ("reporter_name", "phone", "imei", "current_status", "theft_tracking_code", "theft_tracking_link"),
    # Authentication and security links.
    "otp_registration": ("verification_code", "site_name", "expires_minutes", "phone"),
    "auction_seller_verification": ("verification_code", "site_name", "expires_minutes", "phone"),
    "theft_report_verification": ("verification_code", "site_name", "expires_minutes", "phone"),
    "password_reset_code": ("reset_code", "site_name", "expires_minutes", "phone"),
    "repair_estimate_verification": ("verification_code", "site_name", "expires_minutes", "phone"),
    "theft_report_tracking": ("reporter_name", "phone", "imei", "theft_tracking_code", "theft_tracking_link", "theft_link"),
    "auction_registered": ("customer_name", "phone", "device", "auction_link"),
    "online_repair_registered": ("customer_name", "phone", "device", "est_code", "online_link", "short_link"),
}


def sms_quick_variables_by_code() -> dict[str, list[dict[str, str]]]:
    """Return all useful event-specific suggestions, including unused tokens.

    Starter-body variables are listed first; curated alternatives follow. The
    UI label is the deduplication key, so legacy aliases do not appear twice.
    """
    rows: dict[str, list[dict[str, str]]] = {}
    for code, template in default_sms_templates().items():
        selected: list[dict[str, str]] = []
        seen_labels: set[str] = set()
        names = sms_pattern_variable_order(template["body"])
        names.extend(SMS_QUICK_VARIABLE_CANDIDATES_BY_CODE.get(code, ()))
        for name in names:
            if name not in SMS_ALLOWED_VARIABLES:
                continue
            label = SMS_VARIABLE_LABELS.get(name, name)
            normalized_label = re.sub(r"[\s‌]+", "", label).casefold()
            if normalized_label in seen_labels:
                continue
            seen_labels.add(normalized_label)
            selected.append({"name": name, "label": label})
        rows[code] = selected
    return rows


def sms_pattern_variable_order(body: str) -> list[str]:
    ordered: list[str] = []
    for name in PERCENT_VARIABLE_RE.findall(body or ""):
        if name not in ordered:
            ordered.append(name)
    return ordered


def sms_template_variables(body: str) -> set[str]:
    return set(PERCENT_VARIABLE_RE.findall(body or "")) | set(LEGACY_VARIABLE_RE.findall(body or ""))


def _validate_variable_name(name: str) -> tuple[bool, str]:
    if not VARIABLE_NAME_RE.fullmatch(name or ""):
        return False, f"نام متغیر «{name}» باید فقط با حروف انگلیسی آغاز شود و فقط شامل حروف انگلیسی، عدد و زیرخط باشد."
    if name.lower() in GENERIC_VARIABLE_NAMES:
        return False, f"نام متغیر «{name}» قابل‌فهم نیست؛ نامی بیانگر مقدار مانند repair_code انتخاب کنید."
    return True, ""


def validate_sms_template_payload(body: str, send_mode: str = "text", pattern_code: str = "", pattern_variables: str = "") -> tuple[bool, str]:
    body = body or ""
    if body.count("%") % 2:
        return False, "علامت‌های درصد پترن جفت نیستند؛ هر متغیر باید به شکل %variable% کامل شود."
    raw_percent_names = re.findall(r"%([^%]*)%", body)
    for raw_name in raw_percent_names:
        valid, error = _validate_variable_name(raw_name)
        if not valid:
            return valid, error
    percent_names = sms_pattern_variable_order(body)
    all_names = sms_template_variables(body)
    unknown = sorted(all_names - SMS_ALLOWED_VARIABLES)
    if unknown:
        return False, "متغیر ناشناخته: " + "، ".join(unknown)
    for name in percent_names:
        valid, error = _validate_variable_name(name)
        if not valid:
            return valid, error
    manual_order = [item.strip() for item in (pattern_variables or "").split(",") if item.strip()]
    for name in manual_order:
        valid, error = _validate_variable_name(name)
        if not valid:
            return valid, error
        if name not in SMS_ALLOWED_VARIABLES:
            return False, f"متغیر پترن ناشناخته: {name}"
    if send_mode == "pattern":
        if not (pattern_code or "").strip():
            return False, "برای ارسال پترن، کد پترن/Body ID الزامی است."
        if LEGACY_VARIABLE_RE.search(body):
            return False, "در پترن خدماتی متغیرها باید دقیقاً به شکل %variable% نوشته شوند؛ آکولاد مجاز نیست."
        if not percent_names:
            return False, "پترن باید حداقل یک متغیر به شکل %variable% داشته باشد."
        if manual_order and manual_order != percent_names:
            return False, "ترتیب متغیرها با ترتیب ظاهرشدن آن‌ها در متن پترن یکسان نیست."
    return True, ""


def upsert_global_sms_template(code: str, values: dict[str, Any]):
    """Create/update a platform template without tenant auto-assignment signals.

    QuerySet.update and bulk_create deliberately bypass TenantOwnedModel's
    pre_save organization injection. This prevents collisions such as
    (organization_id=1, code=debt_reminder) while editing global patterns.
    """
    from django.db import IntegrityError, transaction
    from .models import SmsTemplate

    send_automatically_provided = "send_automatically" in values
    payload = {
        "title": values.get("title") or code,
        "body": values.get("body") or "",
        "send_mode": values.get("send_mode") or "text",
        "pattern_code": values.get("pattern_code") or "",
        "pattern_variables": values.get("pattern_variables") or "",
        "is_active": bool(values.get("is_active", True)),
        "send_automatically": bool(values.get("send_automatically", False)),
        "control_policy": values.get("control_policy") if values.get("control_policy") in {"tenant", "platform"} else "tenant",
    }
    with global_sms_template_context():
        with transaction.atomic():
            template = SmsTemplate.all_objects.select_for_update().filter(organization__isnull=True, code=code).order_by("id").first()
            if template:
                # Some editors intentionally do not expose the legacy global
                # auto-send flag. Omission must preserve its stored value instead
                # of silently switching an event off while editing its text.
                if not send_automatically_provided:
                    payload["send_automatically"] = template.send_automatically
                SmsTemplate.all_objects.filter(pk=template.pk).update(organization=None, **payload)
                template.refresh_from_db()
                return template, False
            try:
                SmsTemplate.all_objects.bulk_create([SmsTemplate(organization=None, code=code, **payload)])
            except IntegrityError:
                template = SmsTemplate.all_objects.filter(organization__isnull=True, code=code).order_by("id").first()
                if not template:
                    raise
                SmsTemplate.all_objects.filter(pk=template.pk).update(organization=None, **payload)
                template.refresh_from_db()
                return template, False
            return SmsTemplate.all_objects.get(organization__isnull=True, code=code), True


def sms_template_for_code(code: str, defaults: dict[str, str] | None = None):
    defaults = defaults or DEFAULT_SMS_TEMPLATES.get(code, {"title": code, "body": "", "pattern_variables": ""})
    template_values = dict(defaults)
    template_values.setdefault("is_active", True)
    return upsert_global_sms_template(code, template_values)


LEGACY_REPAIR_RECEIVED_TEMPLATE = "پذیرش گوشی شما در تعمیرگاه %repairshop_name% ثبت شد.\nپیگیری: %short_link%"


def _should_upgrade_legacy_repair_received(body: str) -> bool:
    """Upgrade only the exact built-in legacy text; preserve all admin edits."""
    return body == LEGACY_REPAIR_RECEIVED_TEMPLATE


def ensure_default_sms_templates() -> None:
    from .models import SmsTemplate

    with global_sms_template_context():
        # Upgrade only the untouched built-in acceptance SMS. A customized
        # superadmin template is deliberately preserved.
        acceptance_template = SmsTemplate.all_objects.filter(
            organization__isnull=True,
            code="repair_received",
        ).first()
        if acceptance_template and _should_upgrade_legacy_repair_received(acceptance_template.body):
            SmsTemplate.all_objects.filter(pk=acceptance_template.pk).update(
                body=DEFAULT_SMS_TEMPLATES["repair_received"]["body"],
                pattern_variables=DEFAULT_SMS_TEMPLATES["repair_received"]["pattern_variables"],
            )
        existing_codes = set(
            SmsTemplate.all_objects.filter(organization__isnull=True).values_list("code", flat=True)
        )
        # These codes include authentication and security tracking. Preserve
        # their configured text/Body IDs, but never let a stale row become
        # tenant-controlled or disabled by an older deployment's defaults.
        SmsTemplate.all_objects.filter(
            organization__isnull=True,
            code__in=SMS_PLATFORM_CONTROLLED_CODES,
        ).exclude(control_policy="platform", is_active=True).update(
            control_policy="platform", is_active=True,
        )
        for code, data in default_sms_templates().items():
            if code not in existing_codes:
                upsert_global_sms_template(code, {**data, "is_active": True})
            else:
                # Event labels are part of the fixed catalogue; only message
                # body, provider code, mode and activation remain editable.
                SmsTemplate.all_objects.filter(
                    organization__isnull=True, code=code,
                ).exclude(title=data["title"]).update(title=data["title"])


def sms_event_is_enabled_for_recipient(organization, code: str, *, customer=None, phone: str = "") -> bool:
    """Resolve event-wide delivery policy; recipient-specific overrides are legacy."""
    from .models import SmsScenarioPreference, SmsTemplate

    with global_sms_template_context():
        template = SmsTemplate.all_objects.filter(
            organization__isnull=True, code=code,
        ).first()
    if not template or not template.is_active:
        return False
    if template.control_policy == "platform":
        return True
    tenant_preference = SmsScenarioPreference.all_objects.filter(
        organization=organization, scenario_code=code,
    ).first() if organization else None
    tenant_enabled = tenant_preference.is_enabled if tenant_preference else template.send_automatically
    from .sms_catalog import sms_event_enabled_for_customer
    return sms_event_enabled_for_customer(tenant_enabled)


def _render_tokens(body: str, context: dict[str, Any]) -> str:
    safe = {key: str(context.get(key, "") or "") for key in SMS_ALLOWED_VARIABLES}
    rendered = PERCENT_VARIABLE_RE.sub(lambda match: safe.get(match.group(1), ""), body or "")
    rendered = LEGACY_VARIABLE_RE.sub(lambda match: safe.get(match.group(1), ""), rendered)
    return rendered


def render_sms_body(template, context: dict[str, Any]) -> str:
    valid, error = validate_sms_template_payload(template.body, template.send_mode, template.pattern_code, template.pattern_variables)
    if not valid:
        raise ValueError(error)
    return _render_tokens(template.body or "", context)


@dataclass(frozen=True)
class RenderedSms:
    body: str
    pattern_code: str = ""
    pattern_params: dict[str, str] | None = None


def render_configured_sms(code: str, context: dict[str, Any], *, fallback_body: str) -> RenderedSms:
    from .models import SmsTemplate

    with global_sms_template_context():
        template = SmsTemplate.all_objects.filter(organization__isnull=True, code=code, is_active=True).order_by("id").first()
    if not template:
        return RenderedSms(_render_tokens(fallback_body, context))
    body = render_sms_body(template, context)
    ordered = sms_pattern_variable_order(template.body) if template.send_mode == "pattern" else []
    params = {name: str(context.get(name, "") or "") for name in ordered}
    return RenderedSms(
        body=body,
        pattern_code=template.pattern_code if template.send_mode == "pattern" else "",
        pattern_params=params if template.send_mode == "pattern" else {},
    )
