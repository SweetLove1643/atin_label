# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

package lambda_presets

import rego.v1

import data.utils
import data.organizations

# input: {
#     "scope": <"list"|"view"|"create"|"update"|"delete"> or null,
#     "auth": {
#         "user": {
#             "id": <num>,
#             "privilege": <"admin"|"user"|"worker"> or null
#         },
#         "organization": {
#             "id": <num>,
#             "owner": {
#                 "id": <num>
#             },
#             "user": {
#                 "role": <"owner"|"maintainer"|"supervisor"|"worker"> or null
#             }
#         } or null,
#     },
#     "resource": {
#         "id": <num> or null,
#         "organization": { "id": <num> } or null,
#         "project": {
#             "owner": { "id": <num> or null },
#             "assignee": { "id": <num> or null },
#             "is_job_staff": <boolean>,
#         },
#     } or null
# }

is_project_owner if {
    input.resource.project.owner.id == input.auth.user.id
}

is_project_assignee if {
    input.resource.project.assignee.id == input.auth.user.id
}

is_project_staff if {
    is_project_owner
}

is_project_staff if {
    is_project_assignee
}

default allow := false

allow if {
    utils.is_admin
}

allow if {
    input.scope in {utils.VIEW, utils.CREATE, utils.UPDATE, utils.DELETE}
    organizations.is_same_org_as_resource_with_perm(organizations.MAINTAINER)
    utils.has_perm(utils.USER)
}

allow if {
    input.scope == utils.LIST
    utils.is_sandbox
}

allow if {
    input.scope == utils.LIST
    organizations.is_member
}

base_filter := {} if {
    utils.is_admin
} else := qobject if {
    utils.is_sandbox
    utils.has_perm(utils.WORKER)
    user := input.auth.user
    qobject := ["|",
        {"project__owner_id": user.id},
        {"project__assignee_id": user.id},
        {"project__task__owner_id": user.id},
        {"project__task__assignee_id": user.id},
        {"project__task__segment__job__assignee_id": user.id},
    ]
} else := qobject if {
    utils.is_sandbox
    user := input.auth.user
    qobject := ["|",
        {"project__owner_id": user.id},
        {"project__assignee_id": user.id},
    ]
} else := {} if {
    utils.is_organization
    utils.has_perm(utils.USER)
    organizations.has_perm(organizations.MAINTAINER)
} else := qobject if {
    organizations.has_perm(organizations.WORKER)
    utils.has_perm(utils.WORKER)
    user := input.auth.user
    qobject := ["|",
        {"project__owner_id": user.id},
        {"project__assignee_id": user.id},
        {"project__task__owner_id": user.id},
        {"project__task__assignee_id": user.id},
        {"project__task__segment__job__assignee_id": user.id},
    ]
} else := qobject if {
    organizations.has_perm(organizations.WORKER)
    user := input.auth.user
    qobject := ["|",
        {"project__owner_id": user.id},
        {"project__assignee_id": user.id},
    ]
}

filter := utils.add_organization_filter(base_filter, ["project__organization"])

allow if {
    input.scope == utils.VIEW
    organizations.is_same_context_as_resource
    is_project_staff
}

allow if {
    input.scope == utils.VIEW
    organizations.is_same_context_as_resource
    utils.has_perm(utils.WORKER)
    input.resource.project.is_job_staff
}

allow if {
    input.scope in {utils.CREATE, utils.UPDATE, utils.DELETE}
    organizations.is_same_context_as_resource
    utils.has_perm(utils.WORKER)
    is_project_staff
}
