from django.urls import path

from . import views

app_name = "billing"

urlpatterns = [
    path("fiscal-years/", views.fiscal_years, name="fiscal_years"),
    path("api/banks/", views.bank_search_api, name="bank_search_api"),
    path("api/inventory/parts/quick-create/", views.inventory_part_quick_create, name="inventory_part_quick_create"),
    path("api/inventory/parts/search/", views.inventory_part_search, name="inventory_part_search"),
    path("api/transactions/", views.financial_transaction_cursor_api, name="transaction_cursor_api"),
    path("", views.finance_dashboard, {"tab": "overview"}, name="dashboard"),
    path("receipt/", views.finance_dashboard, {"tab": "receipt"}, name="receipt"),
    path("payment/", views.finance_dashboard, {"tab": "payment"}, name="payment"),
    path("purchase/", views.finance_dashboard, {"tab": "purchase"}, name="purchase"),
    path("sale/", views.finance_dashboard, {"tab": "sale"}, name="sale"),
    path("inventory-invoices/<int:invoice_id>/", views.inventory_invoice_print, name="inventory_invoice"),
    path("check/", views.finance_dashboard, {"tab": "check"}, name="check"),
    path("bank/", views.finance_dashboard, {"tab": "bank"}, name="bank"),
    path("cashbox/", views.finance_dashboard, {"tab": "cashbox"}, name="cashbox"),
    path("petty/", views.finance_dashboard, {"tab": "petty"}, name="petty"),
    path("party/", views.finance_dashboard, {"tab": "party"}, name="party"),
    path("party/<int:party_id>/check-average/", views.party_check_average, name="party_check_average"),
    path("expense/", views.finance_dashboard, {"tab": "expense"}, name="expense"),
    path("export/", views.financial_backup_excel, name="financial_export"),
]
