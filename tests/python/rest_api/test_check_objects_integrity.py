# Copyright (C) 2021-2022 Intel Corporation
# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

import json
from pathlib import Path

import pytest
from deepdiff import DeepDiff

from shared.utils import config


@pytest.mark.usefixtures(
    # RQ jobs running concurrently after other tests can create data races with these test cases
    "restore_redis_inmem_per_class"
)
@pytest.mark.usefixtures("restore_db_per_class")
@pytest.mark.integrity_check
class TestGetResources:
    @pytest.mark.parametrize("path", config.ASSETS_DIR.glob("*.json"))
    def test_check_objects_integrity(self, path: Path):
        with open(path) as f:
            endpoint = path.stem
            if endpoint == "access_tokens":
                endpoint = "auth/access_tokens"

            if endpoint == "annotations":
                objects = json.load(f)
                for jid, annotations in objects["job"].items():
                    response = config.get_method("admin1", f"jobs/{jid}/annotations").json()
                    assert (
                        DeepDiff(
                            annotations,
                            response,
                            ignore_order=True,
                            exclude_paths="root['version']",
                        )
                        == {}
                    )
            elif endpoint == "auth/access_tokens":
                objects = json.load(f)
                assert set(objects) == {"user"}

                for username, tokens in objects["user"].items():
                    response = config.get_paginated_collection(username, "auth/access_tokens")
                    assert (
                        DeepDiff(
                            tokens,
                            response,
                            ignore_order=True,
                        )
                        == {}
                    )
            else:
                resp_results = config.get_paginated_collection("admin1", endpoint)
                json_objs = json.load(f)

                assert (
                    DeepDiff(
                        json_objs["results"],
                        resp_results,
                        ignore_order=True,
                        exclude_regex_paths=[
                            r"root\[\d+\]\['last_login'\]",
                        ],
                    )
                    == {}
                )
