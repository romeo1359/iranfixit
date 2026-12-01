import json
from datetime import time

from django import forms
from django.db.models import Q
from django.utils import timezone

from saas.models import PlatformCatalogItem

from .models import Article, Author, Category, Comment
from .date_utils import format_jalali_date, parse_jalali_datetime
from .sanitizer import sanitize_rich_text


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ("name", "slug", "description", "seo_title", "seo_description", "sort_order", "is_active")
        widgets = {
            "description": forms.Textarea(attrs={"rows": 2}),
            "seo_description": forms.Textarea(attrs={"rows": 2}),
        }


class AuthorForm(forms.ModelForm):
    class Meta:
        model = Author
        fields = ("name", "slug", "title", "bio", "image", "is_active")
        widgets = {"bio": forms.Textarea(attrs={"rows": 3})}


class ArticleForm(forms.ModelForm):
    related_device_models = forms.ModelMultipleChoiceField(
        queryset=PlatformCatalogItem.objects.none(), required=False,
        widget=forms.MultipleHiddenInput, label="مدل‌های مرتبط از مخزن",
    )
    related_customer_issues = forms.ModelMultipleChoiceField(
        queryset=PlatformCatalogItem.objects.none(), required=False,
        widget=forms.MultipleHiddenInput, label="عیب‌های مرتبط از مخزن",
    )
    published_date = forms.CharField(
        label="تاریخ انتشار شمسی",
        required=False,
        widget=forms.TextInput(attrs={
            "data-jalali-datepicker": "",
            "placeholder": "انتخاب از تقویم شمسی",
            "inputmode": "numeric",
            "autocomplete": "off",
        }),
    )
    published_time = forms.TimeField(
        label="ساعت انتشار",
        required=False,
        input_formats=("%H:%M",),
        widget=forms.TimeInput(attrs={"type": "time", "dir": "ltr"}, format="%H:%M"),
    )
    secondary_keywords = forms.CharField(
        label="کلیدواژه‌های کمکی",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "هر کلیدواژه را با ویرگول جدا کنید"}),
    )
    faqs = forms.JSONField(
        label="پرسش‌های متداول (JSON)", required=False,
        widget=forms.Textarea(attrs={"rows": 5, "dir": "ltr", "placeholder": '[{"question":"...","answer":"..."}]'}),
    )

    class Meta:
        model = Article
        fields = (
            "title", "slug", "category", "author", "excerpt", "body_html", "cover_image",
            "cover_alt", "cover_caption", "reading_minutes", "status", "tags",
            "related_articles", "related_device_models", "related_customer_issues", "meta_title", "meta_description", "canonical_url", "focus_keyword",
            "secondary_keywords", "faqs", "allow_comments",
        )
        widgets = {
            "excerpt": forms.Textarea(attrs={"rows": 2}),
            "body_html": forms.Textarea(attrs={"rows": 14}),
            "meta_description": forms.Textarea(attrs={"rows": 2}),
            "tags": forms.CheckboxSelectMultiple(),
            "related_articles": forms.SelectMultiple(attrs={"size": 5}),
            "related_device_models": forms.MultipleHiddenInput(),
            "related_customer_issues": forms.MultipleHiddenInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["slug"].required = False
        self.order_fields([
            "title", "slug", "category", "author", "excerpt", "cover_image", "cover_alt", "cover_caption",
            "reading_minutes", "status", "published_date", "published_time", "related_device_models", "related_customer_issues", "tags", "related_articles",
            "body_html", "meta_title", "meta_description", "canonical_url", "focus_keyword",
            "secondary_keywords", "faqs", "allow_comments",
        ])
        self.fields["published_date"].help_text = "تاریخ بر اساس تقویم شمسی پروژه ذخیره می‌شود."
        self.fields["published_time"].help_text = "ساعت محلی سامانه؛ در صورت خالی‌بودن ۰۰:۰۰ در نظر گرفته می‌شود."
        if self.instance.pk and self.instance.published_at:
            local_published_at = timezone.localtime(self.instance.published_at)
            self.initial["published_date"] = format_jalali_date(local_published_at)
            self.initial["published_time"] = local_published_at.strftime("%H:%M")
        self.fields["related_device_models"].queryset = PlatformCatalogItem.objects.filter(item_type="device_model", is_active=True)
        self.fields["related_customer_issues"].queryset = PlatformCatalogItem.objects.filter(item_type="customer_issue", is_active=True)
        self.fields["category"].queryset = Category.objects.filter(is_active=True).order_by("sort_order", "name")
        self.fields["author"].queryset = Author.objects.filter(is_active=True).order_by("name")
        if self.instance.pk:
            if self.instance.category_id:
                self.fields["category"].queryset = Category.objects.filter(Q(is_active=True) | Q(pk=self.instance.category_id)).order_by("sort_order", "name")
            if self.instance.author_id:
                self.fields["author"].queryset = Author.objects.filter(Q(is_active=True) | Q(pk=self.instance.author_id)).order_by("name")
        related_ids = list(
            Article.objects.exclude(pk=self.instance.pk).order_by("-updated_at").values_list("pk", flat=True)[:200]
        )
        if self.instance.pk:
            related_ids.extend(self.instance.related_articles.values_list("pk", flat=True)[:50])
        self.fields["related_articles"].queryset = Article.objects.filter(pk__in=set(related_ids)).order_by("-updated_at")
        if self.instance.pk:
            self.initial["secondary_keywords"] = ", ".join(self.instance.secondary_keywords or [])
            self.initial["faqs"] = json.dumps(self.instance.faqs or [], ensure_ascii=False, indent=2)

    def catalog_initial_payload(self):
        payload = {}
        for field_name, item_type in (("related_device_models", "device_model"), ("related_customer_issues", "customer_issue")):
            if self.is_bound:
                ids = self.data.getlist(field_name)
            elif self.instance.pk:
                ids = getattr(self.instance, field_name).values_list("pk", flat=True)
            else:
                ids = []
            rows = PlatformCatalogItem.objects.filter(pk__in=ids, item_type=item_type).select_related("parent")
            payload[field_name] = [
                {"id": row.pk, "name": row.name, "parent": row.parent.name if row.parent_id else row.parent_name}
                for row in rows
            ]
        return payload

    def clean_secondary_keywords(self):
        raw = self.cleaned_data.get("secondary_keywords", "")
        values = [part.strip() for part in raw.replace("\n", ",").split(",") if part.strip()]
        return list(dict.fromkeys(values))[:30]

    def clean_faqs(self):
        value = self.cleaned_data.get("faqs") or []
        if not isinstance(value, list):
            raise forms.ValidationError("مقدار باید یک فهرست JSON باشد.")
        if len(value) > 20:
            raise forms.ValidationError("حداکثر ۲۰ سؤال مجاز است.")
        cleaned = []
        for row in value:
            if not isinstance(row, dict):
                raise forms.ValidationError("هر ردیف باید شامل question و answer باشد.")
            question = str(row.get("question", "")).strip()[:240]
            answer = str(row.get("answer", "")).strip()[:1200]
            if bool(question) != bool(answer):
                raise forms.ValidationError("برای هر سؤال، پاسخ هم لازم است.")
            if question and answer:
                cleaned.append({"question": question, "answer": answer})
        return cleaned

    def clean_body_html(self):
        value = sanitize_rich_text(self.cleaned_data.get("body_html", ""))
        if len(value) < 40:
            raise forms.ValidationError("متن مقاله را کامل‌تر وارد کنید.")
        return value

    def clean_published_date(self):
        value = self.cleaned_data.get("published_date", "").strip()
        if value:
            # Validate here so malformed Jalali dates attach to the date field.
            parse_jalali_datetime(value, "00:00")
        return value

    def clean(self):
        cleaned = super().clean()
        title = cleaned.get("title", "").strip()
        if title and not cleaned.get("slug"):
            from django.utils.text import slugify
            cleaned["slug"] = slugify(title, allow_unicode=True).strip("-")
            if not cleaned["slug"]:
                self.add_error("title", "برای ساخت نامک، عنوان باید شامل حروف یا عدد باشد.")
        date_value = cleaned.get("published_date")
        if date_value:
            clock_value = cleaned.get("published_time") or time.min
            try:
                cleaned["published_at"] = parse_jalali_datetime(date_value, clock_value.strftime("%H:%M"))
            except forms.ValidationError as exc:
                self.add_error("published_date", exc)
        elif cleaned.get("status") == Article.Status.PUBLISHED:
            cleaned["published_at"] = timezone.now()
        else:
            cleaned["published_at"] = None
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.published_at = self.cleaned_data.get("published_at")
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class CommentForm(forms.ModelForm):
    website = forms.CharField(required=False, widget=forms.HiddenInput())

    class Meta:
        model = Comment
        fields = ("name", "email", "body")
        widgets = {
            "name": forms.TextInput(attrs={"autocomplete": "name", "maxlength": 80}),
            "email": forms.EmailInput(attrs={"autocomplete": "email"}),
            "body": forms.Textarea(attrs={"rows": 4, "maxlength": 3000}),
        }

    def clean_website(self):
        value = self.cleaned_data.get("website", "")
        if value:
            raise forms.ValidationError("درخواست معتبر نیست.")
        return value

    def clean_body(self):
        return self.cleaned_data["body"].strip()


class RepairExperienceForm(forms.Form):
    issue_uuid = forms.UUIDField(label="عیب اصلی", widget=forms.Select())
    deidentified = forms.BooleanField(label="تأیید می‌کنم متن شامل نام، شماره تماس، IMEI، شماره پذیرش یا اطلاعات مشتری نیست.")

    def __init__(self, *args, issue_choices=(), questions=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["issue_uuid"].widget.choices = issue_choices
        self.question_rows = list(questions)
        for question in self.question_rows:
            self.fields[f"question_{question.pk}"] = forms.ChoiceField(
                label=question.prompt,
                required=False,
                choices=[(choice, choice) for choice in question.choices],
                widget=forms.RadioSelect,
            )

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("issue_uuid"):
            self.add_error("issue_uuid", "یک عیب از همین پذیرش انتخاب کنید.")
        if not cleaned.get("deidentified"):
            self.add_error("deidentified", "برای ارسال تجربهٔ بی‌نام، تأیید حذف اطلاعات شخصی لازم است.")
        if not self.question_rows:
            raise forms.ValidationError("برای مدل و عیب انتخاب‌شده پرسش فعالی تعریف نشده است؛ مدیر سامانه باید پرسش‌نامه را تنظیم کند.")
        cleaned["answers"] = {
            str(question.pk): cleaned.get(f"question_{question.pk}", "")
            for question in self.question_rows
            if cleaned.get(f"question_{question.pk}", "")
        }
        if not cleaned["answers"]:
            raise forms.ValidationError("برای ثبت تجربه، دست‌کم به یک پرسش پاسخ دهید؛ پاسخ به بقیه پرسش‌ها اختیاری است.")
        return cleaned


class RepairExperienceQuestionForm(forms.Form):
    device_models = forms.ModelMultipleChoiceField(
        queryset=PlatformCatalogItem.objects.none(), required=False,
        widget=forms.MultipleHiddenInput,
        label="مدل‌های هدف",
    )
    customer_issues = forms.ModelMultipleChoiceField(
        queryset=PlatformCatalogItem.objects.none(), required=False,
        widget=forms.MultipleHiddenInput,
        label="عیب‌های هدف",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["device_models"].queryset = PlatformCatalogItem.objects.filter(item_type="device_model", is_active=True)
        self.fields["customer_issues"].queryset = PlatformCatalogItem.objects.filter(item_type="customer_issue", is_active=True)
        self.order_fields(("prompt", "choices_text", "device_models", "customer_issues"))

    prompt = forms.CharField(label="پرسش", max_length=220)
    choices_text = forms.CharField(
        label="گزینه‌های ثابت پاسخ (هر گزینه در یک خط)",
        widget=forms.Textarea(attrs={"rows": 5}),
    )

    def clean_prompt(self):
        return " ".join(self.cleaned_data["prompt"].split())

    def clean_choices_text(self):
        choices = list(dict.fromkeys(" ".join(row.split()) for row in self.cleaned_data["choices_text"].splitlines() if row.strip()))
        if not 2 <= len(choices) <= 12:
            raise forms.ValidationError("برای هر پرسش ۲ تا ۱۲ گزینه یکتا وارد کنید.")
        if any(len(choice) > 180 for choice in choices):
            raise forms.ValidationError("هر گزینه حداکثر ۱۸۰ نویسه باشد.")
        return choices


class CustomerExperienceOpinionForm(forms.Form):
    issue_uuid = forms.UUIDField(label="عیب مرتبط", widget=forms.Select())
    body = forms.CharField(label="تجربهٔ شما دربارهٔ همین عیب", max_length=1500, widget=forms.Textarea(attrs={"rows": 3}))
    consent = forms.BooleanField(label="با انتشار بی‌نام این نظر پس از بازبینی موافقم.")

    def __init__(self, *args, issue_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["issue_uuid"].widget.choices = issue_choices

    def clean_body(self):
        body = " ".join(self.cleaned_data["body"].split())
        if len(body) < 15:
            raise forms.ValidationError("نظر را کمی کامل‌تر بنویسید (حداقل ۱۵ نویسه).")
        return body
