# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

"""Testing settings on PostgreSQL, for code with raw SQL. Django creates and drops its own test database."""

import os
import socket

from .testing import *

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.getenv("CVAT_POSTGRES_HOST", "cvat_db"),
        "NAME": "postgres",
        "USER": "root",
        "TEST": {"NAME": f"test_{socket.gethostname()}"},
    }
}
