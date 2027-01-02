# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("engine", "0111_model_code"),
    ]

    operations = [
        migrations.AddField(
            model_name="labeledimage",
            name="score",
            field=models.FloatField(default=1),
        ),
    ]
