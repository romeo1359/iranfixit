import hashlib
import re
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.crypto import salted_hmac

from saas.models import PlatformCatalogItem
from saas.services import public_schema_context

from .models import CustomerExperienceOpinion, RepairExperience, RepairExperienceQuestion


def repair_experience_source_key(*, schema_name, organization_id, repair_id):
    """Return a keyed, stable pseudonym; raw tenant and repair identifiers are not stored."""
    source = f"{schema_name}:{organization_id}:{repair_id}".encode("utf-8")
    return salted_hmac("blog.repair-experience.source", source.decode("utf-8"), algorithm="sha256").hexdigest()


def repair_topic_key(*, model_uuid, issue_uuid):
    """Stable topic identity for one canonical device model and one catalog fault."""
    value = f"{str(model_uuid).lower()}:{str(issue_uuid).lower()}".encode("utf-8")
    return hashlib.sha256(value).hexdigest()



def repair_experience_questions_for_topic(*, model_uuid, issue_uuid):
    """Return only questions configured for this canonical model/issue, plus general questions."""
    rows = list(
        RepairExperienceQuestion.objects.order_by("sort_order")
        .prefetch_related("device_models", "customer_issues")
    )
    model_uuid = str(model_uuid or "").lower()
    issue_uuid = str(issue_uuid or "").lower()
    eligible = []
    for question in rows:
        model_ids = {str(value).lower() for value in [item.canonical_id for item in question.device_models.all()]}
        issue_ids = {str(value).lower() for value in [item.canonical_id for item in question.customer_issues.all()]}
        if (not model_ids or model_uuid in model_ids) and (not issue_ids or issue_uuid in issue_ids):
            eligible.append(question)
    return eligible[:10]

def _clean_public_contribution(value, *, limit):
    text = "\n".join(line.strip() for line in str(value or "").splitlines()).strip()
    text = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[حذف ایمیل]", text)
    text = re.sub(r"(?<!\d)(?:09\d{2}[\s-]?\d{3}[\s-]?\d{4}|\+?98[\s-]?\d{10,12})(?!\d)", "[حذف شماره تماس]", text)
    text = re.sub(r"(?<!\d)\d(?:[\s-]?\d){9,15}(?!\d)", "[حذف شناسه یا شماره پذیرش]", text)
    return text[:limit]


@transaction.atomic
def submit_repair_experience(*, repair, actor, organization, schema_name, issue_uuid, contribution=None, answers=None, workshop_name=""):
    """Save one de-identified technical report and ensure one private topic draft exists."""
    if not organization or repair.organization_id != organization.pk:
        raise ValidationError("این پرونده متعلق به تعمیرگاه فعال نیست.")
    if repair.repair_result != "success" or repair.status != "delivered":
        raise ValidationError("ثبت تجربه فقط پس از تعمیر موفق و ثبت تحویل دستگاه مجاز است.")
    model_uuid = getattr(repair.device, "canonical_model_uuid", None)
    if not model_uuid:
        raise ValidationError("مدل این دستگاه به مدل canonical مخزن متصل نیست؛ ابتدا اطلاعات مخزن را تکمیل کنید.")

    issue_uuid = str(issue_uuid)
    source_key = repair_experience_source_key(
        schema_name=schema_name,
        organization_id=organization.pk,
        repair_id=repair.pk,
    )
    source_key = hashlib.sha256(f"{source_key}:{issue_uuid}".encode("utf-8")).hexdigest()
    workshop_key = salted_hmac(
        "blog.repair-experience.workshop", f"{schema_name}:{organization.pk}", algorithm="sha256"
    ).hexdigest()
    topic_key = repair_topic_key(model_uuid=model_uuid, issue_uuid=issue_uuid)
    if not repair.issue_costs.filter(canonical_issue_uuid=issue_uuid).exists():
        raise ValidationError("این عیب در فهرست عیوب همین پذیرش نیست.")

    with public_schema_context():
        questions = repair_experience_questions_for_topic(model_uuid=model_uuid, issue_uuid=issue_uuid)
        if not questions:
            raise ValidationError("برای مدل و عیب انتخاب‌شده پرسش فعالی تعریف نشده است؛ با مدیر سامانه تماس بگیرید.")
        answers = answers or {}
        question_ids = {str(question.pk) for question in questions}
        if not set(answers).issubset(question_ids):
            raise ValidationError("یکی از پرسش‌ها دیگر فعال نیست؛ فرم را تازه‌سازی و دوباره تکمیل کنید.")
        answer_rows = []
        answers_by_position = []
        for question in questions:
            answer = str(answers.get(str(question.pk), "")).strip()
            if answer and answer not in question.choices:
                raise ValidationError("یکی از پاسخ‌ها دیگر در گزینه‌های معتبر نیست؛ فرم را تازه‌سازی کنید.")
            answers_by_position.append(answer)
            if answer:
                answer_rows.append({"question": question.prompt, "answer": answer})
        if not answer_rows:
            raise ValidationError("برای ثبت تجربه، دست‌کم به یک پرسش پاسخ دهید.")
        # Keep historical structured columns populated for compatibility with existing reports.
        answers_text = [_clean_public_contribution(answer, limit=180) for answer in answers_by_position]
        answers_text.extend([""] * (10 - len(answers_text)))
        clean_values = {
            "symptoms": answers_text[0],
            "diagnosis": "؛ ".join(value for value in answers_text[1:4] if value),
            "repair_steps": "؛ ".join(value for value in answers_text[4:7] if value),
            "parts_used": answers_text[4][:300],
            "outcome": "؛ ".join(value for value in answers_text[7:9] if value),
            "limitations": answers_text[9],
        }
        clean_values = {key: value[:limit] for (key, value), limit in zip(clean_values.items(), (1200, 3000, 3000, 300, 1200, 1200))}
        catalog_model = PlatformCatalogItem.objects.filter(
            canonical_id=model_uuid, item_type="device_model", is_active=True,
        ).select_related("parent").first()
        catalog_issue = PlatformCatalogItem.objects.filter(
            canonical_id=issue_uuid, item_type="customer_issue", is_active=True,
        ).first()
        if not catalog_model or not catalog_issue:
            raise ValidationError("مدل یا عیب انتخاب‌شده در مخزن فعال و معتبر نیست.")
        model_label = " ".join(filter(None, [getattr(catalog_model.parent, "name", ""), catalog_model.name]))[:180]
        issue_label = catalog_issue.name[:180]
        experience, created = RepairExperience.objects.get_or_create(
            source_repair_key=source_key,
            defaults={
                # An editor must explicitly attach each workshop report to an
                # admin-authored article during moderation.
                "article": None,
                "topic_key": topic_key,
                "workshop_key": workshop_key,
                "workshop_name": " ".join(str(workshop_name or "").split())[:160],
                "answers": answer_rows,
                "device_label": model_label,
                "issue_label": issue_label,
                **clean_values,
                "submitted_by": actor,
                "status": RepairExperience.Status.PENDING,
            },
        )
        return None, experience, created


@transaction.atomic
def record_customer_experience_opinion(*, repair, organization, schema_name, issue_uuid, body):
    """Persist a consented opinion only when submitted through a delivered repair portal."""
    if not organization or repair.organization_id != organization.pk:
        raise ValidationError("این پرونده متعلق به تعمیرگاه فعال نیست.")
    if repair.status != "delivered" or repair.repair_result != "success":
        raise ValidationError("ثبت نظر عمومی فقط برای تعمیر موفق و تحویل‌شده امکان‌پذیر است.")
    model_uuid = getattr(repair.device, "canonical_model_uuid", None)
    issue_uuid = str(issue_uuid or "")
    if not model_uuid or not issue_uuid or not repair.issue_costs.filter(canonical_issue_uuid=issue_uuid).exists():
        raise ValidationError("مدل یا عیب انتخاب‌شده با این پذیرش تطبیق ندارد.")
    clean_body = _clean_public_contribution(body, limit=1500)
    if len(clean_body) < 15:
        raise ValidationError("متن نظر پس از حذف اطلاعات حساس کوتاه‌تر از حد مجاز است.")
    source_key = repair_experience_source_key(
        schema_name=schema_name,
        organization_id=organization.pk,
        repair_id=repair.pk,
    )
    topic_key = repair_topic_key(model_uuid=model_uuid, issue_uuid=issue_uuid)
    with public_schema_context():
        catalog_model = PlatformCatalogItem.objects.filter(
            canonical_id=model_uuid, item_type="device_model", is_active=True,
        ).select_related("parent").first()
        catalog_issue = PlatformCatalogItem.objects.filter(
            canonical_id=issue_uuid, item_type="customer_issue", is_active=True,
        ).first()
        if not catalog_model or not catalog_issue:
            raise ValidationError("مدل یا عیب مخزن برای این نظر معتبر نیست.")
        model_label = " ".join(filter(None, [getattr(catalog_model.parent, "name", ""), catalog_model.name]))[:180]
        opinion, created = CustomerExperienceOpinion.objects.get_or_create(
            source_repair_key=source_key,
            defaults={
                # The editor selects the destination article during moderation.
                "article": None,
                "topic_key": topic_key,
                "device_label": model_label,
                "issue_label": catalog_issue.name[:180],
                "body": clean_body,
                "status": CustomerExperienceOpinion.Status.PENDING,
            },
        )
        return opinion, created
