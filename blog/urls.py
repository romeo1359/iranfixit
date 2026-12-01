from django.urls import path

from . import views

app_name = "blog"

urlpatterns = [
    path("", views.index, name="index"),
    # SlugField values allow Unicode (including Persian). Django's <slug>
    # converter only matches ASCII letters, so use <str> to keep generated
    # category/author URLs reversible for Unicode slugs.
    path("category/<str:slug>/", views.category_detail, name="category"),
    path("authors/<str:slug>/", views.author_detail, name="author"),
    path("newsletter/subscribe/", views.newsletter_subscribe, name="newsletter_subscribe"),
    path("newsletter/confirm/<uuid:token>/", views.newsletter_confirm, name="newsletter_confirm"),
    path("newsletter/unsubscribe/<uuid:token>/", views.newsletter_unsubscribe, name="newsletter_unsubscribe"),
    path("submit-repair-experience/<int:repair_id>/", views.submit_repair_experience, name="submit_repair_experience"),
    path("submit-repair-experience/<int:repair_id>/questions/", views.repair_experience_questions, name="repair_experience_questions"),
    path("manage/experiences/", views.manage_experiences, name="manage_experiences"),
    path("manage/experiences/questions/", views.manage_experience_questions, name="manage_experience_questions"),
    path("manage/experiences/<str:kind>/<int:pk>/action/", views.manage_experience_action, name="manage_experience_action"),
    path("manage/", views.manage_dashboard, name="manage_dashboard"),
    path("manage/articles/", views.manage_articles, name="manage_articles"),
    path("manage/catalog-search/", views.manage_catalog_search, name="manage_catalog_search"),
    path("manage/articles/new/", views.manage_article_edit, name="manage_article_new"),
    path("manage/articles/<int:pk>/edit/", views.manage_article_edit, name="manage_article_edit"),
    path("manage/articles/<int:pk>/delete/", views.manage_article_delete, name="manage_article_delete"),
    path("manage/categories/", views.manage_categories, name="manage_categories"),
    path("manage/categories/<int:pk>/toggle/", views.manage_category_toggle, name="manage_category_toggle"),
    path("manage/authors/", views.manage_authors, name="manage_authors"),
    path("manage/comments/", views.manage_comments, name="manage_comments"),
    path("manage/comments/<int:pk>/action/", views.manage_comment_action, name="manage_comment_action"),
    path("manage/subscribers/", views.manage_subscribers, name="manage_subscribers"),
    path("<str:slug>/comments/", views.submit_comment, name="comment_submit"),
    path("<str:slug>/", views.article_detail, name="article"),
]
