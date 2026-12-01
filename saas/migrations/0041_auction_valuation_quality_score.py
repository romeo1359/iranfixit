from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0040_auction_valuation_tracking_and_parts_seller_role")]
    operations = [
        migrations.AddField(
            model_name="auctionvaluationassignment",
            name="quality_score",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="auctionvaluationassignment",
            name="score_note",
            field=models.CharField(blank=True, max_length=500),
        ),
        migrations.AddField(
            model_name="auctionvaluationassignment",
            name="scored_by_label",
            field=models.CharField(blank=True, max_length=180),
        ),
        migrations.AddField(
            model_name="auctionvaluationassignment",
            name="scored_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="auctionvaluationassignment",
            constraint=models.CheckConstraint(
                condition=models.Q(quality_score__isnull=True) | models.Q(quality_score__gte=1, quality_score__lte=5),
                name="auction_valuation_quality_score_1_5",
            ),
        ),
    ]
