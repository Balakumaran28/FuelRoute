
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('routing', '0002_fuelstation_geocoding_precision'),
    ]

    operations = [
        migrations.AlterField(
            model_name='fuelstation',
            name='geocoding_precision',
            field=models.CharField(choices=[('exact_address', 'Exact Street Address'), ('verified_poi', 'Verified Station/POI'), ('road_intersection', 'Highway / Road Intersection'), ('city_centroid', 'City Centroid (Approximate)'), ('unverified', 'Unverified')], db_index=True, default='unverified', max_length=20),
        ),
    ]
