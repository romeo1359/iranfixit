from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

import jdatetime
from django.http import HttpResponseForbidden
from django.core.exceptions import ValidationError
from django.template.loader import get_template
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import timezone
from django.utils.safestring import mark_safe

from .forms import ArticleForm, CustomerExperienceOpinionForm, RepairExperienceForm
from .date_utils import format_jalali_date, parse_jalali_datetime
from .models import Article
from .sanitizer import sanitize_rich_text
from .services import _clean_public_contribution, repair_experience_source_key, repair_topic_key, submit_repair_experience
from .templatetags.blog_extras import digits_fa
from .views import manage_dashboard


class RichTextSanitizerTests(SimpleTestCase):
    def test_removes_executable_markup_and_unsafe_links(self):
        cleaned = sanitize_rich_text(
            '<p onclick="run()">Safe<script>alert(1)</script>'
            '<a href="javascript:alert(1)" onmouseover="run()">link</a></p>'
        )
        self.assertIn("Safe", cleaned)
        self.assertIn("link", cleaned)
        self.assertNotIn("script", cleaned.lower())
        self.assertNotIn("javascript:", cleaned.lower())
        self.assertNotIn("onclick", cleaned.lower())
        self.assertNotIn("onmouseover", cleaned.lower())


class BlogFormConfigurationTests(SimpleTestCase):
    def test_related_article_queryset_is_filterable_for_validation(self):
        with patch("blog.forms.Article.objects.exclude") as exclude:
            exclude.return_value.order_by.return_value.values_list.return_value.__getitem__.return_value = []
            field = ArticleForm().fields["related_articles"]
        self.assertFalse(field.queryset.query.is_sliced)

    def test_digits_filter_uses_persian_digits(self):
        self.assertEqual(digits_fa("123,456"), "۱۲۳,۴۵۶")

    def test_published_date_uses_project_jalali_picker_and_persian_date(self):
        with patch("blog.forms.Article.objects.exclude") as exclude:
            exclude.return_value.order_by.return_value.values_list.return_value.__getitem__.return_value = []
            form = ArticleForm()
        self.assertIn("data-jalali-datepicker", form.fields["published_date"].widget.attrs)
        self.assertNotIn("published_at", form.fields)

    def test_jalali_datetime_round_trip(self):
        parsed = parse_jalali_datetime("۱۴۰۵/۰۷/۱۵", "09:30")
        expected = jdatetime.date(1405, 7, 15).togregorian()
        self.assertEqual((parsed.year, parsed.month, parsed.day, parsed.hour, parsed.minute), (expected.year, expected.month, expected.day, 9, 30))
        self.assertEqual(format_jalali_date(parsed), "۱۴۰۵/۰۷/۱۵")


class BlogManagementAccessTests(SimpleTestCase):
    def test_authenticated_non_superuser_is_forbidden(self):
        request = RequestFactory().get("/blog/manage/")
        request.user = SimpleNamespace(is_authenticated=True, is_superuser=False)
        response = manage_dashboard(request)
        self.assertIsInstance(response, HttpResponseForbidden)

    def test_anonymous_user_is_redirected_to_platform_login(self):
        request = RequestFactory().get("/blog/manage/")
        request.user = SimpleNamespace(is_authenticated=False, is_superuser=False)
        response = manage_dashboard(request)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/saas-admin/login/", response["Location"])


class BlogLayoutRenderTests(SimpleTestCase):
    static_storage = override_settings(STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    })

    @static_storage
    def test_public_article_layout_renders_calendar_date_and_toc(self):
        request = RequestFactory().get("/blog/sample-article/")
        author = SimpleNamespace(slug="editor", name="نویسنده", title="ویراستار", image=None)
        category = SimpleNamespace(slug="guides", name="راهنما")
        article = SimpleNamespace(
            slug="sample-article", title="مقالهٔ آزمایشی", excerpt="خلاصهٔ مقاله", body_html=mark_safe("<h2>عنوان آزمایشی</h2><p>متن مقاله</p>"),
            cover_image=None, cover_alt="", cover_caption="", category=category, author=author,
            published_at=timezone.now(), reading_minutes=5, view_count=12, faqs=[], tags=SimpleNamespace(all=lambda: []),
            allow_comments=True,
        )
        html = get_template("blog/public/article.html").render({
            "request": request, "article": article, "comments": [], "related_articles": [],
            "previous_article": None, "next_article": None, "schema_json": "{}", "page_title": article.title,
            "meta_description": article.excerpt, "canonical_url": "http://testserver/blog/sample-article/",
            "app_version": "test",
        })
        self.assertIn("data-article-toc", html)
        self.assertIn("data-article-body", html)
        self.assertIn("۱۴۰", html)

    @static_storage
    def test_management_dashboard_reference_layout_renders(self):
        request = RequestFactory().get("/blog/manage/")
        request.user = SimpleNamespace(get_username=lambda: "platform-admin")
        html = get_template("blog/manage/dashboard.html").render({
            "request": request, "article_count": 0, "published_count": 0, "draft_count": 0,
            "pending_comments": 0, "subscriber_count": 0, "total_views": 0, "category_count": 0,
            "recent_articles": [], "category_stats": [], "top_articles": [], "manage_section": "dashboard",
            "app_version": "test",
        })
        self.assertIn("blog-dashboard-grid", html)
        self.assertIn("blog-empty-inline", html)


class RepairExperienceDynamicFormTests(SimpleTestCase):
    def test_form_accepts_partial_answers_for_a_scoped_question_set(self):
        from uuid import uuid4
        question = SimpleNamespace(pk=271, prompt="آیا تست تکمیلی انجام شد؟", choices=["بله", "خیر"])
        issue_id = str(uuid4())
        form = RepairExperienceForm(
            data={"issue_uuid": issue_id, "deidentified": "on", "question_271": "بله"},
            issue_choices=[(issue_id, "عیب نمایشگر")], questions=[question],
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["answers"], {"271": "بله"})

    def test_question_count_can_be_model_and_issue_specific(self):
        questions = [SimpleNamespace(pk=271, prompt="سؤال مدل", choices=["بله", "خیر"])]
        form = RepairExperienceForm(issue_choices=[("00000000-0000-0000-0000-000000000001", "عیب")], questions=questions)
        self.assertEqual([name for name in form.fields if name.startswith("question_")], ["question_271"])


class BlogEditorRegressionTests(SimpleTestCase):
    def test_editor_has_image_seo_and_faq_previews(self):
        template = (Path(__file__).resolve().parent.parent / "templates" / "blog" / "manage" / "article_form.html").read_text(encoding="utf-8")
        editor_js = (Path(__file__).resolve().parent / "static" / "blog" / "editor.js").read_text(encoding="utf-8")
        self.assertIn("data-cover-preview", template)
        self.assertIn("data-google-title", template)
        self.assertIn("data-faq-suggestions", template)
        self.assertIn("data-image-picker", editor_js)
        self.assertIn("makeSuggestions", editor_js)

    def test_blog_honeypot_fields_use_accessible_visually_hidden_class(self):
        stylesheet = (Path(__file__).resolve().parent / "static" / "blog" / "blog.css").read_text(encoding="utf-8")
        self.assertIn(".sr-only{position:absolute", stylesheet)

    def test_authenticated_public_header_renders_without_legacy_account_url(self):
        from django.template.loader import render_to_string
        from django.urls import resolve

        request = RequestFactory().get("/blog/")
        request.user = SimpleNamespace(is_authenticated=True)
        request.resolver_match = resolve("/blog/")
        rendered = render_to_string(
            "partials/public_header.html",
            {"request": request, "platform_branding": None},
        )
        self.assertIn('href="/account/"', rendered)

    def test_public_repair_tracking_uses_local_design_system_font(self):
        template = (Path(__file__).resolve().parent.parent / "templates" / "public_repair_tracking.html").read_text(encoding="utf-8")
        self.assertIn("repairs/css/design-system.css", template)
        self.assertIn("repairs/fonts/Vazirmatn[wght].woff2", template)
        self.assertIn("IranFixit Tracking", template)
        self.assertNotIn("partials/local_fonts.html", template)
        get_template("public_repair_tracking.html")


class RepairExperienceDraftTests(SimpleTestCase):
    def test_source_key_is_opaque_and_stable(self):
        first = repair_experience_source_key(schema_name="workshop-a", organization_id=7, repair_id=42)
        second = repair_experience_source_key(schema_name="workshop-a", organization_id=7, repair_id=42)
        other_tenant = repair_experience_source_key(schema_name="workshop-b", organization_id=7, repair_id=42)
        self.assertEqual(first, second)
        self.assertNotEqual(first, other_tenant)
        self.assertEqual(len(first), 64)
        self.assertNotIn("workshop-a", first)
        self.assertNotIn("workshop-a:7:42", first)

    def test_failed_or_unfinished_repairs_are_rejected(self):
        from types import SimpleNamespace

        repair = SimpleNamespace(pk=42, organization_id=7, repair_result="failed", status="done", device=SimpleNamespace())
        with self.assertRaises(ValidationError):
            submit_repair_experience.__wrapped__(
                repair=repair,
                actor=SimpleNamespace(pk=3),
                organization=SimpleNamespace(pk=7),
                schema_name="workshop-a",
                issue_uuid="issue-1",
                contribution={},
            )

    def test_successful_repair_must_be_delivered_before_experience_submission(self):
        from types import SimpleNamespace

        repair = SimpleNamespace(
            pk=42, organization_id=7, repair_result="success", status="done",
            device=SimpleNamespace(canonical_model_uuid="model-id"),
        )
        with self.assertRaises(ValidationError):
            submit_repair_experience.__wrapped__(
                repair=repair,
                actor=SimpleNamespace(pk=3),
                organization=SimpleNamespace(pk=7),
                schema_name="workshop-a",
                issue_uuid="issue-1",
            )

    def test_repair_page_cta_is_gated_and_submission_is_scoped_to_workshop(self):
        root = Path(__file__).resolve().parent.parent
        template = (root / "templates" / "repairs" / "detail.html").read_text(encoding="utf-8")
        views = (root / "blog" / "views.py").read_text(encoding="utf-8")
        self.assertIn("if can_submit_repair_experience", template)
        self.assertIn("@workshop_admin_required\n@require_http_methods([\"GET\", \"POST\"])\ndef submit_repair_experience", views)
        self.assertIn("organization_id=organization.pk", views)
        self.assertIn('repair.status != "delivered"', views)
        self.assertNotIn("repair.status != 'delivered'", template)

    def test_tracking_summary_displays_model_and_remaining_payable_amount(self):
        root = Path(__file__).resolve().parent.parent
        template = (root / "templates" / "repairs" / "customer_tracking_summary.html").read_text(encoding="utf-8")
        view = (root / "repairs" / "online_repair_views.py").read_text(encoding="utf-8")
        self.assertIn("device_model_image", template)
        self.assertIn("device_model_label", template)
        self.assertIn("invoice_payable|money_fa", template)
        self.assertIn('repair.repair_result == "success"', view)
        self.assertIn('and repair.status in {"done", "delivered"}', view)
        self.assertIn("not outsource_job", view)

    def test_experience_view_calls_service_without_name_collision(self):
        from . import views

        self.assertEqual(views.create_repair_experience_submission.__module__, "blog.services")
        self.assertIsNot(views.submit_repair_experience, views.create_repair_experience_submission)

    def test_successful_delivery_redirects_authorized_owner_to_experience_form(self):
        from types import SimpleNamespace
        from django.urls import reverse
        from repairs.repair_flow_views import _delivery_completion_response

        owner = SimpleNamespace(pk=5)
        organization = SimpleNamespace(pk=1, owner_id=owner.pk)
        request = SimpleNamespace(user=owner, organization=organization)
        repair = SimpleNamespace(pk=9, organization_id=organization.pk, repair_result="success", status="delivered")

        response = _delivery_completion_response(request, repair)
        self.assertEqual(response.url, reverse("blog:submit_repair_experience", args=[repair.pk]))

    def test_non_successful_delivery_keeps_the_existing_completion_page(self):
        from types import SimpleNamespace
        from repairs.repair_flow_views import _delivery_completion_response

        owner = SimpleNamespace(pk=5)
        organization = SimpleNamespace(pk=1, owner_id=owner.pk)
        request = SimpleNamespace(user=owner, organization=organization)
        repair = SimpleNamespace(pk=9, organization_id=organization.pk, repair_result="failed", status="delivered")

        response = _delivery_completion_response(request, repair)
        self.assertTrue(response.url.endswith("?delivery=complete"))

    def test_topic_key_is_model_and_fault_scoped(self):
        first = repair_topic_key(model_uuid="model-a", issue_uuid="issue-a")
        self.assertEqual(first, repair_topic_key(model_uuid="model-a", issue_uuid="issue-a"))
        self.assertNotEqual(first, repair_topic_key(model_uuid="model-b", issue_uuid="issue-a"))
        self.assertNotEqual(first, repair_topic_key(model_uuid="model-a", issue_uuid="issue-b"))
        self.assertEqual(len(first), 64)

    def test_public_contribution_redacts_contact_and_device_identifiers(self):
        cleaned = _clean_public_contribution(
            "مشتری 09120000000 و IMEI 123456789012345؛ mail: a@example.com",
            limit=500,
        )
        self.assertNotIn("09120000000", cleaned)
        self.assertNotIn("123456789012345", cleaned)
        self.assertNotIn("a@example.com", cleaned)
        self.assertIn("حذف شماره تماس", cleaned)

    def test_customer_opinion_requires_explicit_consent_and_valid_catalog_issue(self):
        choices = [("00000000-0000-0000-0000-000000000001", "تعویض نمایشگر")]
        form = CustomerExperienceOpinionForm({
            "issue_uuid": choices[0][0], "body": "تجربهٔ تعمیر خوب بود و دستگاه درست کار می‌کند.",
        }, issue_choices=choices)
        self.assertFalse(form.is_valid())
        form = CustomerExperienceOpinionForm({
            "issue_uuid": choices[0][0], "body": "تجربهٔ تعمیر خوب بود و دستگاه درست کار می‌کند.", "consent": "on",
        }, issue_choices=choices)
        self.assertTrue(form.is_valid())

    def test_repair_experience_form_requires_privacy_confirmation(self):
        from types import SimpleNamespace
        choices = [("00000000-0000-0000-0000-000000000001", "تعویض نمایشگر")]
        questions = [SimpleNamespace(pk=index, prompt=f"پرسش {index}", choices=["بله", "خیر"]) for index in range(1, 11)]
        data = {
            "issue_uuid": choices[0][0], "deidentified": "on",
            **{f"question_{index}": "بله" for index in range(1, 11)},
        }
        data.pop("deidentified")
        form = RepairExperienceForm(data, issue_choices=choices, questions=questions)
        self.assertFalse(form.is_valid())
        data["deidentified"] = "on"
        form = RepairExperienceForm(data, issue_choices=choices, questions=questions)
        self.assertTrue(form.is_valid())
        self.assertEqual(len(form.cleaned_data["answers"]), 10)

    def test_repair_experience_form_accepts_any_nonempty_subset_and_hides_article_type(self):
        from types import SimpleNamespace
        choices = [("00000000-0000-0000-0000-000000000001", "تعویض نمایشگر")]
        questions = [SimpleNamespace(pk=index, prompt=f"پرسش {index}", choices=["بله", "خیر"]) for index in range(1, 11)]
        data = {"issue_uuid": choices[0][0], "deidentified": "on", "question_3": "بله", "question_8": "خیر"}
        form = RepairExperienceForm(data, issue_choices=choices, questions=questions)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["answers"], {"3": "بله", "8": "خیر"})
        self.assertNotIn("article_type", form.fields)
        empty_data = {"issue_uuid": choices[0][0], "deidentified": "on"}
        self.assertFalse(RepairExperienceForm(empty_data, issue_choices=choices, questions=questions).is_valid())

    def test_new_experience_templates_compile(self):
        get_template("blog/repair_experience_form.html")
        get_template("blog/manage/experience_questions.html")
        get_template("blog/manage/experiences.html")
        get_template("repairs/customer_review_public.html")

    def test_repair_experience_form_guides_completion_and_shows_topic_keywords(self):
        template = (Path(__file__).resolve().parent.parent / "templates" / "blog" / "repair_experience_form.html").read_text(encoding="utf-8")
        self.assertIn("data-survey-question", template)
        self.assertIn("از ۱۰ پاسخ داده شده", template)
        self.assertIn("نوع مقاله را مدیر وبلاگ تعیین می‌کند", template)
        self.assertIn("data-questionnaire-ready", template)

    def test_platform_review_requires_article_category_before_approval(self):
        views = (Path(__file__).resolve().parent / "views.py").read_text(encoding="utf-8")
        management_template = (Path(__file__).resolve().parent.parent / "templates" / "blog" / "manage" / "experiences.html").read_text(encoding="utf-8")
        self.assertIn("برای تأیید تجربه، مدیر باید نوع مقالهٔ فعال را انتخاب کند", views)
        self.assertIn('name="article_type_id"', management_template)
        self.assertIn("تأیید و ثبت نوع مقاله", management_template)

    def test_reception_has_device_delete_image_summary_and_multi_device_confirmation(self):
        template = (Path(__file__).resolve().parent.parent / "templates" / "repairs" / "create.html").read_text(encoding="utf-8")
        self.assertIn("حذف این گوشی از پذیرش", template)
        self.assertIn("safeCatalogImage(row.image", template)
        self.assertIn("acceptance-confirm-devices", template)
        self.assertNotIn("اگر IMEI شناسایی نشد یا صفر است، برند و مدل باید از لیست کاتالوگ مرکزی انتخاب شود.", template)

    def test_experience_topic_cannot_publish_without_independent_evidence(self):
        from unittest.mock import patch
        article = Article(experience_topic_key="topic", status=Article.Status.PUBLISHED, body_html="واژه " * 450)
        with patch("blog.models.RepairExperience.objects.filter") as filtered:
            filtered.return_value.values.return_value.distinct.return_value.count.return_value = 0
            with self.assertRaises(ValidationError):
                article.validate_experience_publication()
        self.assertEqual(filtered.call_args.kwargs["status"], "approved")

    def test_article_template_separates_verified_workshop_and_customer_contributions(self):
        template = (Path(__file__).resolve().parent.parent / "templates" / "blog" / "public" / "article.html").read_text(encoding="utf-8")
        self.assertIn("تجربهٔ فنی تعمیرگاه‌ها", template)
        self.assertIn("تجربهٔ کاربران", template)
        self.assertNotIn("AggregateRating", template)
