"""Legacy database inspection and migration views.

Generated from the former monolithic ``repairs.views`` module.
"""

from .view_support import *

MANUAL_MIGRATION_NOTE = "مهاجرت دستی به ایران فیکسیت"

def _append_migration_note(current_note, extra=""):
    parts = [part.strip() for part in [current_note, MANUAL_MIGRATION_NOTE, extra] if part and part.strip()]
    seen = []
    for part in parts:
        if part not in seen:
            seen.append(part)
    return "\n".join(seen)

def _selected_customer(customer_id):
    if not customer_id:
        return None
    return Customer.objects.filter(pk=customer_id).first()

def _migration_redirect():
    return redirect("repairs:migration")

MIGRATION_TARGET_FIELDS = {
    "customers": [
        ("name", "نام و نام خانوادگی"), ("phone", "شماره موبایل"),
        ("national_id", "کد ملی"), ("shop_name", "نام فروشگاه"),
        ("address", "آدرس"), ("postal_code", "کد پستی"),
    ],
    "devices": [
        ("customer_phone", "موبایل مشتری برای اتصال"), ("brand", "برند"),
        ("model", "مدل"), ("technical_model", "مدل فنی"),
        ("marketing_name", "نام تجاری"), ("imei", "IMEI"),
    ],
    "repairs": [
        ("customer_phone", "موبایل مشتری"), ("legacy_code", "کد قبض قدیمی"),
        ("brand", "برند دستگاه"), ("model", "مدل دستگاه"),
        ("imei", "IMEI"), ("problem", "شرح خرابی"),
        ("status", "وضعیت"), ("created_at", "تاریخ پذیرش"),
        ("total_cost", "مبلغ کل"), ("paid_amount", "مبلغ پرداخت‌شده"),
    ],
    "transactions": [
        ("party_name", "نام طرف حساب"), ("party_phone", "موبایل طرف حساب"),
        ("kind", "نوع تراکنش"), ("amount", "مبلغ"),
        ("method", "روش پرداخت"), ("description", "شرح"),
        ("document_date", "تاریخ سند"),
    ],
}

LEGACY_CAKEPHP_TABLES = [
    ("customers", "لیست مشتریان", "customers.Customer", "قوی"),
    ("mobiles", "لیست گوشی‌ها بر اساس IMEI و برند/مدل استفاده‌شده در پذیرش", "devices.Device", "قوی"),
    ("receptions", "پذیرش‌ها", "repairs.Repair", "قوی"),
    ("receptionlogs", "وضعیت تعمیر هر پذیرش", "Repair.status / Repair.repair_result", "قوی"),
    ("faults", "لیست مشکلات گوشی", "RepairIssueCost.title", "قوی"),
    ("receptions_faults", "خرابی‌های هر پذیرش", "RepairIssueCost صفر یا عنوان عیب", "متوسط"),
    ("receptionfactors", "فاکتورهای هر پذیرش شامل هزینه قطعه، اجرت و سهم فروشگاه", "RepairIssueCost", "قوی"),
    ("deliveries", "تحویل پذیرش و مبلغ نهایی", "billing.Invoice", "قوی"),
    ("customerfinancials", "تراکنش‌های مالی پذیرش مشتریان", "billing.FinancialTransaction", "متوسط"),
    ("financials", "تراکنش‌های مالی عمومی هر واحد صنفی", "billing.FinancialTransaction", "متوسط"),
    ("workshops", "لیست واحد صنفی", "saas.Organization", "از command پایه"),
    ("workshopusers", "کاربران واحد صنفی", "OrganizationMembership", "از command پایه"),
]

LEGACY_CUSTOMER_COLUMNS = [
    "id", "user_id", "types", "family", "store", "code_meli", "mobile_number",
    "phone_number", "address", "start_time", "salary_type", "can_edit_price",
    "roles", "descr", "gender", "codeposti", "created",
]

LEGACY_MOBILE_COLUMNS = ["id", "brands", "title", "imei"]

LEGACY_RECEPTION_COLUMNS = [
    "id", "workshop_id", "customer_id", "user_id", "workshopuser_id", "board_num",
    "mobile_id", "mobile_num", "appear_id", "guarantee", "device_password",
    "billtype", "price", "deposit", "description", "token", "token2",
    "token_auction", "enable", "img1", "img2", "modified", "created",
]

LEGACY_RECEPTION_LOG_COLUMNS = [
    "id", "reception_id", "receptionstatus_id", "workshopuser_id", "approx_price",
    "descption", "modified", "created",
]

LEGACY_FAULT_COLUMNS = ["id", "title", "description"]

LEGACY_RECEPTION_FAULT_COLUMNS = ["id", "reception_id", "fault_id"]

LEGACY_RECEPTION_FACTOR_COLUMNS = ["id", "reception_id", "fault_id", "price1", "price2", "price_shop"]

LEGACY_DELIVERY_COLUMNS = [
    "id", "reception_id", "workshopuser_id", "user_id", "total_price", "discount",
    "discounted_price", "bill_received", "other_receiver", "created",
]

LEGACY_CUSTOMER_FINANCIAL_COLUMNS = [
    "id", "facid", "user_id", "reception_id", "workshop_id", "workshopuser_id",
    "customer_id", "price", "types", "descr", "arch", "created",
]

LEGACY_FINANCIAL_COLUMNS = [
    "id", "user_id", "workshop_id", "types", "price", "additive", "pay_sanad",
    "paytype", "pay_time", "pay_bank", "description", "created",
]

LEGACY_OPERATIONAL_IMPORT_TABLES = {
    "customers": LEGACY_CUSTOMER_COLUMNS,
    "mobiles": LEGACY_MOBILE_COLUMNS,
    "receptions": LEGACY_RECEPTION_COLUMNS,
    "receptionlogs": LEGACY_RECEPTION_LOG_COLUMNS,
    "faults": LEGACY_FAULT_COLUMNS,
    "receptions_faults": LEGACY_RECEPTION_FAULT_COLUMNS,
    "receptionfactors": LEGACY_RECEPTION_FACTOR_COLUMNS,
    "deliveries": LEGACY_DELIVERY_COLUMNS,
    "customerfinancials": LEGACY_CUSTOMER_FINANCIAL_COLUMNS,
    "financials": LEGACY_FINANCIAL_COLUMNS,
}

LEGACY_RECEPTION_STATUS_MAP = {
    1: ("done", "failed", "تعمیر ناموفق"),
    2: ("done", "success", "تعمیر موفق"),
    3: ("done", "no_action", "بدون اقدام"),
    4: ("waiting_coordination", "pending", "هماهنگی"),
}

def _safe_legacy_sql_path(raw_path):
    requested = Path((raw_path or "").strip()).expanduser().resolve()
    desktop_appleid = Path.home() / "Desktop" / "appleid"
    allowed_roots = [
        (Path(settings.BASE_DIR) / "imports").resolve(),
        Path("/opt/iranfixit/imports").resolve(),
    ]
    if desktop_appleid.exists():
        allowed_roots.append(desktop_appleid.resolve())
    if requested.suffix.lower() != ".sql":
        raise ValidationError("فقط فایل SQL dump با پسوند .sql پذیرفته می‌شود.")
    if not any(root == requested or root in requested.parents for root in allowed_roots):
        raise ValidationError("فایل SQL باید داخل پوشه imports پروژه، /opt/iranfixit/imports یا پوشه Desktop/appleid باشد.")
    if not requested.is_file():
        raise ValidationError("فایل SQL در مسیر اعلام‌شده پیدا نشد.")
    return requested

def _legacy_insert_rows(sql_text, table_name, default_columns):
    quoted = re.escape(table_name)
    pattern = re.compile(
        rf"INSERT\s+INTO\s+(?:`{quoted}`|{quoted})(?:\s*\((?P<columns>.*?)\))?\s+VALUES\s*(?P<values>.*?);",
        re.IGNORECASE | re.DOTALL,
    )
    for match in pattern.finditer(sql_text):
        raw_columns = match.group("columns")
        columns = default_columns
        if raw_columns:
            columns = [part.strip().strip("`").strip('"') for part in raw_columns.split(",") if part.strip()]
        for body in legacy_iter_tuple_bodies(match.group("values")):
            values = legacy_parse_sql_row(body)
            if len(values) == len(columns):
                row = {column: values[index] for index, column in enumerate(columns)}
                yield {column: row.get(column) for column in default_columns}

def _legacy_marker(table_name, legacy_id):
    return f"Legacy {table_name}.id={legacy_id}"

def _legacy_all(model):
    return getattr(model, "all_objects", model.objects)

def _legacy_note(table_name, legacy_id, *parts):
    values = [MANUAL_MIGRATION_NOTE, _legacy_marker(table_name, legacy_id), *[legacy_clean_text(part) for part in parts if legacy_clean_text(part)]]
    return "\n".join(dict.fromkeys(values))

def _legacy_phone(value, fallback_id=None):
    phone = normalize_phone(str(value or ""))
    if phone:
        return phone[:20]
    return f"legacy-{fallback_id}"[:20] if fallback_id else ""

def _legacy_money(value):
    return normalize_money(str(value or ""))

def _legacy_digits(value):
    return only_digits(str(value or ""))

def _legacy_int(value, default=0):
    try:
        return int(value or default)
    except (TypeError, ValueError):
        return default

def _legacy_create_time(model, pk, value):
    created_at = legacy_parse_datetime(value)
    if created_at:
        _legacy_all(model).filter(pk=pk).update(created_at=created_at)

def _legacy_latest_logs(rows):
    latest = {}
    for row in rows:
        reception_id = _legacy_int(row.get("reception_id"))
        if not reception_id:
            continue
        current = latest.get(reception_id)
        current_dt = legacy_parse_datetime(current.get("created")) if current else None
        row_dt = legacy_parse_datetime(row.get("created"))
        if current is None or (row_dt and (not current_dt or row_dt >= current_dt)):
            latest[reception_id] = row
    return latest

def _legacy_delivery_map(rows):
    mapped = {}
    for row in rows:
        reception_id = _legacy_int(row.get("reception_id"))
        if not reception_id:
            continue
        current = mapped.get(reception_id)
        current_dt = legacy_parse_datetime(current.get("created")) if current else None
        row_dt = legacy_parse_datetime(row.get("created"))
        if current is None or (row_dt and (not current_dt or row_dt >= current_dt)):
            mapped[reception_id] = row
    return mapped

def _legacy_source_counts(sql_text):
    return {
        table_name: sum(1 for _row in _legacy_insert_rows(sql_text, table_name, columns))
        for table_name, columns in LEGACY_OPERATIONAL_IMPORT_TABLES.items()
    }

def _legacy_effective_organization(organization):
    if organization:
        return organization
    current_id = getattr(connection, "tenant", None)
    current_id = getattr(current_id, "pk", None)
    if current_id:
        found = Organization.objects.filter(pk=current_id).first()
        if found:
            return found
    return Organization.objects.filter(is_default=True, status__in=["trial", "active"]).order_by("id").first()

def _import_legacy_operational_sql(sql_path, organization, *, apply=False, limit=0):
    organization = _legacy_effective_organization(organization)
    sql_text = sql_path.read_text(encoding="utf-8", errors="replace")
    rows = {
        table_name: list(_legacy_insert_rows(sql_text, table_name, columns))
        for table_name, columns in LEGACY_OPERATIONAL_IMPORT_TABLES.items()
    }
    if limit:
        rows["customers"] = rows["customers"][:limit]
        rows["receptions"] = rows["receptions"][:limit]
        rows["customerfinancials"] = rows["customerfinancials"][:limit]
        rows["financials"] = rows["financials"][:limit]

    stats = {key: 0 for key in [
        "source_customers", "source_repairs", "customers_created", "customers_updated",
        "devices_created", "repairs_created", "repairs_updated", "issues_created",
        "invoices_created", "invoices_updated", "transactions_created", "skipped",
    ]}
    stats["source_customers"] = len(rows["customers"])
    stats["source_repairs"] = len(rows["receptions"])

    mobile_map = {_legacy_int(row.get("id")): row for row in rows["mobiles"]}
    fault_map = {_legacy_int(row.get("id")): legacy_clean_text(row.get("title")) for row in rows["faults"]}
    latest_logs = _legacy_latest_logs(rows["receptionlogs"])
    deliveries = _legacy_delivery_map(rows["deliveries"])
    factor_rows = {}
    for row in rows["receptionfactors"]:
        factor_rows.setdefault(_legacy_int(row.get("reception_id")), []).append(row)
    reception_fault_rows = {}
    for row in rows["receptions_faults"]:
        reception_fault_rows.setdefault(_legacy_int(row.get("reception_id")), []).append(row)

    customer_map = {}
    for row in rows["customers"]:
        legacy_id = _legacy_int(row.get("id"))
        phone = _legacy_phone(row.get("mobile_number"), legacy_id)
        if not legacy_id or not phone:
            stats["skipped"] += 1
            continue
        marker = _legacy_marker("customers", legacy_id)
        customer = _legacy_all(Customer).filter(organization=organization, note__icontains=marker).first()
        created = False
        if not customer:
            customer = _legacy_all(Customer).filter(organization=organization, phone=phone).first()
        if not customer:
            customer = Customer(organization=organization, phone=phone)
            created = True
        customer.name = legacy_clean_text(row.get("family"))[:200] or f"مشتری قدیمی {legacy_id}"
        customer.gender = "female" if _legacy_int(row.get("gender")) == 0 else "male"
        customer.shop_name = legacy_clean_text(row.get("store"))[:200]
        customer.landline = _legacy_phone(row.get("phone_number"))[:30]
        customer.national_id = legacy_clean_national_code(row.get("code_meli"))
        customer.postal_code = _legacy_digits(row.get("codeposti"))[:20]
        customer.address = legacy_clean_text(row.get("address"))
        customer.source = "other"
        customer.tags = "مهاجرت"
        customer.note = _legacy_note(
            "customers", legacy_id,
            f"user_id={row.get('user_id')}",
            f"types={row.get('types')}",
            row.get("descr"),
        )
        customer.save()
        account_party_for_customer(customer)
        _legacy_create_time(Customer, customer.pk, row.get("created"))
        customer_map[legacy_id] = customer
        stats["customers_created" if created else "customers_updated"] += 1

    repair_map = {}
    for row in rows["receptions"]:
        legacy_id = _legacy_int(row.get("id"))
        customer = customer_map.get(_legacy_int(row.get("customer_id")))
        if not legacy_id or not customer:
            stats["skipped"] += 1
            continue
        marker = _legacy_marker("receptions", legacy_id)
        repair = _legacy_all(Repair).filter(organization=organization, problem__icontains=marker).select_related("device").first()
        created = False
        mobile = mobile_map.get(_legacy_int(row.get("mobile_id")), {})
        brand = legacy_clean_text(mobile.get("brands"))[:100] or "نامشخص"
        model = legacy_clean_text(mobile.get("title"))[:100] or legacy_clean_text(row.get("mobile_num"))[:100] or "نامشخص"
        imei = normalize_imei_for_storage(_legacy_digits(mobile.get("imei")) or _legacy_digits(row.get("mobile_num")))
        if not repair:
            device = Device.objects.create(
                organization=organization or customer.organization,
                customer=customer,
                brand=brand,
                model=model,
                imei=imei,
                technical_model=model,
                marketing_name=model,
            )
            stats["devices_created"] += 1
            repair = Repair(device=device, organization=organization or customer.organization)
            created = True
        else:
            device = repair.device
            device.brand = brand
            device.model = model
            device.imei = imei
            device.technical_model = model
            device.marketing_name = model
            device.save()

        log = latest_logs.get(legacy_id, {})
        status, result, status_title = LEGACY_RECEPTION_STATUS_MAP.get(_legacy_int(log.get("receptionstatus_id")), ("received", "pending", "نامشخص"))
        delivery = deliveries.get(legacy_id)
        if delivery:
            status = "delivered"
        repair.status = status
        repair.repair_result = result
        repair.estimated_customer_cost = _legacy_money(row.get("price"))
        repair.problem = "\n".join([
            legacy_clean_text(row.get("description")) or "پذیرش قدیمی",
            _legacy_note(
                "receptions", legacy_id,
                f"workshop_id={row.get('workshop_id')}",
                f"token={row.get('token')}",
                f"token2={row.get('token2')}",
                f"status={status_title}",
                f"appear_id={row.get('appear_id')}",
                f"billtype={row.get('billtype')}",
                f"board_num={row.get('board_num')}",
                f"mobile_num={row.get('mobile_num')}",
                f"deposit={row.get('deposit')}",
                f"img1={row.get('img1')}" if legacy_clean_text(row.get("img1")) else "",
                f"img2={row.get('img2')}" if legacy_clean_text(row.get("img2")) else "",
                legacy_clean_text(log.get("descption")),
            ),
        ])
        repair.save()
        _legacy_create_time(Repair, repair.pk, row.get("created"))
        if delivery and legacy_parse_datetime(delivery.get("created")):
            _legacy_all(Repair).filter(pk=repair.pk).update(delivered_at=legacy_parse_datetime(delivery.get("created")))
        password = legacy_clean_text(row.get("device_password"))
        if password and created:
            repair.set_device_password(password, "legacy")
            repair.save(update_fields=["device_password_type", "device_password_secret", "device_password_updated_at"])
        repair_map[legacy_id] = repair
        stats["repairs_created" if created else "repairs_updated"] += 1

        seen_factor_faults = set()
        for factor in factor_rows.get(legacy_id, []):
            factor_id = _legacy_int(factor.get("id"))
            fault_id = _legacy_int(factor.get("fault_id"))
            seen_factor_faults.add(fault_id)
            title = fault_map.get(fault_id) or f"خرابی قدیمی {fault_id or factor_id}"
            cost_marker = _legacy_marker("receptionfactors", factor_id)
            cost = _legacy_all(RepairIssueCost).filter(repair=repair, note__icontains=cost_marker).first()
            if not cost:
                cost = RepairIssueCost(repair=repair, organization=repair.organization)
            cost.title = title[:200]
            cost.part_buy_price = _legacy_money(factor.get("price1"))
            cost.technician_fee = _legacy_money(factor.get("price2"))
            cost.shop_profit = _legacy_money(factor.get("price_shop"))
            cost.note = _legacy_note("receptionfactors", factor_id, f"fault_id={fault_id}")
            cost.is_done = repair.repair_result == "success"
            cost.save()
            stats["issues_created"] += 1
        for link in reception_fault_rows.get(legacy_id, []):
            fault_id = _legacy_int(link.get("fault_id"))
            if fault_id in seen_factor_faults:
                continue
            link_id = _legacy_int(link.get("id"))
            title = fault_map.get(fault_id) or f"خرابی قدیمی {fault_id}"
            marker = _legacy_marker("receptions_faults", link_id)
            if not _legacy_all(RepairIssueCost).filter(repair=repair, note__icontains=marker).exists():
                RepairIssueCost.objects.create(
                    organization=repair.organization,
                    repair=repair,
                    title=title[:200],
                    note=_legacy_note("receptions_faults", link_id, f"fault_id={fault_id}"),
                    is_done=repair.repair_result == "success",
                )
                stats["issues_created"] += 1

        if delivery or _legacy_money(row.get("price")) or _legacy_money(row.get("deposit")):
            total = _legacy_money(delivery.get("total_price") if delivery else row.get("price"))
            discount = _legacy_money(delivery.get("discount") if delivery else 0)
            paid = _legacy_money(delivery.get("discounted_price") if delivery else row.get("deposit"))
            invoice, invoice_created = _legacy_all(Invoice).update_or_create(
                repair=repair,
                defaults={
                    "organization": repair.organization,
                    "total_cost": total,
                    "discount_amount": discount,
                    "deposit_amount": _legacy_money(row.get("deposit")),
                    "paid_amount": paid,
                    "is_paid": bool(_legacy_int(delivery.get("bill_received") if delivery else 0)),
                    "paid_at": legacy_parse_datetime(delivery.get("created")) if delivery and _legacy_int(delivery.get("bill_received")) else None,
                },
            )
            stats["invoices_created" if invoice_created else "invoices_updated"] += 1
            if paid > 0 and not _legacy_all(FinancialTransaction).filter(invoice=invoice, description__icontains=_legacy_marker("deliveries", delivery.get("id") if delivery else legacy_id)).exists():
                FinancialTransaction.objects.create(
                    organization=repair.organization,
                    kind="receipt",
                    amount=paid,
                    method="cash",
                    party=account_party_for_customer(customer),
                    invoice=invoice,
                    description=_legacy_note("deliveries", delivery.get("id") if delivery else legacy_id, f"reception_id={legacy_id}")[:240],
                    document_date=legacy_clean_text(delivery.get("created") if delivery else row.get("created"))[:20],
                )
                stats["transactions_created"] += 1

    for row in rows["customerfinancials"]:
        legacy_id = _legacy_int(row.get("id"))
        if not legacy_id:
            continue
        marker = _legacy_marker("customerfinancials", legacy_id)
        if _legacy_all(FinancialTransaction).filter(description__icontains=marker).exists():
            continue
        amount = _legacy_money(row.get("price"))
        customer = customer_map.get(_legacy_int(row.get("customer_id")))
        repair = repair_map.get(_legacy_int(row.get("reception_id")))
        if amount <= 0 or not customer:
            stats["skipped"] += 1
            continue
        kind = "receipt" if _legacy_int(row.get("types")) == 1 else "party_debt"
        FinancialTransaction.objects.create(
            organization=(repair.organization if repair else organization or customer.organization),
            kind=kind,
            amount=amount,
            method="cash",
            party=account_party_for_customer(customer),
            invoice=getattr(repair, "invoice", None) if repair else None,
            description=_legacy_note("customerfinancials", legacy_id, f"types={row.get('types')}", row.get("descr"))[:240],
            document_date=legacy_clean_text(row.get("created"))[:20],
        )
        stats["transactions_created"] += 1

    for row in rows["financials"]:
        legacy_id = _legacy_int(row.get("id"))
        if not legacy_id:
            continue
        marker = _legacy_marker("financials", legacy_id)
        if _legacy_all(FinancialTransaction).filter(description__icontains=marker).exists():
            continue
        amount = _legacy_money(row.get("price"))
        if amount <= 0:
            stats["skipped"] += 1
            continue
        party, _created = _legacy_all(AccountParty).get_or_create(
            organization=organization,
            name=f"مالی قدیمی واحد {row.get('workshop_id') or '-'}",
            defaults={"kind": "company", "note": MANUAL_MIGRATION_NOTE},
        )
        legacy_card_without_bank = _legacy_int(row.get("paytype")) == 1
        legacy_method_note = "روش قدیمی: کارت؛ حساب مقصد در مبدا مشخص نیست" if legacy_card_without_bank else ""
        FinancialTransaction.objects.create(
            organization=organization,
            kind="receipt" if _legacy_int(row.get("additive")) else "expense",
            amount=amount,
            # The old source only records `paytype=card` and has no reliable
            # destination account. Never invent a bank relationship. Preserve
            # the source method in the audit description instead.
            method="cash",
            party=party,
            description=_legacy_note("financials", legacy_id, f"types={row.get('types')}", f"pay_sanad={row.get('pay_sanad')}", legacy_method_note, row.get("description"))[:240],
            document_date=legacy_clean_text(row.get("pay_time") or row.get("created"))[:20],
        )
        stats["transactions_created"] += 1

    return stats

def _safe_sqlite_source_path(raw_path):
    requested = Path((raw_path or "").strip()).expanduser().resolve()
    allowed_roots = [
        (Path(settings.BASE_DIR) / "imports").resolve(),
        Path("/opt/iranfixit/imports").resolve(),
    ]
    if not any(root == requested or root in requested.parents for root in allowed_roots):
        raise ValidationError("فایل SQLite باید داخل پوشه imports پروژه یا /opt/iranfixit/imports باشد.")
    if not requested.is_file():
        raise ValidationError("فایل SQLite در مسیر اعلام‌شده پیدا نشد.")
    return requested

def _inspect_migration_source(payload):
    engine = (payload.get("source_engine") or "postgresql").strip().lower()
    result = {"engine": engine, "tables": [], "label": ""}
    if engine == "sqlite":
        source_path = _safe_sqlite_source_path(payload.get("source_path"))
        with sqlite3.connect(f"file:{source_path}?mode=ro", uri=True, timeout=5) as connection:
            table_rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            for (table_name,) in table_rows:
                columns = [row[1] for row in connection.execute(f'PRAGMA table_info("{table_name.replace(chr(34), chr(34)*2)}")').fetchall()]
                result["tables"].append({"name": table_name, "columns": columns})
        result["label"] = source_path.name
        return result

    if engine != "postgresql":
        raise ValidationError("نوع دیتابیس مبدا پشتیبانی نمی‌شود.")
    host = (payload.get("source_host") or "").strip()
    database = (payload.get("source_database") or "").strip()
    username = (payload.get("source_user") or "").strip()
    password = payload.get("source_password") or ""
    schema = (payload.get("source_schema") or "public").strip() or "public"
    if not host or not database or not username:
        raise ValidationError("هاست، نام دیتابیس و نام کاربری مبدا الزامی است.")
    try:
        import psycopg
    except ImportError as exc:
        raise ValidationError("درایور PostgreSQL در محیط اجرا در دسترس نیست.") from exc
    with psycopg.connect(
        host=host,
        port=int(only_digits(payload.get("source_port")) or 5432),
        dbname=database,
        user=username,
        password=password,
        connect_timeout=5,
        options="-c default_transaction_read_only=on -c statement_timeout=5000",
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE table_schema = %s
                ORDER BY table_name, ordinal_position
                """,
                [schema],
            )
            table_map = {}
            for table_name, column_name in cursor.fetchall():
                table_map.setdefault(table_name, []).append(column_name)
    result["tables"] = [{"name": name, "columns": columns} for name, columns in table_map.items()]
    result["schema"] = schema
    result["label"] = f"{host}/{database}/{schema}"
    if not result["tables"]:
        raise ValidationError("در schema انتخاب‌شده هیچ جدول قابل خواندنی پیدا نشد.")
    return result

def manual_migration(request):
    if not request.user.is_authenticated or not request.user.is_superuser:
        return HttpResponseForbidden("این ابزار فقط در اختیار سوپرادمین ایران فیکسیت است.")

    organization = panel_organization_for_feature(request.user, request)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "upload_source_db":
            upload = request.FILES.get("source_database_file")
            if not upload:
                messages.error(request, "فایل دیتابیس را انتخاب کنید.")
                return _migration_redirect()
            suffix = Path(upload.name or "").suffix.lower()
            allowed_suffixes = {".sqlite", ".sqlite3", ".db", ".sql"}
            max_size = 250 * 1024 * 1024
            if suffix not in allowed_suffixes:
                messages.error(request, "فقط فایل‌های SQL، SQLite، SQLite3 و DB قابل بارگذاری هستند.")
                return _migration_redirect()
            if upload.size > max_size:
                messages.error(request, "حجم فایل دیتابیس نباید بیشتر از ۲۵۰ مگابایت باشد.")
                return _migration_redirect()
            upload_dir = Path(settings.BASE_DIR) / "imports" / "uploads"
            upload_dir.mkdir(parents=True, exist_ok=True)
            safe_name = f"migration-{timezone.now():%Y%m%d-%H%M%S}-{secrets.token_hex(4)}{suffix}"
            destination = upload_dir / safe_name
            try:
                with destination.open("wb") as target:
                    for chunk in upload.chunks():
                        target.write(chunk)
                header = destination.read_bytes()[:100]
                if suffix in {".sqlite", ".sqlite3", ".db"} and not header.startswith(b"SQLite format 3\x00"):
                    raise ValidationError("ساختار فایل با فرمت SQLite مطابقت ندارد.")
                if suffix == ".sql" and (b"\x00" in header or not header.strip()):
                    raise ValidationError("فایل SQL معتبر یا قابل خواندن نیست.")
                try:
                    destination.chmod(0o600)
                except OSError:
                    pass
                request.session["migration_uploaded_file"] = str(destination)
                if suffix == ".sql":
                    request.session["legacy_sql_import_result"] = {"path": str(destination)}
                    messages.success(request, f"فایل SQL با نام امن {safe_name} بارگذاری شد و آماده بررسی است.")
                else:
                    source_schema = _inspect_migration_source({"source_engine": "sqlite", "source_path": str(destination)})
                    request.session["migration_source_schema"] = source_schema
                    messages.success(request, f"فایل {safe_name} بارگذاری و ساختار SQLite با موفقیت خوانده شد.")
                request.session.modified = True
            except Exception as exc:
                destination.unlink(missing_ok=True)
                messages.error(request, f"بارگذاری دیتابیس انجام نشد: {exc}")
            return _migration_redirect()
        if action == "inspect_source_db":
            try:
                source_schema = _inspect_migration_source(request.POST)
                request.session["migration_source_schema"] = source_schema
                request.session.modified = True
                messages.success(request, f"ساختار {len(source_schema['tables'])} جدول از مبدا فقط‌خواندنی دریافت شد.")
            except (ValidationError, ValueError, OSError, sqlite3.Error) as exc:
                messages.error(request, f"اتصال یا خواندن ساختار مبدا انجام نشد: {exc}")
            except Exception as exc:
                messages.error(request, f"خطای کنترل‌شده در بررسی دیتابیس مبدا: {str(exc)[:220]}")
            return _migration_redirect()
        if action == "import_clean_bundle":
            try:
                source_path = _safe_sqlite_source_path(
                    request.POST.get("source_path") or request.session.get("migration_uploaded_file")
                )
                with sqlite3.connect(f"file:{source_path}?mode=ro", uri=True, timeout=5) as source_connection:
                    source_tables = {
                        row[0] for row in source_connection.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        )
                    }
                required_tables = {
                    "users", "organizations", "memberships", "customers", "devices",
                    "repairs", "repair_issue_costs", "invoices", "financial_transactions",
                }
                missing_tables = required_tables - source_tables
                if missing_tables:
                    raise ValidationError(
                        "این فایل بسته استاندارد مهاجرت نیست؛ جدول‌های زیر وجود ندارد: "
                        + "، ".join(sorted(missing_tables))
                    )
                apply_import = request.POST.get("apply_import") == "yes"
                output = io.StringIO()
                call_command(
                    "import_clean_migration_sqlite",
                    str(source_path),
                    apply=apply_import,
                    stdout=output,
                )
                result_text = output.getvalue()[-12000:]
                request.session["clean_bundle_import_result"] = {
                    "path": str(source_path),
                    "dry_run": not apply_import,
                    "output": result_text,
                    "finished_at": timezone.now().isoformat(),
                }
                request.session.modified = True
                if apply_import:
                    messages.success(request, "ورود نهایی بسته استاندارد انجام شد؛ گزارش عملیات پایین صفحه قابل مشاهده است.")
                else:
                    messages.success(request, "بررسی آزمایشی بسته انجام شد و هیچ داده‌ای تغییر نکرد.")
            except (ValidationError, CommandError, OSError, sqlite3.Error) as exc:
                messages.error(request, f"ورود بسته استاندارد انجام نشد: {exc}")
            except Exception as exc:
                logger.exception("Clean migration bundle import failed")
                messages.error(request, f"خطای کنترل‌شده هنگام ورود بسته: {str(exc)[:240]}")
            return _migration_redirect()
        if action == "import_legacy_sql":
            try:
                sql_path = _safe_legacy_sql_path(request.POST.get("legacy_sql_path"))
                limit = _legacy_int(only_digits(request.POST.get("legacy_limit")), 0)
                apply_import = request.POST.get("apply_import") == "yes"
                with transaction.atomic():
                    stats = _import_legacy_operational_sql(
                        sql_path,
                        organization,
                        apply=apply_import,
                        limit=limit,
                    )
                    if not apply_import:
                        transaction.set_rollback(True)
                request.session["legacy_sql_import_result"] = {
                    "path": str(sql_path),
                    "dry_run": not apply_import,
                    "limit": limit,
                    "stats": stats,
                }
                request.session.modified = True
                if apply_import:
                    messages.success(request, "ورود کنترل‌شده SQL قدیمی انجام شد و نتیجه در گزارش همین صفحه نمایش داده می‌شود.")
                else:
                    messages.success(request, "Dry-run ورود SQL انجام شد؛ هیچ رکوردی ذخیره نشد. اگر آمار مناسب است گزینه اجرای نهایی را فعال کنید.")
            except (ValidationError, OSError, ValueError) as exc:
                messages.error(request, f"خواندن یا ورود SQL قدیمی انجام نشد: {exc}")
            except Exception as exc:
                messages.error(request, f"خطای کنترل‌شده در ورود SQL قدیمی: {str(exc)[:240]}")
            return _migration_redirect()
        if action == "save_mapping_plan":
            source_schema = request.session.get("migration_source_schema") or {}
            known_tables = {table.get("name") for table in source_schema.get("tables", [])}
            plan = {}
            for target_name, fields in MIGRATION_TARGET_FIELDS.items():
                source_table = (request.POST.get(f"{target_name}_source_table") or "").strip()
                if source_table and source_table not in known_tables:
                    messages.error(request, f"جدول انتخاب‌شده برای {target_name} در ساختار مبدا وجود ندارد.")
                    return _migration_redirect()
                plan[target_name] = {
                    "source_table": source_table,
                    "columns": {field: (request.POST.get(f"map_{target_name}_{field}") or "").strip() for field, _label in fields},
                }
            request.session["migration_mapping_plan"] = plan
            request.session.modified = True
            messages.success(request, "نقشه انتقال ذخیره شد؛ اکنون می‌توانید قبل از ورود نهایی آن را بازبینی کنید.")
            return _migration_redirect()
        if action == "clear_migration_plan":
            request.session.pop("migration_source_schema", None)
            request.session.pop("migration_mapping_plan", None)
            request.session.pop("legacy_sql_import_result", None)
            request.session.modified = True
            messages.success(request, "اطلاعات اتصال و نقشه انتقال از نشست پاک شد.")
            return _migration_redirect()
        try:
            with transaction.atomic():
                if action == "customer":
                    name = normalize_digits(request.POST.get("customer_name", "")).strip()
                    phone = normalize_phone(request.POST.get("customer_phone", ""))
                    if not name or not phone:
                        messages.error(request, "نام مشتری و موبایل برای ثبت دستی الزامی است.")
                        return _migration_redirect()
                    national_id = optional_national_code(request.POST.get("customer_national_id", ""))
                    if not is_valid_optional_national_code(national_id):
                        messages.error(request, "کد ملی باید ۱۰ رقم باشد.")
                        return _migration_redirect()
                    customer, created = Customer.objects.update_or_create(
                        organization=organization,
                        phone=phone,
                        defaults={
                            "name": name,
                            "gender": request.POST.get("customer_gender") or "male",
                            "shop_name": normalize_digits(request.POST.get("customer_shop_name", "")).strip(),
                            "landline": normalize_phone(request.POST.get("customer_landline", "")),
                            "second_phone": normalize_phone(request.POST.get("customer_second_phone", "")),
                            "national_id": national_id,
                            "postal_code": only_digits(request.POST.get("customer_postal_code", "")),
                            "address": normalize_digits(request.POST.get("customer_address", "")).strip(),
                            "source": "other",
                            "tags": normalize_digits(request.POST.get("customer_tags", "")).strip() or "مهاجرت",
                            "note": _append_migration_note("", normalize_digits(request.POST.get("customer_note", "")).strip()),
                        },
                    )
                    account_party_for_customer(customer)
                    messages.success(request, "مشتری از مسیر مهاجرت دستی ثبت شد." if created else "مشتری موجود با اطلاعات مهاجرت دستی به‌روزرسانی شد.")
                elif action == "device":
                    customer = _selected_customer(request.POST.get("device_customer"))
                    if not customer:
                        messages.error(request, "برای ثبت دستگاه، ابتدا مشتری را انتخاب کنید.")
                        return _migration_redirect()
                    brand = normalize_digits(request.POST.get("device_brand", "")).strip()
                    model = normalize_digits(request.POST.get("device_model", "")).strip()
                    imei = normalize_imei_for_storage(request.POST.get("device_imei", ""))
                    if not brand or not model:
                        messages.error(request, "برند و مدل دستگاه الزامی است.")
                        return _migration_redirect()
                    device = Device.objects.create(
                        organization=organization or customer.organization,
                        customer=customer,
                        brand=brand,
                        model=model,
                        imei=imei,
                        technical_model=normalize_digits(request.POST.get("device_technical_model", "")).strip() or model,
                        marketing_name=normalize_digits(request.POST.get("device_marketing_name", "")).strip() or model,
                    )
                    messages.success(request, f"دستگاه {device} برای مشتری انتخاب‌شده ثبت شد.")
                elif action == "repair":
                    customer = _selected_customer(request.POST.get("repair_customer"))
                    if not customer:
                        messages.error(request, "برای ثبت پذیرش قدیمی، مشتری را انتخاب کنید.")
                        return _migration_redirect()
                    brand = normalize_digits(request.POST.get("repair_device_brand", "")).strip()
                    model = normalize_digits(request.POST.get("repair_device_model", "")).strip()
                    imei = normalize_imei_for_storage(request.POST.get("repair_device_imei", ""))
                    problem = normalize_digits(request.POST.get("repair_problem", "")).strip()
                    if not brand or not model or not problem:
                        messages.error(request, "برند، مدل و شرح ایراد برای ثبت پذیرش الزامی است.")
                        return _migration_redirect()
                    old_code = normalize_digits(request.POST.get("legacy_code", "")).strip()
                    old_date = normalize_digits(request.POST.get("legacy_date", "")).strip()
                    device = Device.objects.create(
                        organization=organization or customer.organization,
                        customer=customer,
                        brand=brand,
                        model=model,
                        imei=imei,
                        technical_model=model,
                        marketing_name=model,
                    )
                    note_lines = [
                        MANUAL_MIGRATION_NOTE,
                        f"کد/قبض قدیمی: {old_code}" if old_code else "",
                        f"تاریخ قدیمی: {old_date}" if old_date else "",
                        normalize_digits(request.POST.get("repair_note", "")).strip(),
                    ]
                    repair = Repair.objects.create(
                        organization=organization or customer.organization,
                        device=device,
                        problem="\n".join([problem, *[line for line in note_lines if line]]),
                        status=request.POST.get("repair_status") or "received",
                        repair_result=request.POST.get("repair_result") or "pending",
                    )
                    password = normalize_digits(request.POST.get("device_password", "")).strip()
                    if password:
                        repair.set_device_password(password, request.POST.get("device_password_type", "") or "legacy")
                        repair.save(update_fields=["device_password_type", "device_password_secret", "device_password_updated_at"])

                    issue_title = normalize_digits(request.POST.get("issue_title", "")).strip()
                    part_buy_price = normalize_money(request.POST.get("part_buy_price"))
                    technician_fee = normalize_money(request.POST.get("technician_fee"))
                    shop_profit = normalize_money(request.POST.get("shop_profit"))
                    extra_cost = normalize_money(request.POST.get("extra_cost"))
                    if issue_title or any(amount > 0 for amount in [part_buy_price, technician_fee, shop_profit, extra_cost]):
                        RepairIssueCost.objects.create(
                            organization=organization or customer.organization,
                            repair=repair,
                            title=issue_title or "هزینه مهاجرت دستی",
                            part_buy_price=part_buy_price,
                            technician_fee=technician_fee,
                            shop_profit=shop_profit,
                            extra_cost=extra_cost,
                            note=MANUAL_MIGRATION_NOTE,
                            is_done=repair.repair_result == "success",
                        )

                    total_cost = normalize_money(request.POST.get("invoice_total"))
                    discount = normalize_money(request.POST.get("invoice_discount"))
                    deposit = normalize_money(request.POST.get("invoice_deposit"))
                    paid = normalize_money(request.POST.get("invoice_paid"))
                    if any(amount > 0 for amount in [total_cost, discount, deposit, paid]):
                        invoice = Invoice.objects.create(
                            organization=organization or customer.organization,
                            repair=repair,
                            total_cost=total_cost,
                            discount_amount=discount,
                            deposit_amount=deposit,
                            paid_amount=paid,
                            is_paid=(total_cost > 0 and (discount + deposit + paid) >= total_cost),
                            paid_at=timezone.now() if paid > 0 else None,
                        )
                        paid_total = deposit + paid
                        if paid_total > 0:
                            FinancialTransaction.objects.create(
                                organization=organization or customer.organization,
                                kind="receipt",
                                amount=paid_total,
                                method="cash",
                                party=account_party_for_customer(customer),
                                invoice=invoice,
                                description=f"{MANUAL_MIGRATION_NOTE} - قبض {repair.code}",
                                document_date=old_date,
                            )
                    messages.success(request, f"پذیرش قدیمی با کد جدید {repair.code} ثبت شد.")
                elif action == "transaction":
                    amount = normalize_money(request.POST.get("transaction_amount"))
                    if amount <= 0:
                        messages.error(request, "مبلغ تراکنش باید بزرگ‌تر از صفر باشد.")
                        return _migration_redirect()
                    customer = _selected_customer(request.POST.get("transaction_customer"))
                    party = account_party_for_customer(customer) if customer else None
                    if party is None:
                        party_name = normalize_digits(request.POST.get("party_name", "")).strip()
                        if not party_name:
                            messages.error(request, "برای تراکنش مستقل، مشتری یا نام طرف حساب را وارد کنید.")
                            return _migration_redirect()
                        party = AccountParty.objects.create(
                            organization=organization,
                            name=party_name,
                            phone=normalize_phone(request.POST.get("party_phone", "")),
                            kind=request.POST.get("party_kind") or "company",
                            note=MANUAL_MIGRATION_NOTE,
                        )
                    tx_method = request.POST.get("transaction_method") or "cash"
                    tx_bank = None
                    bank_id = request.POST.get("transaction_bank")
                    if tx_method in {"card", "transfer", "gateway"}:
                        tx_bank = BankAccount.objects.filter(pk=bank_id, is_active=True).first()
                        if not tx_bank:
                            raise ValidationError("برای روش کارت/انتقال/درگاه، حساب بانکی فعال همان فضای کاری الزامی است.")
                    elif bank_id:
                        raise ValidationError("برای روش نقدی/نسیه/چک نباید حساب بانکی انتخاب شود.")
                    FinancialTransaction.objects.create(
                        organization=organization,
                        kind=request.POST.get("transaction_kind") or "receipt",
                        amount=amount,
                        method=tx_method,
                        bank=tx_bank,
                        party=party,
                        description=_append_migration_note("", normalize_digits(request.POST.get("transaction_description", "")).strip()),
                        document_date=normalize_digits(request.POST.get("transaction_date", "")).strip(),
                    )
                    messages.success(request, "تراکنش مالی قدیمی به‌صورت دستی ثبت شد.")
                else:
                    messages.error(request, "عملیات مهاجرت دستی نامعتبر است.")
        except Exception as exc:
            messages.error(request, f"ثبت اطلاعات انجام نشد: {exc}")
        return _migration_redirect()

    customers = Customer.objects.order_by("-created_at", "name")[:500]
    recent_repairs = Repair.objects.select_related("device", "device__customer").filter(problem__icontains=MANUAL_MIGRATION_NOTE).order_by("-created_at")[:8]
    recent_transactions = FinancialTransaction.objects.select_related("party").filter(description__icontains=MANUAL_MIGRATION_NOTE).order_by("-transaction_date", "-id")[:8]
    stats = {
        "customers": Customer.objects.filter(note__icontains=MANUAL_MIGRATION_NOTE).count(),
        "devices": Device.objects.filter(customer__note__icontains=MANUAL_MIGRATION_NOTE).count(),
        "repairs": Repair.objects.filter(problem__icontains=MANUAL_MIGRATION_NOTE).count(),
        "transactions": FinancialTransaction.objects.filter(description__icontains=MANUAL_MIGRATION_NOTE).count(),
    }
    return render(request, "repairs/manual_migration.html", {
        "customers": customers,
        "recent_repairs": recent_repairs,
        "recent_transactions": recent_transactions,
        "stats": stats,
        "customer_gender_choices": Customer.GENDER_CHOICES,
        "repair_status_choices": Repair.STATUS,
        "repair_result_choices": Repair.RESULT,
        "payment_method_choices": FinancialTransaction.METHOD,
        "transaction_kind_choices": FinancialTransaction.KIND,
        "migration_banks": BankAccount.objects.filter(is_active=True).order_by("name"),
        "source_schema": request.session.get("migration_source_schema") or {},
        "mapping_plan": request.session.get("migration_mapping_plan") or {},
        "migration_target_fields": MIGRATION_TARGET_FIELDS,
        "legacy_table_descriptions": LEGACY_CAKEPHP_TABLES,
        "legacy_sql_import_result": request.session.get("legacy_sql_import_result") or {},
        "clean_bundle_import_result": request.session.get("clean_bundle_import_result") or {},
        "uploaded_source_path": request.session.get("migration_uploaded_file") or "",
        "default_legacy_sql_path": str((Path.home() / "Desktop" / "appleid" / "iranfixi_db_1783838903.sql")),
    })

__all__ = ['MANUAL_MIGRATION_NOTE', '_append_migration_note', '_selected_customer', '_migration_redirect', 'MIGRATION_TARGET_FIELDS', 'LEGACY_CAKEPHP_TABLES', 'LEGACY_CUSTOMER_COLUMNS', 'LEGACY_MOBILE_COLUMNS', 'LEGACY_RECEPTION_COLUMNS', 'LEGACY_RECEPTION_LOG_COLUMNS', 'LEGACY_FAULT_COLUMNS', 'LEGACY_RECEPTION_FAULT_COLUMNS', 'LEGACY_RECEPTION_FACTOR_COLUMNS', 'LEGACY_DELIVERY_COLUMNS', 'LEGACY_CUSTOMER_FINANCIAL_COLUMNS', 'LEGACY_FINANCIAL_COLUMNS', 'LEGACY_OPERATIONAL_IMPORT_TABLES', 'LEGACY_RECEPTION_STATUS_MAP', '_safe_legacy_sql_path', '_legacy_insert_rows', '_legacy_marker', '_legacy_all', '_legacy_note', '_legacy_phone', '_legacy_money', '_legacy_digits', '_legacy_int', '_legacy_create_time', '_legacy_latest_logs', '_legacy_delivery_map', '_legacy_source_counts', '_legacy_effective_organization', '_import_legacy_operational_sql', '_safe_sqlite_source_path', '_inspect_migration_source', 'manual_migration']
