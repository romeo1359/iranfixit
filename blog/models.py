import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.text import slugify


def _slug(value):
    return slugify(value, allow_unicode=True).strip("-")


class Category(models.Model):
    name = models.CharField("نام دسته", max_length=100, unique=True)
    slug = models.SlugField("نامک", max_length=120, unique=True, allow_unicode=True)
    description = models.CharField("توضیح کوتاه", max_length=300, blank=True)
    seo_title = models.CharField("عنوان سئو", max_length=70, blank=True)
    seo_description = models.CharField("توضیح سئو", max_length=160, blank=True)
    is_active = models.BooleanField("فعال", default=True)
    sort_order = models.PositiveSmallIntegerField("ترتیب", default=0)
    created_at = models.DateTimeField("زمان ایجاد", auto_now_add=True)
    updated_at = models.DateTimeField("آخرین تغییر", auto_now=True)

    class Meta:
        ordering = ("sort_order", "name")
        verbose_name = "دسته وبلاگ"
        verbose_name_plural = "دسته‌های وبلاگ"

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = _slug(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Author(models.Model):
    name = models.CharField("نام نویسنده", max_length=120)
    slug = models.SlugField("نامک", max_length=140, unique=True, allow_unicode=True)
    title = models.CharField("عنوان تخصصی", max_length=120, blank=True)
    bio = models.TextField("معرفی نویسنده", blank=True, validators=[MaxLengthValidator(2000)])
    image = models.ImageField("تصویر نویسنده", upload_to="blog/authors/%Y/%m/", blank=True)
    is_active = models.BooleanField("فعال", default=True)
    created_at = models.DateTimeField("زمان ایجاد", auto_now_add=True)

    class Meta:
        ordering = ("name",)
        verbose_name = "نویسنده وبلاگ"
        verbose_name_plural = "نویسندگان وبلاگ"

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = _slug(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Tag(models.Model):
    name = models.CharField("برچسب", max_length=60, unique=True)
    slug = models.SlugField("نامک", max_length=80, unique=True, allow_unicode=True)

    class Meta:
        ordering = ("name",)
        verbose_name = "برچسب وبلاگ"
        verbose_name_plural = "برچسب‌های وبلاگ"

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = _slug(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Article(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "پیش‌نویس"
        REVIEW = "review", "در انتظار بازبینی"
        PUBLISHED = "published", "منتشرشده"
        ARCHIVED = "archived", "بایگانی‌شده"

    title = models.CharField("عنوان مقاله", max_length=180)
    slug = models.SlugField("نامک", max_length=200, unique=True, allow_unicode=True)
    category = models.ForeignKey(Category, verbose_name="دسته‌بندی", on_delete=models.PROTECT, related_name="articles")
    author = models.ForeignKey(Author, verbose_name="نویسنده", on_delete=models.PROTECT, related_name="articles")
    excerpt = models.CharField("خلاصه", max_length=320)
    body_html = models.TextField("متن مقاله")
    cover_image = models.ImageField("تصویر اصلی", upload_to="blog/covers/%Y/%m/", blank=True)
    cover_alt = models.CharField("متن جایگزین تصویر", max_length=180, blank=True)
    cover_caption = models.CharField("شرح تصویر", max_length=240, blank=True)
    reading_minutes = models.PositiveSmallIntegerField("زمان مطالعه (دقیقه)", default=1, validators=[MinValueValidator(1)])
    status = models.CharField("وضعیت", max_length=12, choices=Status.choices, default=Status.DRAFT, db_index=True)
    published_at = models.DateTimeField("زمان انتشار", null=True, blank=True, db_index=True)
    tags = models.ManyToManyField(Tag, verbose_name="برچسب‌ها", blank=True, related_name="articles")
    related_articles = models.ManyToManyField("self", verbose_name="مقاله‌های مرتبط", blank=True, symmetrical=False)
    related_device_models = models.ManyToManyField(
        "saas.PlatformCatalogItem", verbose_name="مدل‌های مرتبط از مخزن", blank=True,
        related_name="blog_related_articles",
        limit_choices_to={"item_type": "device_model"},
    )
    related_customer_issues = models.ManyToManyField(
        "saas.PlatformCatalogItem", verbose_name="عیب‌های مرتبط از مخزن", blank=True,
        related_name="blog_related_issue_articles",
        limit_choices_to={"item_type": "customer_issue"},
    )
    meta_title = models.CharField("عنوان متا", max_length=70, blank=True)
    meta_description = models.CharField("توضیح متا", max_length=160, blank=True)
    canonical_url = models.URLField("نشانی canonical", blank=True, max_length=500)
    focus_keyword = models.CharField("کلیدواژه اصلی", max_length=100, blank=True)
    source_repair_key = models.CharField(
        "کلید ناشناس تجربه تعمیر",
        max_length=64,
        unique=True,
        null=True,
        blank=True,
        editable=False,
        help_text="کلید هش‌شده برای جلوگیری از ثبت تکراری تجربه تعمیر؛ شناسه پذیرش ذخیره نمی‌شود.",
    )
    experience_topic_key = models.CharField(
        "کلید موضوع تجربهٔ مدل و عیب",
        max_length=64,
        unique=True,
        null=True,
        blank=True,
        editable=False,
        help_text="هش ناشناس مدل و عیب؛ برای اتصال تجربه‌های تأییدشده بدون نگهداری شناسهٔ پذیرش.",
    )
    secondary_keywords = models.JSONField("کلیدواژه‌های کمکی", default=list, blank=True)
    faqs = models.JSONField("پرسش‌های متداول", default=list, blank=True)
    allow_comments = models.BooleanField("پذیرش دیدگاه", default=True)
    view_count = models.PositiveBigIntegerField("بازدید", default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="ایجادکننده", on_delete=models.SET_NULL, null=True, blank=True, related_name="blog_articles_created")
    created_at = models.DateTimeField("زمان ایجاد", auto_now_add=True)
    updated_at = models.DateTimeField("آخرین ویرایش", auto_now=True)

    class Meta:
        ordering = ("-published_at", "-created_at")
        indexes = [
            models.Index(fields=("status", "published_at"), name="blog_pub_status_date_idx"),
            models.Index(fields=("category", "status", "published_at"), name="blog_category_pub_idx"),
        ]
        verbose_name = "مقاله وبلاگ"
        verbose_name_plural = "مقاله‌های وبلاگ"

    def clean(self):
        if self.secondary_keywords and (not isinstance(self.secondary_keywords, list) or not all(isinstance(x, str) for x in self.secondary_keywords)):
            raise ValidationError({"secondary_keywords": "کلیدواژه‌ها باید به‌شکل فهرست متنی باشند."})
        if self.faqs and (not isinstance(self.faqs, list) or not all(isinstance(x, dict) and x.get("question") and x.get("answer") for x in self.faqs)):
            raise ValidationError({"faqs": "پرسش‌های متداول باید فهرستی از سؤال و پاسخ باشند."})
        self.validate_experience_publication()

    def validate_experience_publication(self):
        if self.experience_topic_key and self.status == self.Status.PUBLISHED:
            from django.utils.html import strip_tags
            import re
            independent_workshops = RepairExperience.objects.filter(
                topic_key=self.experience_topic_key,
                status=RepairExperience.Status.APPROVED,
            ).values("workshop_key").distinct().count()
            word_count = len(re.findall(r"\w+", strip_tags(self.body_html or "")))
            if independent_workshops < 3 or word_count < 400:
                raise ValidationError({
                    "status": "انتشار صفحهٔ تجربه به حداقل سه گزارش تأییدشده از تعمیرگاه‌های مستقل و مقالهٔ تحریریهٔ حداقل ۴۰۰ واژه نیاز دارد."
                })

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = _slug(self.title)
        if self.status == self.Status.PUBLISHED and not self.published_at:
            self.published_at = timezone.now()
        from .sanitizer import sanitize_rich_text
        self.body_html = sanitize_rich_text(self.body_html)
        self.validate_experience_publication()
        super().save(*args, **kwargs)

    @property
    def is_public(self):
        return self.status == self.Status.PUBLISHED and self.published_at and self.published_at <= timezone.now()

    def __str__(self):
        return self.title


class Comment(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "در انتظار تأیید"
        APPROVED = "approved", "تأییدشده"
        SPAM = "spam", "هرزنامه"

    article = models.ForeignKey(Article, verbose_name="مقاله", on_delete=models.CASCADE, related_name="comments")
    name = models.CharField("نام", max_length=80)
    email = models.EmailField("ایمیل", blank=True)
    body = models.TextField("دیدگاه", validators=[MaxLengthValidator(3000)])
    status = models.CharField("وضعیت", max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    created_at = models.DateTimeField("زمان ثبت", auto_now_add=True, db_index=True)
    reviewed_at = models.DateTimeField("زمان بازبینی", null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="بازبین", on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "دیدگاه وبلاگ"
        verbose_name_plural = "دیدگاه‌های وبلاگ"

    def __str__(self):
        return f"{self.name} — {self.article.title}"


class RepairExperience(models.Model):
    """De-identified technical contribution tied to a successful tenant repair."""

    class Status(models.TextChoices):
        PENDING = "pending", "در انتظار بازبینی"
        APPROVED = "approved", "تأییدشده"
        REJECTED = "rejected", "ردشده"

    article = models.ForeignKey(Article, on_delete=models.SET_NULL, null=True, blank=True, related_name="repair_experiences")
    article_type = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="repair_experience_submissions")
    topic_key = models.CharField("کلید موضوع مدل و عیب", max_length=64, db_index=True)
    source_repair_key = models.CharField("کلید ناشناس پذیرش", max_length=64, unique=True, editable=False)
    workshop_key = models.CharField("کلید ناشناس تعمیرگاه", max_length=64, db_index=True, editable=False)
    workshop_name = models.CharField("نام تعمیرگاه مشارکت‌کننده", max_length=160, blank=True)
    answers = models.JSONField("پاسخ‌های نظرسنجی", default=list, blank=True)
    device_label = models.CharField("مدل دستگاه", max_length=180)
    issue_label = models.CharField("عنوان عیب", max_length=180)
    symptoms = models.TextField("نشانه‌های گزارش‌شده", max_length=1200)
    diagnosis = models.TextField("روش عیب‌یابی", max_length=3000)
    repair_steps = models.TextField("اقدام تعمیر", max_length=3000)
    parts_used = models.CharField("قطعهٔ مصرفی (اختیاری)", max_length=300, blank=True)
    outcome = models.TextField("نتیجهٔ تعمیر", max_length=1200)
    limitations = models.TextField("محدودیت یا نکتهٔ ایمنی", max_length=1200, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="blog_repair_experiences_submitted")
    submitted_at = models.DateTimeField(default=timezone.now, db_index=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="blog_repair_experiences_reviewed")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ("-submitted_at",)
        indexes = [models.Index(fields=("topic_key", "status"), name="blog_exp_topic_status_idx")]
        verbose_name = "تجربهٔ فنی تعمیر"
        verbose_name_plural = "تجربه‌های فنی تعمیر"

    def __str__(self):
        return f"{self.device_label} — {self.issue_label}"


class RepairExperienceQuestion(models.Model):
    """Platform-managed fixed-choice questions for workshop repair reports."""

    prompt = models.CharField("متن پرسش", max_length=220)
    choices = models.JSONField("گزینه‌های پاسخ", default=list)
    device_models = models.ManyToManyField(
        "saas.PlatformCatalogItem", verbose_name="مدل‌های هدف (خالی = همه مدل‌ها)", blank=True,
        related_name="repair_experience_questions",
        limit_choices_to={"item_type": "device_model"},
    )
    customer_issues = models.ManyToManyField(
        "saas.PlatformCatalogItem", verbose_name="عیب‌های هدف (خالی = همه عیوب)", blank=True,
        related_name="repair_experience_questions_for_issue",
        limit_choices_to={"item_type": "customer_issue"},
    )
    sort_order = models.PositiveSmallIntegerField("ترتیب", unique=True)
    updated_at = models.DateTimeField("آخرین ویرایش", auto_now=True)

    class Meta:
        ordering = ("sort_order",)
        verbose_name = "پرسش تجربه تعمیر"
        verbose_name_plural = "پرسش‌های تجربه تعمیر"

    def clean(self):
        if not isinstance(self.choices, list) or not 2 <= len(self.choices) <= 12:
            raise ValidationError({"choices": "برای هر پرسش ۲ تا ۱۲ پاسخ ثابت تعریف کنید."})
        normalized = [str(choice).strip() for choice in self.choices]
        if any(not choice or len(choice) > 180 for choice in normalized) or len(set(normalized)) != len(normalized):
            raise ValidationError({"choices": "گزینه‌ها باید غیرخالی، یکتا و حداکثر ۱۸۰ نویسه باشند."})
        self.choices = normalized

    def __str__(self):
        return f"{self.sort_order}. {self.prompt}"


class CustomerExperienceOpinion(models.Model):
    """Optional, consented customer opinion verified through a delivered repair."""

    class Status(models.TextChoices):
        PENDING = "pending", "در انتظار بازبینی"
        APPROVED = "approved", "تأییدشده"
        REJECTED = "rejected", "ردشده"

    article = models.ForeignKey(Article, on_delete=models.SET_NULL, null=True, blank=True, related_name="customer_experience_opinions")
    topic_key = models.CharField("کلید موضوع مدل و عیب", max_length=64, db_index=True)
    source_repair_key = models.CharField("کلید ناشناس پذیرش", max_length=64, unique=True, editable=False)
    device_label = models.CharField("مدل دستگاه", max_length=180)
    issue_label = models.CharField("عنوان عیب", max_length=180)
    body = models.TextField("نظر مشتری", max_length=1500)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    consented_at = models.DateTimeField(default=timezone.now)
    submitted_at = models.DateTimeField(default=timezone.now, db_index=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="blog_customer_experience_opinions_reviewed")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ("-submitted_at",)
        indexes = [models.Index(fields=("topic_key", "status"), name="blog_custexp_topic_status_idx")]
        verbose_name = "نظر تأییدشدهٔ مشتری"
        verbose_name_plural = "نظرهای مشتریان دربارهٔ تجربهٔ تعمیر"


class NewsletterSubscriber(models.Model):
    email = models.EmailField("ایمیل", unique=True)
    confirmation_token = models.UUIDField("توکن تأیید", default=uuid.uuid4, unique=True, editable=False)
    consented_at = models.DateTimeField("زمان رضایت", default=timezone.now)
    confirmed_at = models.DateTimeField("زمان تأیید", null=True, blank=True)
    confirmation_sent_at = models.DateTimeField("زمان آخرین ارسال تأیید", null=True, blank=True)
    unsubscribed_at = models.DateTimeField("زمان لغو", null=True, blank=True)

    class Meta:
        ordering = ("-consented_at",)
        verbose_name = "عضو خبرنامه"
        verbose_name_plural = "اعضای خبرنامه"

    def __str__(self):
        return self.email
