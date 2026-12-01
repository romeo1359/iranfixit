from django.urls import path

from . import payment_views, personal_payment_views

app_name = "payments"

urlpatterns = [
    path("zarinpal/continue/<str:authority>/", payment_views.zarinpal_continue, name="zarinpal_continue"),
    path("zarinpal/sandbox/<str:authority>/", payment_views.zarinpal_sandbox_continue, name="zarinpal_sandbox_continue"),
    path("start/<str:repair_code>/<str:purpose>/", payment_views.payment_start, name="start"),
    path("callback/<uuid:transaction_id>/", payment_views.payment_callback, name="callback"),
    path("personal/callback/<uuid:transaction_id>/", personal_payment_views.personal_payment_callback, name="personal_callback"),
]
