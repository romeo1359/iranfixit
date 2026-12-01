from __future__ import annotations

import csv
import io
import tempfile
import zipfile
from decimal import Decimal
from xml.sax.saxutils import escape as xml_escape

from django.utils import timezone

from .models import (
    AccountParty, BankAccount, CashBox, CashBoxReconciliation, Check,
    FinancialTransaction, Invoice,
)


def _safe_csv_cell(value):
    """Neutralize spreadsheet formulas in user-controlled CSV text cells.

    Excel-compatible programs may execute text beginning with formula sigils.
    Prefixing an apostrophe keeps the value textual while leaving numeric and
    date objects untouched for normal accounting exports.
    """
    if not isinstance(value, str) or not value:
        return value
    candidate = value.lstrip(" \t\r\n")
    if candidate.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _csv_file(headers, rows):
    stream = io.StringIO()
    stream.write("\ufeff")
    writer = csv.writer(stream)
    writer.writerow([_safe_csv_cell(value) for value in headers])
    writer.writerows([_safe_csv_cell(value) for value in row] for row in rows)
    return stream.getvalue().encode("utf-8")


def build_financial_backup(organization):
    invoices = Invoice.objects.select_related(
        "repair", "repair__device", "repair__device__customer"
    ).order_by("id")
    transactions = FinancialTransaction.objects.select_related(
        "party", "bank", "invoice", "invoice__repair"
    ).order_by("id")
    parties = AccountParty.objects.order_by("id")
    checks = Check.objects.select_related("party", "bank").order_by("id")
    banks = BankAccount.objects.select_related("bank_ref").order_by("id")

    files = {
        "invoices.csv": _csv_file(
            ["شناسه", "شماره پذیرش", "مشتری", "موبایل", "دستگاه", "کل", "تخفیف", "پرداخت", "اعتبار/نسیه", "تسویه", "تاریخ تسویه"],
            ((row.id, row.repair.code, row.repair.device.customer.name, row.repair.device.customer.phone,
              f"{row.repair.device.brand} {row.repair.device.model}".strip(), row.total_cost, row.discount_amount,
              row.paid_amount, row.credit_amount, "بله" if row.is_paid else "خیر", row.paid_at or "") for row in invoices),
        ),
        "transactions.csv": _csv_file(
            ["شناسه", "نوع", "مبلغ", "روش", "طرف حساب", "بانک", "شماره پذیرش", "شرح", "تاریخ سند", "زمان ثبت"],
            ((row.id, row.get_kind_display(), row.amount, row.get_method_display(), row.party.name if row.party else "",
              row.bank.name if row.bank else "", row.invoice.repair.code if row.invoice_id else "", row.description,
              row.document_date, row.created_at) for row in transactions),
        ),
        "parties.csv": _csv_file(
            ["شناسه", "نام", "موبایل", "نقش", "مانده اول دوره", "سقف اعتبار", "امتیاز اعتبار", "یادآوری بدهی", "فاصله یادآوری"],
            ((row.id, row.name, row.phone, row.get_kind_display(), row.opening_balance, row.credit_limit, row.credit_score,
              "فعال" if row.debt_reminder_enabled else "غیرفعال", row.debt_reminder_interval_days) for row in parties),
        ),
        "checks.csv": _csv_file(
            ["شناسه", "شماره", "مالک", "مبلغ", "سررسید", "طرف حساب", "بانک", "وضعیت", "شرح"],
            ((row.id, row.number, row.owner_name, row.amount, row.due_date, row.party.name if row.party else "",
              row.bank.name if row.bank else "", row.get_status_display(), row.description) for row in checks),
        ),
        "banks.csv": _csv_file(
            ["شناسه", "عنوان حساب", "بانک", "شماره حساب", "شماره کارت", "مانده اول دوره", "فعال"],
            ((row.id, row.name, row.bank_ref.name if row.bank_ref else "", row.account_number, row.card_number, row.opening_balance,
              "بله" if row.is_active else "خیر") for row in banks),
        ),
    }
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
        archive.writestr(
            "README.txt",
            (f"نسخه پشتیبان مالی {organization.name}\nزمان ایجاد: {timezone.localtime():%Y-%m-%d %H:%M}\n"
             "فایل‌ها با UTF-8 ذخیره شده‌اند و در Excel قابل بازشدن هستند.\n").encode("utf-8"),
        )
    return payload.getvalue()


def _xlsx_col_name(index):
    name = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def _xlsx_cell_xml(row_index, column_index, value, header=False):
    ref = f"{_xlsx_col_name(column_index)}{row_index}"
    style = ' s="1"' if header else ""
    if value is None:
        value = ""
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{ref}"{style}><v>{value}</v></c>'
    return f'<c r="{ref}" t="inlineStr"{style}><is><t>{xml_escape(str(value))}</t></is></c>'


def _write_xlsx_sheet(archive, path, rows):
    with archive.open(path, "w") as stream:
        stream.write(
            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            b'<sheetViews><sheetView workbookViewId="0" rightToLeft="1"/></sheetViews><sheetData>'
        )
        for row_index, row in enumerate(rows, start=1):
            cells = [f'<row r="{row_index}">']
            cells.extend(
                _xlsx_cell_xml(row_index, column_index, value, header=(row_index == 1))
                for column_index, value in enumerate(row, start=1)
            )
            cells.append("</row>")
            stream.write("".join(cells).encode("utf-8"))
        stream.write(b"</sheetData></worksheet>")


def _write_xlsx_workbook(sheets):
    output = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            + "".join(
                f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                for i in range(1, len(sheets) + 1)
            )
            + "</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(
                f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
                for i in range(1, len(sheets) + 1)
            )
            + f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            "</Relationships>",
        )
        archive.writestr(
            "xl/styles.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Arial"/></font>'
            '<font><b/><sz val="11"/><name val="Arial"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            '</styleSheet>',
        )
        workbook_sheets = []
        for index, (name, rows) in enumerate(sheets, start=1):
            safe_name = xml_escape(str(name)[:31] or f"Sheet{index}")
            workbook_sheets.append(
                f'<sheet name="{safe_name}" sheetId="{index}" r:id="rId{index}"/>'
            )
            _write_xlsx_sheet(archive, f"xl/worksheets/sheet{index}.xml", rows)
        archive.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<workbookPr/><bookViews><workbookView rightToLeft="1"/></bookViews><sheets>'
            + "".join(workbook_sheets)
            + "</sheets></workbook>",
        )
    output.seek(0)
    return output


def build_financial_backup_xlsx():
    """Build the same tenant-scoped Excel workbook used for manual finance export."""
    def transaction_rows():
        yield ["شناسه", "نوع", "روش", "طرف حساب", "بانک", "صندوق نقدی", "تنخواه", "مبلغ", "تاریخ سند", "تاریخ واقعی", "شرح", "زمان ثبت"]
        rows = FinancialTransaction.objects.select_related("party", "bank", "cash_box", "petty_cash").order_by("transaction_date", "id")
        for tx in rows.iterator(chunk_size=2000):
            yield [tx.id, tx.get_kind_display(), tx.get_method_display(), tx.party.name if tx.party_id else "", tx.bank.name if tx.bank_id else "", tx.cash_box.title if tx.cash_box_id else "", tx.petty_cash.title if tx.petty_cash_id else "", tx.amount, tx.document_date, tx.transaction_date.isoformat() if tx.transaction_date else "", tx.description, tx.created_at.strftime("%Y-%m-%d %H:%M")]

    def check_rows():
        yield ["شناسه", "وضعیت", "شماره چک", "مالک/گیرنده", "کد ملی", "بانک", "مبلغ", "تاریخ دریافت", "تاریخ صدور", "سررسید", "بابت", "خرج/واگذار به", "علت برگشت"]
        rows = Check.objects.select_related("party", "spent_to", "bank").order_by("due_date", "id")
        for check in rows.iterator(chunk_size=2000):
            person = check.party.name if check.party_id else (check.issued_to_name or check.owner_name)
            national_id = check.recipient_national_id if check.status == "issued" else check.owner_national_id
            yield [check.id, check.get_status_display(), check.number, person, national_id, check.bank_name or (check.bank.name if check.bank_id else ""), check.amount, check.received_date, check.issued_date, check.due_date, check.issued_reason or check.description, check.spent_to.name if check.spent_to_id else "", check.return_reason]

    def bank_rows():
        yield ["شناسه", "بانک", "نام حساب", "شماره حساب", "شماره کارت", "مانده افتتاحیه", "مانده جاری", "فعال"]
        for bank in BankAccount.objects.select_related("bank_ref").order_by("name").iterator(chunk_size=2000):
            yield [bank.id, bank.bank_ref.name if bank.bank_ref_id else "", bank.name, bank.account_number, bank.card_number, bank.opening_balance, bank.current_balance, "بله" if bank.is_active else "خیر"]

    def cashbox_rows():
        yield ["شناسه", "صندوق", "مسئول", "مانده افتتاحیه", "مانده جاری", "پیش‌فرض", "فعال"]
        for box in CashBox.objects.order_by("-is_default", "title").iterator(chunk_size=2000):
            yield [box.id, box.title, box.custodian, box.opening_balance, box.current_balance, "بله" if box.is_default else "خیر", "بله" if box.is_active else "خیر"]

    def reconciliation_rows():
        yield ["شناسه", "تاریخ", "صندوق", "مانده مورد انتظار", "شمارش فیزیکی", "اختلاف", "اصلاح اعمال شد", "توضیح", "ثبت‌کننده"]
        rows = CashBoxReconciliation.objects.select_related("cash_box", "created_by").order_by("reconciliation_date", "id")
        for reconciliation in rows.iterator(chunk_size=2000):
            yield [reconciliation.id, reconciliation.reconciliation_date.isoformat(), reconciliation.cash_box.title, reconciliation.expected_balance, reconciliation.counted_balance, reconciliation.difference, "بله" if reconciliation.adjustment_applied else "خیر", reconciliation.note, str(reconciliation.created_by or "")]

    def party_rows():
        yield ["شناسه", "نام", "نوع", "موبایل", "مانده افتتاحیه", "مانده جاری", "یادداشت"]
        for party in AccountParty.objects.order_by("kind", "name").iterator(chunk_size=2000):
            yield [party.id, party.name, party.get_kind_display(), party.phone, party.opening_balance, party.current_balance, party.note]

    def invoice_rows():
        yield ["شناسه", "قبض", "مشتری", "دستگاه", "جمع", "تخفیف", "بیعانه", "پرداخت شده", "اعتبار", "تسویه"]
        rows = Invoice.objects.select_related("repair__device__customer").order_by("repair__code")
        for invoice in rows.iterator(chunk_size=2000):
            repair = invoice.repair
            yield [invoice.id, repair.code, repair.device.customer.name, str(repair.device), invoice.total_cost, invoice.discount_amount, invoice.deposit_amount, invoice.paid_amount, invoice.credit_amount, "بله" if invoice.is_paid else "خیر"]

    return _write_xlsx_workbook([
        ("سندهای مالی", transaction_rows()),
        ("چک‌ها", check_rows()),
        ("حساب‌های بانکی", bank_rows()),
        ("صندوق‌های نقدی", cashbox_rows()),
        ("شمارش صندوق", reconciliation_rows()),
        ("طرف حساب‌ها", party_rows()),
        ("فاکتورها", invoice_rows()),
    ])
