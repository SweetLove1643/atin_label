# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("engine", "0110_rename_task_consensus_replicas_initial_replicas"),
    ]

    operations = [
        migrations.AddField(
            model_name="project",
            name="model_code",
            field=models.CharField(blank=True, default=None, max_length=5, null=True),
        ),
        migrations.AddField(
            model_name="task",
            name="model_code",
            field=models.CharField(blank=True, default=None, max_length=5, null=True),
        ),
    ]
