package events

import rego.v1

import data.utils

# input: {
#     "scope": <"send:events"> or null,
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
#     }
#     "resource": null,
# }

default allow := false

allow if {
    utils.is_admin
}

allow if {
    input.scope == utils.SEND_EVENTS
}
