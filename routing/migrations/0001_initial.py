
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
    ]

    operations = [
        migrations.CreateModel(
            name='FuelStation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('opis_truckstop_id', models.IntegerField(db_index=True, unique=True)),
                ('truckstop_name', models.CharField(max_length=255)),
                ('address', models.CharField(max_length=255)),
                ('city', models.CharField(max_length=100)),
                ('state', models.CharField(db_index=True, max_length=10)),
                ('rack_id', models.IntegerField(blank=True, null=True)),
                ('retail_price', models.DecimalField(db_index=True, decimal_places=5, max_digits=8)),
                ('latitude', models.FloatField(blank=True, null=True)),
                ('longitude', models.FloatField(blank=True, null=True)),
                ('geocoding_status', models.CharField(choices=[('pending', 'Pending'), ('success', 'Success'), ('failed', 'Failed')], db_index=True, default='pending', max_length=20)),
                ('geocoding_source', models.CharField(blank=True, default='', max_length=50)),
                ('geocoding_error', models.TextField(blank=True, default='')),
                ('geocoded_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'db_table': 'fuel_stations',
                'ordering': ['opis_truckstop_id'],
                'indexes': [models.Index(fields=['geocoding_status', 'latitude', 'longitude'], name='idx_station_geo_bbox'), models.Index(fields=['state', 'city'], name='idx_station_state_city')],
                'constraints': [models.CheckConstraint(condition=models.Q(('retail_price__gt', 0)), name='chk_positive_retail_price'), models.CheckConstraint(condition=models.Q(('latitude__isnull', True), models.Q(('latitude__gte', -90.0), ('latitude__lte', 90.0)), _connector='OR'), name='chk_valid_latitude'), models.CheckConstraint(condition=models.Q(('longitude__isnull', True), models.Q(('longitude__gte', -180.0), ('longitude__lte', 180.0)), _connector='OR'), name='chk_valid_longitude')],
            },
        ),
    ]
