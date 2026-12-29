// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { omit } from 'lodash';
import { BoundariesActions, BoundariesActionTypes } from 'actions/boundaries-actions';
import { ModelsActionTypes, ModelsActions } from 'actions/models-actions';
import { AuthActionTypes, AuthActions } from 'actions/auth-actions';
import { SelectionActionsTypes, SelectionActions } from 'actions/selection-actions';
import { MLModel, ModelKind, ModelProviders } from 'cvat-core-wrapper';
import { ModelsState, SelectedResourceType } from '.';

const defaultState: ModelsState = {
    initialized: false,
    fetching: false,
    creatingStatus: '',
    interactors: [],
    detectors: [],
    trackers: [],
    reid: [],
    modelRunnerIsVisible: false,
    modelRunnerTask: null,
    batchRunnerTargets: [],
    autolabelRunsTarget: null,
    requestedInferenceIDs: {},
    inferences: {},
    totalCount: 0,
    query: {
        page: 1,
        pageSize: 12,
        id: null,
        search: null,
        filter: null,
        sort: null,
    },
    previews: {},
    selected: [],
    hub: {
        initialized: false,
        fetching: false,
        available: true,
        error: null,
        models: [],
        systemInfo: null,
        systemFetching: false,
        systemError: null,
        modelActions: {},
    },
};

export default function (
    state = defaultState,
    action: ModelsActions | AuthActions | BoundariesActions | SelectionActions,
): ModelsState {
    switch (action.type) {
        case ModelsActionTypes.GET_MODELS: {
            return {
                ...state,
                fetching: true,
                query: {
                    ...state.query,
                    ...action.payload.query,
                },
            };
        }
        case ModelsActionTypes.GET_MODELS_SUCCESS: {
            return {
                ...state,
                interactors: action.payload.models.filter((model: MLModel) => (
                    model.kind === ModelKind.INTERACTOR
                )),
                detectors: action.payload.models.filter((model: MLModel) => (
                    model.kind === ModelKind.DETECTOR
                )),
                trackers: action.payload.models.filter((model: MLModel) => (
                    model.kind === ModelKind.TRACKER
                )),
                reid: action.payload.models.filter((model: MLModel) => (
                    model.kind === ModelKind.REID
                )),
                totalCount: action.payload.count,
                initialized: true,
                fetching: false,
            };
        }
        case ModelsActionTypes.GET_MODELS_FAILED: {
            return {
                ...state,
                initialized: true,
                fetching: false,
            };
        }
        case ModelsActionTypes.SHOW_RUN_MODEL_DIALOG: {
            return {
                ...state,
                modelRunnerIsVisible: true,
                modelRunnerTask: action.payload.taskInstance,
            };
        }
        case ModelsActionTypes.CLOSE_RUN_MODEL_DIALOG: {
            return {
                ...state,
                modelRunnerIsVisible: false,
                modelRunnerTask: null,
            };
        }
        case ModelsActionTypes.SHOW_BATCH_RUNNER: {
            return { ...state, batchRunnerTargets: action.payload.targets };
        }
        case ModelsActionTypes.CLOSE_BATCH_RUNNER: {
            return { ...state, batchRunnerTargets: [] };
        }
        case ModelsActionTypes.SHOW_AUTOLABEL_RUNS: {
            return { ...state, autolabelRunsTarget: action.payload.target };
        }
        case ModelsActionTypes.CLOSE_AUTOLABEL_RUNS: {
            return { ...state, autolabelRunsTarget: null };
        }
        case ModelsActionTypes.GET_INFERENCES_SUCCESS: {
            const { requestedInferenceIDs } = state;

            return {
                ...state,
                requestedInferenceIDs: {
                    ...requestedInferenceIDs,
                    ...action.payload.requestedInferenceIDs,
                },
            };
        }
        case ModelsActionTypes.GET_INFERENCE_STATUS_SUCCESS: {
            const { inferences, requestedInferenceIDs } = state;

            if (action.payload.activeInference.status === 'finished') {
                const { taskID, activeInference } = action.payload;
                const { id: inferenceID } = activeInference;

                return {
                    ...state,
                    inferences: omit(inferences, taskID),
                    requestedInferenceIDs: omit(requestedInferenceIDs, inferenceID),
                };
            }

            const update: any = {};
            update[action.payload.taskID] = action.payload.activeInference;

            return {
                ...state,
                inferences: {
                    ...state.inferences,
                    ...update,
                },
            };
        }
        case ModelsActionTypes.GET_INFERENCE_STATUS_FAILED: {
            const { inferences, requestedInferenceIDs } = state;
            const { taskID, activeInference } = action.payload;

            return {
                ...state,
                inferences: {
                    ...inferences,
                    [taskID]: activeInference,
                },
                requestedInferenceIDs: omit(requestedInferenceIDs, activeInference.id),
            };
        }
        case ModelsActionTypes.CANCEL_INFERENCE_SUCCESS: {
            const { inferences, requestedInferenceIDs } = state;
            const { taskID, activeInference } = action.payload;
            const { id: inferenceID } = activeInference;

            return {
                ...state,
                inferences: omit(inferences, taskID),
                requestedInferenceIDs: omit(requestedInferenceIDs, inferenceID),
            };
        }
        case ModelsActionTypes.GET_MODEL_PREVIEW: {
            const { modelID } = action.payload;
            const { previews } = state;
            return {
                ...state,
                previews: {
                    ...previews,
                    [modelID]: {
                        preview: '',
                        fetching: true,
                        initialized: false,
                    },
                },
            };
        }
        case ModelsActionTypes.GET_MODEL_PREVIEW_SUCCESS: {
            const { modelID, preview } = action.payload;
            const { previews } = state;
            return {
                ...state,
                previews: {
                    ...previews,
                    [modelID]: {
                        preview,
                        fetching: false,
                        initialized: true,
                    },
                },
            };
        }
        case ModelsActionTypes.GET_MODEL_PREVIEW_FAILED: {
            const { modelID } = action.payload;
            const { previews } = state;
            return {
                ...state,
                previews: {
                    ...previews,
                    [modelID]: {
                        ...previews[modelID],
                        fetching: false,
                        initialized: true,
                    },
                },
            };
        }
        case BoundariesActionTypes.RESET_AFTER_ERROR:
        case AuthActionTypes.LOGOUT_SUCCESS: {
            return { ...defaultState };
        }
        case SelectionActionsTypes.SELECT_RESOURCES: {
            if (action.payload.resourceType === SelectedResourceType.MODELS) {
                const selectableIDs = new Set([
                    ...state.interactors,
                    ...state.detectors,
                    ...state.trackers,
                    ...state.reid,
                ].filter((model) => model.provider !== ModelProviders.CVAT).map((model) => model.id));
                return {
                    ...state,
                    selected: Array.from(new Set([
                        ...state.selected.filter((id) => selectableIDs.has(id)),
                        ...action.payload.resourceIds.filter((id) => selectableIDs.has(id)),
                    ])),
                };
            }
            return state;
        }
        case SelectionActionsTypes.DESELECT_RESOURCES: {
            if (action.payload.resourceType === SelectedResourceType.MODELS) {
                return {
                    ...state,
                    selected: state.selected.filter((id) => !action.payload.resourceIds.includes(id)),
                };
            }
            return state;
        }
        case SelectionActionsTypes.CLEAR_SELECTED_RESOURCES: {
            return { ...state, selected: [] };
        }
        case ModelsActionTypes.GET_HUB_MODELS: {
            return {
                ...state,
                hub: {
                    ...state.hub,
                    fetching: true,
                    error: null,
                },
            };
        }
        case ModelsActionTypes.GET_HUB_MODELS_SUCCESS: {
            return {
                ...state,
                hub: {
                    ...state.hub,
                    initialized: true,
                    fetching: false,
                    available: true,
                    error: null,
                    models: action.payload.models,
                },
            };
        }
        case ModelsActionTypes.GET_HUB_MODELS_FAILED: {
            return {
                ...state,
                hub: {
                    ...state.hub,
                    initialized: true,
                    fetching: false,
                    available: action.payload.available,
                    error: action.payload.error,
                },
            };
        }
        case ModelsActionTypes.GET_HUB_SYSTEM: {
            return {
                ...state,
                hub: {
                    ...state.hub,
                    systemFetching: true,
                    systemError: null,
                },
            };
        }
        case ModelsActionTypes.GET_HUB_SYSTEM_SUCCESS: {
            return {
                ...state,
                hub: {
                    ...state.hub,
                    available: true,
                    systemFetching: false,
                    systemError: null,
                    systemInfo: action.payload.systemInfo,
                },
            };
        }
        case ModelsActionTypes.GET_HUB_SYSTEM_FAILED: {
            return {
                ...state,
                hub: {
                    ...state.hub,
                    available: action.payload.available ? state.hub.available : false,
                    systemInfo: action.payload.available ? state.hub.systemInfo : null,
                    systemFetching: false,
                    systemError: action.payload.error,
                },
            };
        }
        case ModelsActionTypes.HUB_MODEL_ACTION_START: {
            const { modelName, action: modelAction } = action.payload;
            return {
                ...state,
                hub: {
                    ...state.hub,
                    modelActions: {
                        ...state.hub.modelActions,
                        [modelName]: {
                            loading: true,
                            action: modelAction,
                            error: null,
                        },
                    },
                },
            };
        }
        case ModelsActionTypes.HUB_MODEL_ACTION_SUCCESS: {
            const { modelName } = action.payload;
            return {
                ...state,
                hub: {
                    ...state.hub,
                    modelActions: omit(state.hub.modelActions, modelName),
                },
            };
        }
        case ModelsActionTypes.HUB_MODEL_ACTION_FAILED: {
            const { modelName, error } = action.payload;
            const prev = state.hub.modelActions[modelName];
            return {
                ...state,
                hub: {
                    ...state.hub,
                    modelActions: {
                        ...state.hub.modelActions,
                        [modelName]: {
                            loading: false,
                            action: prev?.action ?? null,
                            error,
                        },
                    },
                },
            };
        }
        case ModelsActionTypes.HUB_MODEL_ACTION_CLEAR_ERROR: {
            const { modelName } = action.payload;
            return {
                ...state,
                hub: {
                    ...state.hub,
                    modelActions: omit(state.hub.modelActions, modelName),
                },
            };
        }
        default: {
            return state;
        }
    }
}
