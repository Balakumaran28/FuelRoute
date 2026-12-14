
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('routing', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='fuelstation',
            name='geocoding_precision',
            field=models.CharField(choices=[('exact_address', 'Exact Street Address'), ('verified_poi', 'Verified Station/POI'), ('city_centroid', 'City Centroid (Approximate)'), ('unverified', 'Unverified')], db_index=True, default='unverified', max_length=20),
        ),
    ]
