from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies=[('repairs','0069_theft_payment_sms_preferences'),('saas','0035_theft_approval_mode'),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.AddField(model_name='onlinerepairoffer',name='distance_km',field=models.DecimalField(blank=True,decimal_places=2,max_digits=8,null=True)),
        migrations.AddField(model_name='onlinerepairoffer',name='workshop_city',field=models.CharField(blank=True,max_length=80)),
        migrations.AddField(model_name='onlinerepairoffer',name='workshop_rating',field=models.DecimalField(decimal_places=2,default=0,max_digits=3)),
        migrations.AddField(model_name='onlinerepairoffer',name='rating_count',field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name='auctionitem',name='seller_user',field=models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,related_name='auction_items_for_sale',to=settings.AUTH_USER_MODEL)),
        migrations.AddField(model_name='auctionitem',name='seller_phone',field=models.CharField(blank=True,db_index=True,max_length=30)),
        migrations.AddField(model_name='auctionitem',name='seller_city',field=models.CharField(blank=True,max_length=80)),
        migrations.AddField(model_name='auctionitem',name='imei',field=models.CharField(blank=True,db_index=True,max_length=20)),
        migrations.AddField(model_name='auctionitem',name='device_brand',field=models.CharField(blank=True,max_length=100)),
        migrations.AddField(model_name='auctionitem',name='device_model',field=models.CharField(blank=True,max_length=120)),
        migrations.AddField(model_name='auctionitem',name='defect_summary',field=models.TextField(blank=True)),
        migrations.AddField(model_name='auctionitem',name='healthy_parts',field=models.JSONField(blank=True,default=list)),
        migrations.AddField(model_name='auctionitem',name='seller_expected_price',field=models.DecimalField(decimal_places=2,default=0,max_digits=14)),
        migrations.AddField(model_name='auctionitem',name='workshop_valuation',field=models.DecimalField(decimal_places=2,default=0,max_digits=14)),
        migrations.AddField(model_name='auctionitem',name='source_flow',field=models.CharField(choices=[('workshop_failed_repair','تعمیر ناموفق'),('public_seller','فروشنده عمومی'),('workshop_direct','ثبت مستقیم تعمیرگاه')],db_index=True,default='workshop_direct',max_length=30)),
        migrations.AddField(model_name='auctionitem',name='ownership_confirmed',field=models.BooleanField(default=False)),
        migrations.AddField(model_name='auctionitem',name='theft_checked_at',field=models.DateTimeField(blank=True,null=True)),
        migrations.AddField(model_name='auctionitem',name='theft_check_clear',field=models.BooleanField(default=False)),
        migrations.AddField(model_name='auctionitem',name='terms_accepted_at',field=models.DateTimeField(blank=True,null=True)),
        migrations.AddField(model_name='auctionitem',name='submitted_for_review_at',field=models.DateTimeField(blank=True,null=True)),
        migrations.AddField(model_name='auctionitem',name='reviewed_by',field=models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,related_name='reviewed_auction_items',to=settings.AUTH_USER_MODEL)),
        migrations.AddField(model_name='auctionitem',name='reviewed_at',field=models.DateTimeField(blank=True,null=True)),
        migrations.AddField(model_name='auctionitem',name='review_note',field=models.TextField(blank=True)),
        migrations.CreateModel(name='AuctionPartMatch',fields=[('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),('matched_text',models.CharField(blank=True,max_length=220)),('quoted_price',models.DecimalField(decimal_places=2,default=0,max_digits=14)),('status',models.CharField(choices=[('new','جدید'),('quoted','قیمت اعلام شد'),('dismissed','رد شد')],db_index=True,default='new',max_length=20)),('notified_at',models.DateTimeField(blank=True,null=True)),('created_at',models.DateTimeField(auto_now_add=True)),('auction',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='part_matches',to='repairs.auctionitem')),('organization',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='auction_part_matches',to='saas.organization')),('part_request',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='auction_matches',to='repairs.partrequest'))],options={'ordering':['-created_at']}),
        migrations.AddConstraint(model_name='auctionpartmatch',constraint=models.UniqueConstraint(fields=('auction','part_request'),name='unique_auction_part_match')),
    ]
