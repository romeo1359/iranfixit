from django.contrib import admin
from django.urls import include, path
from django.conf import settings
from django.conf.urls.static import static
from config import local_assets
from config import error_views
from config.health import healthcheck
from repairs import (
    auction_views,
    auth_views,
    imei_views,
    online_repair_views,
    people_views,
    public_site_views,
    repair_flow_views,
    repair_services,
)
from billing import personal_payment_views

urlpatterns = [
    path("health/", healthcheck, name="healthcheck"),
    path("api/v1/", include("config.api_urls")),
    path("blog/", include("blog.urls")),
    path("", include("saas.urls")),
    path("admin/", admin.site.urls),
    path("service-worker.js", local_assets.service_worker, name="service_worker"),
    path("favicon.ico", local_assets.favicon, name="favicon"),
    path("media/<path:path>", local_assets.media_file, name="media_file"),
    path("", public_site_views.public_home, name="public_home"),
    path("robots.txt", public_site_views.robots_txt, name="public_robots"),
    path("sitemap.xml", public_site_views.sitemap_xml, name="public_sitemap"),
    path("login/", auth_views.public_login, name="public_login"),
    path("logout/", auth_views.public_logout, name="public_logout"),
    path("register/", auth_views.public_register, name="public_register"),
    path("signup/", auth_views.public_register, name="public_signup"),
    path("forgot-password/", auth_views.public_forgot_password, name="public_forgot_password"),
    path("session/activity/", auth_views.session_activity, name="session_activity"),
    path("client/receptions/view/<int:legacy_id>", public_site_views.legacy_client_reception, name="legacy_client_reception"),
    path("client/receptions/view/<int:legacy_id>/", public_site_views.legacy_client_reception, name="legacy_client_reception_slash"),
    path("error-report/", error_views.report_error, name="report_error"),
    path("auth/captcha/", auth_views.public_captcha, name="public_captcha"),
    path("auth/otp/send/", auth_views.public_otp_send, name="public_otp_send"),
    path("auth/otp/verify/", auth_views.public_otp_verify, name="public_otp_verify"),
    path("repair-request/", online_repair_views.online_repair_request, name="online_repair_request"),
    path("repair-request/track/", online_repair_views.online_repair_tracking, name="online_repair_tracking_form"),
    path("tracking/", public_site_views.public_tracking_hub, name="public_tracking_hub"),
    path("repair-request/track/<str:tracking_code>/", online_repair_views.online_repair_tracking, name="online_repair_tracking"),
    path("er/<str:tracking_code>", online_repair_views.online_repair_tracking, name="online_repair_short_tracking"),
    path("er/<str:tracking_code>/", online_repair_views.online_repair_tracking, name="online_repair_short_tracking_slash"),
    path("repair-estimate/", repair_services.repair_estimate_suggestion, name="public_repair_estimate"),
    path("theft-report/", public_site_views.public_theft_report, name="public_theft_report"),
    path("theft-report/imei-lookup/", public_site_views.public_theft_imei_lookup, name="public_theft_imei_lookup"),
    path("public/catalog/device-models/", public_site_views.public_catalog_model_suggest, name="public_catalog_model_suggest"),
    path("theft-report/found/", public_site_views.public_theft_found, name="public_theft_found"),
    path("theft-report/track/<str:tracking_code>/", public_site_views.public_theft_tracking, name="public_theft_tracking"),
    path("theft-report/track/<str:tracking_code>/renew/", public_site_views.public_theft_renew, name="public_theft_renew"),
    path("theft-report/payment/<uuid:public_id>/callback/", public_site_views.public_theft_payment_callback, name="public_theft_payment_callback"),
    path("r/<str:code>/details/", online_repair_views.customer_review_details, name="short_repair_details"),
    path("r/<str:code>", online_repair_views.customer_review, name="short_repair_status"),
    path("r/<str:code>/", online_repair_views.customer_review, name="short_repair_status_slash"),
    path("technicians/search/", public_site_views.public_technician_search, name="public_technician_search"),
    path("workshops/search/", public_site_views.public_technician_search, name="public_workshop_search"),
    path("workshops/<uuid:public_id>/", public_site_views.public_workshop_detail, name="public_workshop_detail"),
    path("auctions/", auction_views.public_auctions, name="public_auctions"),
    path("auctions/<uuid:public_id>/", auction_views.public_auction_detail, name="public_auction_detail"),
    path("panel/", repair_flow_views.dashboard, name="dashboard"),
    path("repairs/", include("repairs.urls")),
    path("billing/", include("billing.urls")),
    path("payment/", include("billing.payment_urls")),
    path("pay/<uuid:public_id>/", personal_payment_views.personal_payment_page, name="personal_payment_page"),
    path("api/devices/<int:customer_id>/", people_views.customer_devices, name="customer-devices"),
    path("api/customers/lookup/", people_views.customer_lookup, name="customer-lookup"),
    path("api/customers/search/", people_views.customer_search, name="customer-search"),
    path("api/imei/analyze/", imei_views.imei_analyze, name="imei-analyze"),
]

handler404 = "config.error_views.page_not_found"
handler500 = "config.error_views.server_error"

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
