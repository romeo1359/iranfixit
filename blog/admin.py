from django.contrib import admin

from .models import Article, Author, Category, Comment, CustomerExperienceOpinion, NewsletterSubscriber, RepairExperience, RepairExperienceQuestion, Tag


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active", "sort_order", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Author)
class AuthorAdmin(admin.ModelAdmin):
    list_display = ("name", "title", "slug", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "title", "slug")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ("name", "slug")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Article)
class ArticleAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "author", "status", "published_at", "view_count")
    list_filter = ("status", "category", "allow_comments")
    search_fields = ("title", "slug", "excerpt", "focus_keyword")
    prepopulated_fields = {"slug": ("title",)}
    filter_horizontal = ("tags", "related_articles")
    readonly_fields = ("view_count", "created_at", "updated_at")


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display = ("article", "name", "status", "created_at", "reviewed_at")
    list_filter = ("status", "created_at")
    search_fields = ("article__title", "name", "email", "body")
    readonly_fields = ("created_at", "reviewed_at")


@admin.register(RepairExperience)
class RepairExperienceAdmin(admin.ModelAdmin):
    list_display = ("device_label", "issue_label", "status", "submitted_at", "reviewed_at")
    list_filter = ("status", "submitted_at")
    search_fields = ("device_label", "issue_label", "symptoms", "diagnosis", "repair_steps")
    readonly_fields = ("topic_key", "source_repair_key", "workshop_key", "submitted_by", "submitted_at")


@admin.register(RepairExperienceQuestion)
class RepairExperienceQuestionAdmin(admin.ModelAdmin):
    list_display = ("sort_order", "prompt", "updated_at")
    ordering = ("sort_order",)


@admin.register(CustomerExperienceOpinion)
class CustomerExperienceOpinionAdmin(admin.ModelAdmin):
    list_display = ("article", "status", "submitted_at", "reviewed_at")
    list_filter = ("status", "submitted_at")
    search_fields = ("body",)
    readonly_fields = ("topic_key", "source_repair_key", "consented_at", "submitted_at")


@admin.register(NewsletterSubscriber)
class NewsletterSubscriberAdmin(admin.ModelAdmin):
    list_display = ("email", "consented_at", "confirmed_at", "confirmation_sent_at", "unsubscribed_at")
    list_filter = ("confirmed_at", "unsubscribed_at")
    search_fields = ("email",)
    readonly_fields = ("confirmation_token", "consented_at", "confirmed_at", "confirmation_sent_at", "unsubscribed_at")
