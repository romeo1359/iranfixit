from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0090_auction_seller_monthly_quota"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="referralprogramsetting",
            name="signup_reward_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="referralprogramsetting",
            name="signup_reward_toman",
            field=models.DecimalField(
                decimal_places=0,
                default=0,
                max_digits=14,
                validators=[MinValueValidator(0)],
            ),
        ),
        migrations.CreateModel(
            name="ReferralSignupReward",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("reward_toman", models.DecimalField(decimal_places=0, max_digits=14)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                (
                    "referred_profile",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="signup_referral_reward",
                        to="saas.accountprofile",
                    ),
                ),
                (
                    "referrer",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="signup_referral_rewards",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
                "verbose_name": "پاداش ثبت‌نام معرف",
                "verbose_name_plural": "پاداش‌های ثبت‌نام معرف",
            },
        ),
    ]
