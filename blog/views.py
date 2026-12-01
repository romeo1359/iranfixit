import hashlib
import json
import logging
import uuid
from datetime import timedelta
from smtplib import SMTPException

from django.conf import settings
from django.contrib import messages
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db import connection, transaction
from django.db.models import Count, F, Q, Sum
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST
from django.core.cache import cache

from saas.decorators import platform_admin_required, workshop_admin_required
from saas.services import public_schema_context
from saas.models import PlatformCatalogItem

from .forms import ArticleForm, AuthorForm, CategoryForm, CommentForm, RepairExperienceForm, RepairExperienceQuestionForm
from .models import Article, Author, Category, Comment, CustomerExperienceOpinion, NewsletterSubscriber, RepairExperience, RepairExperienceQuestion, Tag
from .services import submit_repair_experience as create_repair_experience_submission, repair_experience_questions_for_topic


PAGE_SIZE = 12
logger = logging.getLogger(__name__)


@workshop_admin_required
@require_http_methods(["GET", "POST"])
def submit_repair_experience(request, repair_id):
    """Collect a structured technical report from an authorized workshop manager."""
    from repairs.models import Repair
    from billing.models import Invoice

    organization = getattr(request, "organization", None)
    if not organization:
        raise Http404
    repair = get_object_or_404(
        Repair.objects.select_related("device"),
        pk=repair_id,
        organization_id=organization.pk,
    )
    if repair.repair_result != "success" or repair.status != "delivered":
        messages.error(request, "ثبت تجربه فقط پس از تعمیر موفق و ثبت تحویل دستگاه امکان‌پذیر است.")
        return redirect("repairs:detail", repair_id=repair.pk)
    issue_choices = list(dict.fromkeys(
        (str(issue_uuid), title)
        for issue_uuid, title in repair.issue_costs.exclude(canonical_issue_uuid__isnull=True)
        .order_by("id").values_list("canonical_issue_uuid", "title")[:12]
        if issue_uuid
    ))
    if not issue_choices:
        messages.error(request, "برای عیب این پذیرش پیوند معتبر مخزن ثبت نشده است؛ ابتدا عیب را به مخزن مرکزی متصل کنید.")
        return redirect("repairs:detail", repair_id=repair.pk)

    device_label = " ".join(filter(None, [repair.device.brand, repair.device.marketing_name or repair.device.model])).strip()
    has_final_invoice = Invoice.objects.filter(repair_id=repair.pk).exists()
    requested_issue = (request.POST.get("issue_uuid") if request.method == "POST" else "") or (issue_choices[0][0] if issue_choices else "")
    valid_issue_ids = {value for value, _label in issue_choices}
    if requested_issue not in valid_issue_ids:
        requested_issue = issue_choices[0][0] if issue_choices else ""
    with public_schema_context():
        survey_questions = repair_experience_questions_for_topic(
            model_uuid=getattr(repair.device, "canonical_model_uuid", ""),
            issue_uuid=requested_issue,
        ) if requested_issue else []
    form = RepairExperienceForm(
        request.POST or None,
        issue_choices=issue_choices,
        questions=survey_questions,
        initial={"issue_uuid": requested_issue},
    )
    if request.method == "POST" and form.is_valid():
        try:
            article, experience, created = create_repair_experience_submission(
                repair=repair,
                actor=request.user,
                organization=organization,
                schema_name=getattr(connection, "schema_name", "public"),
                issue_uuid=form.cleaned_data["issue_uuid"],
                answers=form.cleaned_data["answers"],
                workshop_name=(getattr(organization, "name", "") or getattr(organization, "display_name", "") or "تعمیرگاه همکار"),
            )
        except ValidationError as exc:
            logger.warning(
                "Repair experience submission rejected by validation",
                extra={"repair_id": repair.pk, "organization_id": organization.pk, "error": str(exc)},
            )
            form.add_error(None, exc)
        else:
            if created:
                owner = getattr(organization, "owner", None)
                owner_profile = getattr(owner, "saas_profile", None) if owner else None
                owner_name = (owner.get_full_name() if owner else "") or getattr(owner_profile, "full_name", "") or (getattr(owner, "username", "") if owner else "") or getattr(request.user, "get_full_name", lambda: "")() or "مالک تعمیرگاه"
                answered_count = len(form.cleaned_data["answers"])
                messages.success(
                    request,
                    f"{owner_name} عزیز، شما {answered_count} سؤال از {len(survey_questions)} سؤال را پاسخ دادید. تجربه برای بازبینی تحریریه ثبت شد و تا تأیید منتشر نمی‌شود.",
                )
            else:
                messages.info(request, "تجربهٔ این پذیرش قبلاً ثبت شده است؛ از ثبت تکراری جلوگیری شد.")
            return redirect("repairs:detail", repair_id=repair.pk)
    elif request.method == "POST":
        logger.info(
            "Repair experience form is invalid",
            extra={
                "repair_id": repair.pk,
                "organization_id": organization.pk,
                "invalid_fields": sorted(form.errors.keys()),
            },
        )
    return render(request, "blog/repair_experience_form.html", {
        "form": form,
        "repair": repair,
        "survey_fields": [(question, form[f"question_{question.pk}"]) for question in survey_questions if f"question_{question.pk}" in form.fields],
        "issue_choices": issue_choices,
        "device_label": device_label,
        "has_final_invoice": has_final_invoice,
        "survey_questions": survey_questions,
        "questionnaire_ready": bool(survey_questions),
        "survey_total": len(survey_questions),
        "experience_questions_url": reverse("blog:repair_experience_questions", kwargs={"repair_id": repair.pk}),
        "page_title": "ثبت تجربهٔ فنی تعمیر",
        "meta_description": "ثبت تجربه فنی بی‌نام پس از تعمیر موفق برای بازبینی تحریریه.",
        "canonical_url": request.build_absolute_uri(),
        "noindex": True,
    })


@workshop_admin_required
@require_http_methods(["GET"])
def repair_experience_questions(request, repair_id):
    from repairs.models import Repair
    organization = getattr(request, "organization", None)
    if not organization:
        raise Http404
    repair = get_object_or_404(Repair.objects.select_related("device"), pk=repair_id, organization_id=organization.pk)
    issue_uuid = (request.GET.get("issue") or "").strip()
    if not issue_uuid or not repair.issue_costs.filter(canonical_issue_uuid=issue_uuid).exists():
        return JsonResponse({"results": []}, status=400)
    with public_schema_context():
        questions = repair_experience_questions_for_topic(
            model_uuid=getattr(repair.device, "canonical_model_uuid", ""), issue_uuid=issue_uuid,
        )
        payload = [{"id": row.pk, "prompt": row.prompt, "choices": row.choices} for row in questions]
    return JsonResponse({"results": payload})


def _public_articles():
    return Article.objects.filter(
        status=Article.Status.PUBLISHED,
        published_at__lte=timezone.now(),
        category__is_active=True,
        author__is_active=True,
    ).select_related("category", "author").prefetch_related("tags")


def _listing(request, *, category=None, author=None):
    articles = _public_articles()
    title = "وبلاگ ایران فیکسیت"
    description = "راهنمای تعمیر موبایل، مدیریت تعمیرگاه، نگهداری گوشی و تجربه‌های کاربردی ایران فیکسیت."
    if category:
        articles = articles.filter(category=category)
        title = category.seo_title or f"مطالب {category.name} | وبلاگ ایران فیکسیت"
        description = category.seo_description or category.description or description
    if author:
        articles = articles.filter(author=author)
        title = f"مقاله‌های {author.name} | وبلاگ ایران فیکسیت"
        description = author.bio or description
    query = (request.GET.get("q") or "").strip()[:100]
    if query:
        articles = articles.filter(Q(title__icontains=query) | Q(excerpt__icontains=query) | Q(focus_keyword__icontains=query))
    page_obj = Paginator(articles, PAGE_SIZE).get_page(request.GET.get("page"))
    if category:
        canonical_path = reverse("blog:category", kwargs={"slug": category.slug})
    elif author:
        canonical_path = reverse("blog:author", kwargs={"slug": author.slug})
    else:
        canonical_path = reverse("blog:index")
    canonical = request.build_absolute_uri(canonical_path)
    return render(request, "blog/public/list.html", {
        "articles": page_obj.object_list,
        "page_obj": page_obj,
        "categories": Category.objects.filter(is_active=True).order_by("sort_order", "name"),
        "selected_category": category,
        "selected_author": author,
        "search_query": query,
        "page_title": title,
        "meta_description": description[:160],
        "canonical_url": canonical,
        "noindex": bool(query or page_obj.number > 1 or not page_obj.paginator.count),
    })


def _safe_next(request, fallback):
    candidate = (request.POST.get("next") or "").strip()
    if candidate and url_has_allowed_host_and_scheme(candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return candidate
    return fallback


def index(request):
    return _listing(request)


def category_detail(request, slug):
    category = get_object_or_404(Category, slug=slug, is_active=True)
    return _listing(request, category=category)


def author_detail(request, slug):
    author = get_object_or_404(Author, slug=slug, is_active=True)
    return _listing(request, author=author)


def article_detail(request, slug):
    article = get_object_or_404(
        _public_articles().prefetch_related("related_articles", "related_articles__category", "related_articles__author", "related_device_models", "related_customer_issues"),
        slug=slug,
    )
    comments = article.comments.filter(status=Comment.Status.APPROVED).only("name", "body", "created_at")[:50]
    repair_experiences = article.repair_experiences.filter(status=RepairExperience.Status.APPROVED).only(
        "device_label", "issue_label", "symptoms", "diagnosis", "repair_steps", "parts_used", "outcome", "limitations", "submitted_at", "workshop_name", "answers"
    )[:20]
    customer_opinions = article.customer_experience_opinions.filter(status=CustomerExperienceOpinion.Status.APPROVED).only(
        "body", "submitted_at"
    )[:30]
    related_rows = list(article.related_articles.filter(
        status=Article.Status.PUBLISHED,
        published_at__lte=timezone.now(),
        category__is_active=True,
        author__is_active=True,
    ).exclude(pk=article.pk).select_related("category", "author")[:4])
    if len(related_rows) < 3:
        related_rows += list(
            _public_articles().filter(category=article.category).exclude(pk=article.pk).exclude(pk__in=[row.pk for row in related_rows]).order_by("-published_at")[:3 - len(related_rows)]
        )
    Article.objects.filter(pk=article.pk).update(view_count=F("view_count") + 1)
    schema = {
        "@context": "https://schema.org",
        "@type": "BlogPosting",
        "headline": article.title,
        "description": article.meta_description or article.excerpt,
        "datePublished": article.published_at.isoformat(),
        "dateModified": article.updated_at.isoformat(),
        "inLanguage": "fa-IR",
        "mainEntityOfPage": request.build_absolute_uri(),
        "author": {"@type": "Person", "name": article.author.name, "url": request.build_absolute_uri(reverse("blog:author", kwargs={"slug": article.author.slug}))},
        "publisher": {"@type": "Organization", "name": "ایران فیکسیت", "url": request.build_absolute_uri("/")},
    }
    if article.cover_image:
        schema["image"] = request.build_absolute_uri(article.cover_image.url)
    canonical = article.canonical_url or request.build_absolute_uri(reverse("blog:article", kwargs={"slug": article.slug}))
    breadcrumb_schema = {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "خانه", "item": request.build_absolute_uri("/")},
            {"@type": "ListItem", "position": 2, "name": "وبلاگ", "item": request.build_absolute_uri(reverse("blog:index"))},
            {"@type": "ListItem", "position": 3, "name": article.category.name, "item": request.build_absolute_uri(reverse("blog:category", kwargs={"slug": article.category.slug}))},
            {"@type": "ListItem", "position": 4, "name": article.title, "item": canonical},
        ],
    }
    schema_json = json.dumps({
        "@context": "https://schema.org",
        "@graph": [{key: value for key, value in schema.items() if key != "@context"}, breadcrumb_schema],
    }, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    previous_article = _public_articles().filter(published_at__lt=article.published_at).order_by("-published_at").first()
    next_article = _public_articles().filter(published_at__gt=article.published_at).order_by("published_at").first()
    return render(request, "blog/public/article.html", {
        "article": article,
        "comments": comments,
        "repair_experiences": repair_experiences,
        "customer_experience_opinions": customer_opinions,
        "related_articles": related_rows,
        "comment_form": CommentForm(),
        "canonical_url": canonical,
        "page_title": article.meta_title or article.title,
        "meta_description": article.meta_description or article.excerpt,
        "schema_json": schema_json,
        "previous_article": previous_article,
        "next_article": next_article,
    })


@require_POST
def submit_comment(request, slug):
    article = get_object_or_404(_public_articles(), slug=slug, allow_comments=True)
    form = CommentForm(request.POST)
    if not form.is_valid():
        messages.error(request, "نام، ایمیل معتبر (اختیاری) و متن دیدگاه را بررسی کنید.")
        return redirect(f"{reverse('blog:article', kwargs={'slug': article.slug})}#comments")
    ip = request.META.get("REMOTE_ADDR", "")
    throttle_key = "blog:comment:" + hashlib.sha256(f"{ip}:{article.pk}".encode()).hexdigest()
    if not cache.add(throttle_key, "1", timeout=30):
        messages.warning(request, "برای ثبت دیدگاه بعدی کمی صبر کنید.")
        return redirect(f"{reverse('blog:article', kwargs={'slug': article.slug})}#comments")
    comment = form.save(commit=False)
    comment.article = article
    comment.status = Comment.Status.PENDING
    comment.save()
    messages.success(request, "دیدگاه شما پس از بازبینی نمایش داده می‌شود.")
    return redirect(f"{reverse('blog:article', kwargs={'slug': article.slug})}#comments")


@require_POST
def newsletter_subscribe(request):
    if (request.POST.get("website") or "").strip():
        return HttpResponseBadRequest("درخواست معتبر نیست.")
    email = (request.POST.get("email") or "").strip().lower()[:254]
    if not request.POST.get("consent"):
        messages.error(request, "برای عضویت در خبرنامه باید با دریافت ایمیل موافقت کنید.")
        return redirect(_safe_next(request, reverse("blog:index")))
    try:
        validate_email(email)
    except ValidationError:
        messages.error(request, "آدرس ایمیل را به‌درستی وارد کنید.")
        return redirect(_safe_next(request, reverse("blog:index")))
    ip = request.META.get("REMOTE_ADDR", "")
    throttle_key = "blog:newsletter:" + hashlib.sha256(ip.encode()).hexdigest()
    if not cache.add(throttle_key, "1", timeout=60):
        messages.info(request, "اگر ایمیل معتبر باشد، پیام تأیید برایتان ارسال می‌شود.")
        return redirect(_safe_next(request, reverse("blog:index")))
    now = timezone.now()
    should_send = False
    with transaction.atomic():
        subscriber, _ = NewsletterSubscriber.objects.get_or_create(email=email)
        subscriber = NewsletterSubscriber.objects.select_for_update().get(pk=subscriber.pk)
        if subscriber.confirmed_at and not subscriber.unsubscribed_at:
            pass
        elif subscriber.confirmation_sent_at and subscriber.confirmation_sent_at > now - timedelta(minutes=10):
            pass
        else:
            changed_fields = ["confirmation_sent_at"]
            if subscriber.unsubscribed_at:
                subscriber.unsubscribed_at = None
                subscriber.confirmed_at = None
                subscriber.confirmation_token = uuid.uuid4()
                subscriber.consented_at = now
                changed_fields.extend(("unsubscribed_at", "confirmed_at", "confirmation_token", "consented_at"))
            subscriber.confirmation_sent_at = now
            subscriber.save(update_fields=tuple(changed_fields))
            should_send = True
    if not should_send:
        messages.success(request, "اگر این نشانی ایمیل واجد شرایط باشد، راهنمای تأیید برای آن ارسال شده است.")
        return redirect(_safe_next(request, reverse("blog:index")))
    confirm_url = request.build_absolute_uri(reverse("blog:newsletter_confirm", kwargs={"token": subscriber.confirmation_token}))
    try:
        send_mail(
            subject="تأیید عضویت خبرنامه ایران فیکسیت",
            message=f"برای تأیید عضویت در خبرنامه ایران فیکسیت، این نشانی را باز کنید:\n{confirm_url}\n\nاگر این درخواست را ثبت نکرده‌اید، این پیام را نادیده بگیرید.",
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
            fail_silently=False,
        )
    except (OSError, RuntimeError, SMTPException):
        NewsletterSubscriber.objects.filter(pk=subscriber.pk, confirmation_sent_at=now).update(confirmation_sent_at=None)
        messages.error(request, "ارسال ایمیل تأیید انجام نشد. کمی بعد دوباره تلاش کنید.")
        return redirect(_safe_next(request, reverse("blog:index")))
    messages.success(request, "لینک تأیید عضویت در صورت معتبر بودن ایمیل برایتان ارسال شد.")
    return redirect(_safe_next(request, reverse("blog:index")))


def newsletter_confirm(request, token):
    subscriber = get_object_or_404(NewsletterSubscriber, confirmation_token=token)
    if request.method == "POST":
        if subscriber.unsubscribed_at:
            messages.error(request, "این عضویت قبلاً لغو شده است.")
        else:
            NewsletterSubscriber.objects.filter(pk=subscriber.pk, confirmed_at__isnull=True).update(confirmed_at=timezone.now())
            messages.success(request, "عضویت خبرنامه با موفقیت تأیید شد.")
        return redirect("blog:index")
    return render(request, "blog/public/confirm.html", {"subscriber": subscriber})


def newsletter_unsubscribe(request, token):
    subscriber = get_object_or_404(NewsletterSubscriber, confirmation_token=token)
    if request.method == "POST":
        NewsletterSubscriber.objects.filter(pk=subscriber.pk).update(unsubscribed_at=timezone.now())
        messages.success(request, "عضویت خبرنامه لغو شد.")
        return redirect("blog:index")
    return render(request, "blog/public/unsubscribe.html", {"subscriber": subscriber})


@platform_admin_required
def manage_dashboard(request):
    now = timezone.now()
    context = {
        "article_count": Article.objects.count(),
        "published_count": Article.objects.filter(status=Article.Status.PUBLISHED, published_at__lte=now).count(),
        "draft_count": Article.objects.filter(status=Article.Status.DRAFT).count(),
        "pending_comments": Comment.objects.filter(status=Comment.Status.PENDING).count(),
        "pending_experiences": RepairExperience.objects.filter(status=RepairExperience.Status.PENDING).count()
        + CustomerExperienceOpinion.objects.filter(status=CustomerExperienceOpinion.Status.PENDING).count(),
        "category_count": Category.objects.count(),
        "subscriber_count": NewsletterSubscriber.objects.filter(confirmed_at__isnull=False, unsubscribed_at__isnull=True).count(),
        "total_views": Article.objects.aggregate(value=Sum("view_count"))["value"] or 0,
        "recent_articles": Article.objects.select_related("category", "author").order_by("-updated_at")[:8],
        "top_articles": Article.objects.filter(status=Article.Status.PUBLISHED, published_at__lte=now).order_by("-view_count", "-published_at")[:5],
        "recent_comments": Comment.objects.select_related("article").order_by("-created_at")[:5],
        "manage_section": "dashboard",
    }
    category_stats = list(Category.objects.filter(is_active=True).annotate(
        published_articles=Count("articles", filter=Q(
            articles__status=Article.Status.PUBLISHED,
            articles__published_at__lte=now,
            articles__author__is_active=True,
        )),
    ).order_by("-published_articles", "sort_order", "name")[:6])
    max_category_articles = max((row.published_articles for row in category_stats), default=0)
    for row in category_stats:
        row.progress_percent = round(row.published_articles * 100 / max_category_articles) if max_category_articles else 0
    context["category_stats"] = category_stats
    return render(request, "blog/manage/dashboard.html", context)


@platform_admin_required
@require_http_methods(["GET"])
def manage_catalog_search(request):
    item_type = request.GET.get("type", "")
    if item_type not in {"device_model", "customer_issue"}:
        return JsonResponse({"results": []}, status=400)
    query = (request.GET.get("q") or "").strip()[:100]
    ids = request.GET.getlist("id")[:50]
    rows = PlatformCatalogItem.objects.filter(item_type=item_type, is_active=True).select_related("parent")
    if ids:
        rows = rows.filter(pk__in=ids)
    elif len(query) >= 2:
        rows = rows.filter(Q(name__icontains=query) | Q(code__icontains=query) | Q(normalized_name__icontains=query)).order_by("name", "pk")[:20]
    else:
        return JsonResponse({"results": []})
    return JsonResponse({"results": [
        {"id": row.pk, "name": row.name, "parent": row.parent.name if row.parent_id else row.parent_name}
        for row in rows
    ]})


@platform_admin_required
def manage_articles(request):
    articles = Article.objects.select_related("category", "author").order_by("-updated_at")
    query = (request.GET.get("q") or "").strip()[:100]
    status = request.GET.get("status", "")
    if query:
        articles = articles.filter(Q(title__icontains=query) | Q(slug__icontains=query))
    if status in Article.Status.values:
        articles = articles.filter(status=status)
    page_obj = Paginator(articles, 20).get_page(request.GET.get("page"))
    return render(request, "blog/manage/articles.html", {
        "articles": page_obj.object_list, "page_obj": page_obj, "query": query,
        "status_filter": status, "status_choices": Article.Status.choices, "manage_section": "articles",
    })


@platform_admin_required
def manage_article_edit(request, pk=None):
    article = get_object_or_404(Article, pk=pk) if pk is not None else Article()
    if request.method == "POST":
        form = ArticleForm(request.POST, request.FILES, instance=article)
        if form.is_valid():
            topic_key = article.experience_topic_key
            if topic_key and form.cleaned_data.get("status") == Article.Status.PUBLISHED:
                approved = RepairExperience.objects.filter(
                    topic_key=topic_key, status=RepairExperience.Status.APPROVED,
                ).values("workshop_key").distinct().count()
                from django.utils.html import strip_tags
                import re
                word_count = len(re.findall(r"\w+", strip_tags(form.cleaned_data.get("body_html", ""))))
                if approved < 3 or word_count < 400:
                    messages.error(request, "این صفحه هنوز آمادهٔ انتشار نیست: حداقل سه تجربهٔ تأییدشده از تعمیرگاه‌های مستقل و متن تحریریهٔ حداقل ۴۰۰ واژه لازم است.")
                    return render(request, "blog/manage/article_form.html", {
                        "form": form, "article": article, "form_catalog_initial": form.catalog_initial_payload(), "catalog_picker_fields": [(form["related_device_models"], "device_model", "نام مدل یا برند را جست‌وجو کنید"), (form["related_customer_issues"], "customer_issue", "عنوان عیب را جست‌وجو کنید")], "manage_section": "articles",
                    })
            with transaction.atomic():
                saved = form.save(commit=False)
                if not saved.pk:
                    saved.created_by = request.user
                saved.save()
                form.save_m2m()
            messages.success(request, "مقاله ذخیره شد.")
            return redirect("blog:manage_articles")
        messages.error(request, "فیلدهای علامت‌دار را بررسی کنید.")
    else:
        form = ArticleForm(instance=article)
    return render(request, "blog/manage/article_form.html", {
        "form": form, "article": article, "form_catalog_initial": form.catalog_initial_payload(), "catalog_picker_fields": [(form["related_device_models"], "device_model", "نام مدل یا برند را جست‌وجو کنید"), (form["related_customer_issues"], "customer_issue", "عنوان عیب را جست‌وجو کنید")], "manage_section": "articles",
    })


@platform_admin_required
def manage_experiences(request):
    kind = request.GET.get("kind", "workshop")
    status = request.GET.get("status", "pending")
    if kind == "customer":
        rows = CustomerExperienceOpinion.objects.select_related("article").order_by("-submitted_at")
        valid_statuses = CustomerExperienceOpinion.Status.values
    else:
        kind = "workshop"
        rows = RepairExperience.objects.select_related("article").order_by("-submitted_at")
        valid_statuses = RepairExperience.Status.values
    with public_schema_context():
        article_types = list(Category.objects.filter(is_active=True).order_by("sort_order", "name").only("id", "name")) if kind == "workshop" else []
        article_options = list(
            Article.objects.filter(experience_topic_key__isnull=True)
            .filter(status__in=(Article.Status.DRAFT, Article.Status.REVIEW, Article.Status.PUBLISHED))
            .select_related("category").order_by("-updated_at").only("id", "title", "status", "category__name")[:300]
        )
    if status in valid_statuses:
        rows = rows.filter(status=status)
    page_obj = Paginator(rows, 25).get_page(request.GET.get("page"))
    return render(request, "blog/manage/experiences.html", {
        "rows": page_obj.object_list,
        "page_obj": page_obj,
        "kind": kind,
        "status_filter": status,
        "status_choices": (CustomerExperienceOpinion if kind == "customer" else RepairExperience).Status.choices,
        "article_types": article_types,
        "article_options": article_options,
        "manage_section": "experiences",
    })


@platform_admin_required
@require_http_methods(["GET", "POST"])
def manage_experience_questions(request):
    all_questions = list(RepairExperienceQuestion.objects.order_by("sort_order")[:11])
    questions = all_questions[:10]
    questionnaire_ready = len(all_questions) == 10
    if not questionnaire_ready:
        messages.error(request, "ساختار پرسش‌نامه باید دقیقاً ۱۰ پرسش داشته باشد؛ با اصلاح داده‌های پایه یا مهاجرت‌ها آن را کامل کنید.")
    forms = []
    valid = True
    for question in questions:
        initial = {
            "prompt": question.prompt,
            "choices_text": "\n".join(question.choices or []),
            "device_models": list(question.device_models.values_list("pk", flat=True)),
            "customer_issues": list(question.customer_issues.values_list("pk", flat=True)),
        }
        form = RepairExperienceQuestionForm(
            request.POST if request.method == "POST" else None,
            prefix=f"question-{question.pk}",
            initial=initial,
        )
        forms.append((question, form))
        if request.method == "POST" and not form.is_valid():
            valid = False
    if request.method == "POST" and questionnaire_ready and valid:
        with transaction.atomic():
            for question, form in forms:
                question.prompt = form.cleaned_data["prompt"]
                question.choices = form.cleaned_data["choices_text"]
                question.full_clean()
                question.save(update_fields=("prompt", "choices", "updated_at"))
                question.device_models.set(form.cleaned_data["device_models"])
                question.customer_issues.set(form.cleaned_data["customer_issues"])
        messages.success(request, "۱۰ پرسش و گزینه‌های ثابت پاسخ ذخیره شد.")
        return redirect("blog:manage_experience_questions")
    return render(request, "blog/manage/experience_questions.html", {
        "question_forms": forms,
        "questionnaire_ready": questionnaire_ready,
        "catalog_initial_by_question": {
            f"question-{q.pk}-{field_name}": [
                {"id": row.pk, "name": row.name, "parent": row.parent.name if row.parent_id else row.parent_name}
                for row in getattr(q, relation_name).select_related("parent").all()
            ]
            for q, _form in forms
            for field_name, relation_name in (("device_models", "device_models"), ("customer_issues", "customer_issues"))
        },
        "manage_section": "experience_questions",
    })


@platform_admin_required
@require_POST
def manage_experience_action(request, kind, pk):
    model = CustomerExperienceOpinion if kind == "customer" else RepairExperience if kind == "workshop" else None
    if model is None:
        raise Http404
    action = request.POST.get("action")
    if action not in {model.Status.APPROVED, model.Status.REJECTED}:
        messages.error(request, "وضعیت انتخاب‌شده معتبر نیست.")
        return redirect("blog:manage_experiences")
    with transaction.atomic():
        row = get_object_or_404(model.objects.select_for_update(), pk=pk)
        if action == model.Status.APPROVED:
            article_id = (request.POST.get("article_id") or "").strip()
            with public_schema_context():
                article = Article.objects.filter(
                    pk=article_id,
                    experience_topic_key__isnull=True,
                    status__in=(Article.Status.DRAFT, Article.Status.REVIEW, Article.Status.PUBLISHED),
                ).first()
                if not article:
                    messages.error(request, "برای تأیید دیدگاه، مدیر باید یکی از مقاله‌های ایجادشده در سامانه را انتخاب کند.")
                    return redirect("blog:manage_experiences")
                row.article = article
                if kind == "workshop":
                    article_type_id = (request.POST.get("article_type_id") or "").strip()
                    article_type = Category.objects.filter(pk=article_type_id, is_active=True).first()
                    if not article_type:
                        messages.error(request, "برای تأیید تجربه، مدیر باید نوع مقالهٔ فعال را انتخاب کند.")
                        return redirect("blog:manage_experiences")
                    row.article_type = article_type
        row.status = action
        row.reviewed_by = request.user
        row.reviewed_at = timezone.now()
        row.review_note = (request.POST.get("review_note") or "").strip()[:500]
        update_fields = ["status", "reviewed_by", "reviewed_at", "review_note"]
        update_fields.append("article")
        if kind == "workshop":
            update_fields.append("article_type")
        row.save(update_fields=update_fields)
    if kind == "workshop" and action == model.Status.APPROVED:
        messages.success(request, "تجربه تأیید و به مقالهٔ انتخاب‌شده متصل شد؛ نمایش عمومی آن تابع وضعیت انتشار مقاله است.")
    else:
        messages.success(request, "نتیجهٔ بازبینی ذخیره شد؛ محتوای تأییدشده در مقالهٔ مرتبط نمایش داده می‌شود.")
    return redirect("blog:manage_experiences")


@platform_admin_required
@require_POST
def manage_article_delete(request, pk):
    article = get_object_or_404(Article, pk=pk)
    article.delete()
    messages.success(request, "مقاله حذف شد.")
    return redirect("blog:manage_articles")


@platform_admin_required
def manage_categories(request):
    editing = get_object_or_404(Category, pk=request.GET.get("edit")) if request.GET.get("edit", "").isdigit() else None
    if request.method == "POST":
        form = CategoryForm(request.POST, instance=editing)
        if form.is_valid():
            form.save()
            messages.success(request, "دسته‌بندی ذخیره شد.")
            return redirect("blog:manage_categories")
    else:
        form = CategoryForm(instance=editing)
    return render(request, "blog/manage/categories.html", {
        "categories": Category.objects.all(), "form": form, "editing": editing,
        "manage_section": "categories",
    })


@platform_admin_required
@require_POST
def manage_category_toggle(request, pk):
    category = get_object_or_404(Category, pk=pk)
    category.is_active = not category.is_active
    category.save(update_fields=("is_active", "updated_at"))
    messages.success(request, "وضعیت دسته‌بندی به‌روزرسانی شد.")
    return redirect("blog:manage_categories")


@platform_admin_required
def manage_authors(request):
    editing = get_object_or_404(Author, pk=request.GET.get("edit")) if request.GET.get("edit", "").isdigit() else None
    if request.method == "POST":
        form = AuthorForm(request.POST, request.FILES, instance=editing)
        if form.is_valid():
            form.save()
            messages.success(request, "نویسنده ذخیره شد.")
            return redirect("blog:manage_authors")
    else:
        form = AuthorForm(instance=editing)
    return render(request, "blog/manage/authors.html", {
        "authors": Author.objects.all(), "form": form, "editing": editing,
        "manage_section": "authors",
    })


@platform_admin_required
def manage_comments(request):
    status = request.GET.get("status", Comment.Status.PENDING)
    comments = Comment.objects.select_related("article").order_by("-created_at")
    if status in Comment.Status.values:
        comments = comments.filter(status=status)
    page_obj = Paginator(comments, 30).get_page(request.GET.get("page"))
    return render(request, "blog/manage/comments.html", {
        "comments": page_obj.object_list, "page_obj": page_obj,
        "status_filter": status, "status_choices": Comment.Status.choices,
        "manage_section": "comments",
    })


@platform_admin_required
@require_POST
def manage_comment_action(request, pk):
    comment = get_object_or_404(Comment, pk=pk)
    action = request.POST.get("action")
    if action == "delete":
        comment.delete()
        messages.success(request, "دیدگاه حذف شد.")
    elif action in (Comment.Status.APPROVED, Comment.Status.SPAM):
        comment.status = action
        comment.reviewed_by = request.user
        comment.reviewed_at = timezone.now()
        comment.save(update_fields=("status", "reviewed_by", "reviewed_at"))
        messages.success(request, "وضعیت دیدگاه تغییر کرد.")
    else:
        messages.error(request, "درخواست نامعتبر است.")
    return redirect("blog:manage_comments")


@platform_admin_required
def manage_subscribers(request):
    subscribers = NewsletterSubscriber.objects.order_by("-consented_at")
    page_obj = Paginator(subscribers, 50).get_page(request.GET.get("page"))
    return render(request, "blog/manage/subscribers.html", {
        "subscribers": page_obj.object_list, "page_obj": page_obj,
        "manage_section": "subscribers",
    })
