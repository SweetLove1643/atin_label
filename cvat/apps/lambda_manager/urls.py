# Copyright (C) 2020-2022 Intel Corporation
#
# SPDX-License-Identifier: MIT

from django.urls import include, path
from rest_framework import routers

from . import views

router = routers.DefaultRouter(trailing_slash=False)
# https://github.com/encode/django-rest-framework/issues/6645
# I want to "call" my functions. To do that need to map my call method to
# POST (like get HTTP method is mapped to list(...)). One way is to implement
# own CustomRouter. But it is simpler just patch the router instance here.
router.routes[2].mapping.update({"post": "call"})
router.register("functions", views.FunctionViewSet, basename="lambda_function")
router.register("requests", views.RequestViewSet, basename="lambda_request")

presets_router = routers.DefaultRouter(trailing_slash=False)
presets_router.register("presets", views.AutolabelPresetViewSet, basename="lambda_preset")

hub_urlpatterns = [
    path(
        "hub/system",
        views.LambdaHubViewSet.as_view({"get": "system_info"}),
        name="lambda_hub_system",
    ),
    path(
        "hub/uploads",
        views.LambdaHubViewSet.as_view({"post": "upload"}, parser_classes=[views.UnreadBodyParser]),
        name="lambda_hub_uploads",
    ),
    path(
        "hub/uploads/<str:upload_id>",
        views.LambdaHubViewSet.as_view({"delete": "delete_upload"}),
        name="lambda_hub_upload_detail",
    ),
    path(
        "hub/uploads/<str:upload_id>/inspect",
        views.LambdaHubViewSet.as_view({"post": "inspect_upload"}),
        name="lambda_hub_upload_inspect",
    ),
    path(
        "hub/models",
        views.LambdaHubViewSet.as_view({"get": "list_models", "post": "register_model"}),
        name="lambda_hub_models",
    ),
    path(
        "hub/models/reload",
        views.LambdaHubViewSet.as_view({"post": "reload_models"}),
        name="lambda_hub_models_reload",
    ),
    path(
        "hub/models/<str:model_name>",
        views.LambdaHubViewSet.as_view(
            {
                "get": "retrieve_model",
                "patch": "update_model",
                "delete": "delete_model",
            }
        ),
        name="lambda_hub_model_detail",
    ),
    path(
        "hub/models/<str:model_name>/load",
        views.LambdaHubViewSet.as_view({"post": "load_model"}),
        name="lambda_hub_model_load",
    ),
    path(
        "hub/models/<str:model_name>/unload",
        views.LambdaHubViewSet.as_view({"post": "unload_model"}),
        name="lambda_hub_model_unload",
    ),
    path(
        "hub/models/<str:model_name>/versions",
        views.LambdaHubViewSet.as_view({"get": "list_versions"}),
        name="lambda_hub_model_versions",
    ),
    path(
        "hub/models/<str:model_name>/weights",
        views.LambdaHubViewSet.as_view({"post": "replace_weights"}),
        name="lambda_hub_model_weights",
    ),
    path(
        "hub/models/<str:model_name>/rollback",
        views.LambdaHubViewSet.as_view({"post": "rollback_model"}),
        name="lambda_hub_model_rollback",
    ),
    path(
        "hub/models/<str:model_name>/predict",
        views.LambdaHubViewSet.as_view({"post": "predict"}),
        name="lambda_hub_model_predict",
    ),
    path(
        "hub/models/<str:model_name>/predict-file",
        views.LambdaHubViewSet.as_view(
            {"post": "predict_file"}, parser_classes=[views.UnreadBodyParser]
        ),
        name="lambda_hub_model_predict_file",
    ),
]

snapshot_urlpatterns = [
    path(
        "snapshots",
        views.LambdaSnapshotViewSet.as_view({"get": "list"}),
        name="lambda_snapshots_list",
    ),
    path(
        "snapshots/<str:snapshot_id>/restore",
        views.LambdaSnapshotViewSet.as_view({"post": "restore"}),
        name="lambda_snapshot_restore",
    ),
]

# GET  /api/lambda/functions - get list of functions
# GET  /api/lambda/functions/<int:fid> - get information about the function
# POST /api/lambda/requests - call a function
# { "function": "<id>", "mode": "online|offline", "job": "<jid>", "frame": "<n>",
#   "points": [...], }
# GET  /api/lambda/requests - get list of requests
# GET  /api/lambda/requests/<int:rid> - get status of the request
# DEL  /api/lambda/requests/<int:rid> - cancel a request (don't delete)
urlpatterns = [
    path("api/lambda/", include(router.urls)),
    path("api/lambda/", include(presets_router.urls)),
    path("api/lambda/", include(hub_urlpatterns)),
    path("api/lambda/", include(snapshot_urlpatterns)),
]
