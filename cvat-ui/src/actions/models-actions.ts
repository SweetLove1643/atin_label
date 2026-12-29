// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { ActionUnion, createAction, ThunkAction } from 'utils/redux';
import {
    ActiveInference, AutolabelTarget, HubModelActionState, ModelsQuery,
} from 'reducers';
import {
    getCore,
    HubModelRecord,
    HubSystemInfo,
    HubUpdateModelPayload,
    LambdaRequestProgress,
    MLModel,
    RQStatus,
    SerializedFunctionRequest,
    ServerError,
} from 'cvat-core-wrapper';
import resolveModelPreviewFallback from 'utils/model-preview';

export enum ModelsActionTypes {
    GET_MODELS = 'GET_MODELS',
    GET_MODELS_SUCCESS = 'GET_MODELS_SUCCESS',
    GET_MODELS_FAILED = 'GET_MODELS_FAILED',
    CREATE_MODEL = 'CREATE_MODEL',
    CREATE_MODEL_SUCCESS = 'CREATE_MODEL_SUCCESS',
    CREATE_MODEL_FAILED = 'CREATE_MODEL_FAILED',
    DELETE_MODEL = 'DELETE_MODEL',
    DELETE_MODEL_SUCCESS = 'DELETE_MODEL_SUCCESS',
    DELETE_MODEL_FAILED = 'DELETE_MODEL_FAILED',
    GET_INFERENCES_SUCCESS = 'GET_INFERENCES_SUCCESS',
    START_INFERENCE_FAILED = 'START_INFERENCE_FAILED',
    GET_INFERENCE_STATUS_SUCCESS = 'GET_INFERENCE_STATUS_SUCCESS',
    GET_INFERENCE_STATUS_FAILED = 'GET_INFERENCE_STATUS_FAILED',
    FETCH_META_FAILED = 'FETCH_META_FAILED',
    SHOW_RUN_MODEL_DIALOG = 'SHOW_RUN_MODEL_DIALOG',
    CLOSE_RUN_MODEL_DIALOG = 'CLOSE_RUN_MODEL_DIALOG',
    SHOW_BATCH_RUNNER = 'SHOW_BATCH_RUNNER',
    CLOSE_BATCH_RUNNER = 'CLOSE_BATCH_RUNNER',
    SHOW_AUTOLABEL_RUNS = 'SHOW_AUTOLABEL_RUNS',
    CLOSE_AUTOLABEL_RUNS = 'CLOSE_AUTOLABEL_RUNS',
    CANCEL_INFERENCE_SUCCESS = 'CANCEL_INFERENCE_SUCCESS',
    CANCEL_INFERENCE_FAILED = 'CANCEL_INFERENCE_FAILED',
    GET_MODEL_PROVIDERS = 'GET_MODEL_PROVIDERS',
    GET_MODEL_PROVIDERS_SUCCESS = 'GET_MODEL_PROVIDERS_SUCCESS',
    GET_MODEL_PROVIDERS_FAILED = 'GET_MODEL_PROVIDERS_FAILED',
    GET_MODEL_PREVIEW = 'GET_MODEL_PREVIEW',
    GET_MODEL_PREVIEW_SUCCESS = 'GET_MODEL_PREVIEW_SUCCESS',
    GET_MODEL_PREVIEW_FAILED = 'GET_MODEL_PREVIEW_FAILED',
    GET_HUB_MODELS = 'GET_HUB_MODELS',
    GET_HUB_MODELS_SUCCESS = 'GET_HUB_MODELS_SUCCESS',
    GET_HUB_MODELS_FAILED = 'GET_HUB_MODELS_FAILED',
    GET_HUB_SYSTEM = 'GET_HUB_SYSTEM',
    GET_HUB_SYSTEM_SUCCESS = 'GET_HUB_SYSTEM_SUCCESS',
    GET_HUB_SYSTEM_FAILED = 'GET_HUB_SYSTEM_FAILED',
    HUB_MODEL_ACTION_START = 'HUB_MODEL_ACTION_START',
    HUB_MODEL_ACTION_SUCCESS = 'HUB_MODEL_ACTION_SUCCESS',
    HUB_MODEL_ACTION_FAILED = 'HUB_MODEL_ACTION_FAILED',
    HUB_MODEL_ACTION_CLEAR_ERROR = 'HUB_MODEL_ACTION_CLEAR_ERROR',
}

export const modelsActions = {
    getModels: (query?: ModelsQuery) => createAction(ModelsActionTypes.GET_MODELS, { query }),
    getModelsSuccess: (models: MLModel[], count: number) => createAction(ModelsActionTypes.GET_MODELS_SUCCESS, {
        models, count,
    }),
    getModelsFailed: (error: any) => createAction(ModelsActionTypes.GET_MODELS_FAILED, {
        error,
    }),
    fetchMetaFailed: (error: any) => createAction(ModelsActionTypes.FETCH_META_FAILED, { error }),
    getInferencesSuccess: (requestedInferenceIDs: Record<string, boolean>) => (
        createAction(ModelsActionTypes.GET_INFERENCES_SUCCESS, { requestedInferenceIDs })
    ),
    getInferenceStatusSuccess: (taskID: number, activeInference: ActiveInference) => (
        createAction(ModelsActionTypes.GET_INFERENCE_STATUS_SUCCESS, {
            taskID,
            activeInference,
        })
    ),
    getInferenceStatusFailed: (taskID: number, activeInference: ActiveInference, error: any) => (
        createAction(ModelsActionTypes.GET_INFERENCE_STATUS_FAILED, {
            taskID,
            activeInference,
            error,
        })
    ),
    startInferenceFailed: (taskID: number, error: any) => (
        createAction(ModelsActionTypes.START_INFERENCE_FAILED, {
            taskID,
            error,
        })
    ),
    cancelInferenceSuccess: (taskID: number, activeInference: ActiveInference) => (
        createAction(ModelsActionTypes.CANCEL_INFERENCE_SUCCESS, {
            taskID,
            activeInference,
        })
    ),
    cancelInferenceFailed: (taskID: number, error: any) => (
        createAction(ModelsActionTypes.CANCEL_INFERENCE_FAILED, {
            taskID,
            error,
        })
    ),
    closeRunModelDialog: () => createAction(ModelsActionTypes.CLOSE_RUN_MODEL_DIALOG),
    showRunModelDialog: (taskInstance: any) => (
        createAction(ModelsActionTypes.SHOW_RUN_MODEL_DIALOG, {
            taskInstance,
        })
    ),
    showBatchRunner: (targets: AutolabelTarget[]) => (
        createAction(ModelsActionTypes.SHOW_BATCH_RUNNER, { targets })
    ),
    closeBatchRunner: () => createAction(ModelsActionTypes.CLOSE_BATCH_RUNNER),
    showAutolabelRuns: (target: AutolabelTarget) => (
        createAction(ModelsActionTypes.SHOW_AUTOLABEL_RUNS, { target })
    ),
    closeAutolabelRuns: () => createAction(ModelsActionTypes.CLOSE_AUTOLABEL_RUNS),
    getModelPreview: (modelID: string | number) => (
        createAction(ModelsActionTypes.GET_MODEL_PREVIEW, { modelID })
    ),
    getModelPreviewSuccess: (modelID: string | number, preview: string) => (
        createAction(ModelsActionTypes.GET_MODEL_PREVIEW_SUCCESS, { modelID, preview })
    ),
    getModelPreviewFailed: (modelID: string | number, error: any) => (
        createAction(ModelsActionTypes.GET_MODEL_PREVIEW_FAILED, { modelID, error })
    ),
    getHubModels: () => createAction(ModelsActionTypes.GET_HUB_MODELS),
    getHubModelsSuccess: (models: HubModelRecord[]) => (
        createAction(ModelsActionTypes.GET_HUB_MODELS_SUCCESS, { models })
    ),
    getHubModelsFailed: (error: string, available: boolean) => (
        createAction(ModelsActionTypes.GET_HUB_MODELS_FAILED, { error, available })
    ),
    getHubSystem: () => createAction(ModelsActionTypes.GET_HUB_SYSTEM),
    getHubSystemSuccess: (systemInfo: HubSystemInfo) => (
        createAction(ModelsActionTypes.GET_HUB_SYSTEM_SUCCESS, { systemInfo })
    ),
    getHubSystemFailed: (error: string, available: boolean) => (
        createAction(ModelsActionTypes.GET_HUB_SYSTEM_FAILED, { error, available })
    ),
    hubModelActionStart: (modelName: string, action: NonNullable<HubModelActionState['action']>) => (
        createAction(ModelsActionTypes.HUB_MODEL_ACTION_START, { modelName, action })
    ),
    hubModelActionSuccess: (modelName: string) => (
        createAction(ModelsActionTypes.HUB_MODEL_ACTION_SUCCESS, { modelName })
    ),
    hubModelActionFailed: (modelName: string, error: string) => (
        createAction(ModelsActionTypes.HUB_MODEL_ACTION_FAILED, { modelName, error })
    ),
    hubModelActionClearError: (modelName: string) => (
        createAction(ModelsActionTypes.HUB_MODEL_ACTION_CLEAR_ERROR, { modelName })
    ),
};

export type ModelsActions = ActionUnion<typeof modelsActions>;

const core = getCore();

export function getModelsAsync(query?: ModelsQuery): ThunkAction {
    return async (dispatch): Promise<void> => {
        dispatch(modelsActions.getModels(query));
        try {
            const result = await core.lambda.list();
            const { models, count } = result;
            dispatch(modelsActions.getModelsSuccess(models, count));
        } catch (error) {
            dispatch(modelsActions.getModelsFailed(error));
        }
    };
}

function listen(
    functionRequest: Awaited<ReturnType<typeof core.lambda.requests>>[number],
    dispatch: (action: ModelsActions) => void,
): void {
    const {
        id,
        function: func,
        status,
        progress,
        exc_info: error,
        processed_frames: processedFrames,
        total_frames: totalFrames,
        failed_frames: failedFrames,
        failed_frames_count: failedFramesCount,
        speed,
    } = functionRequest;
    const { task: taskID, id: functionID } = func;
    const initialFailedCount = typeof failedFramesCount === 'number' ?
        failedFramesCount :
        (failedFrames?.length ?? 0);

    dispatch(
        modelsActions.getInferenceStatusSuccess(taskID, {
            status,
            progress: progress ?? (status === RQStatus.FINISHED ? 100 : 0),
            functionID,
            error,
            id,
            processedFrames: processedFrames ?? 0,
            totalFrames: totalFrames ?? null,
            failedFramesCount: initialFailedCount,
            speed: speed ?? null,
        }),
    );

    core.lambda
        .listen(
            id,
            (_status: RQStatus, _progress: number, message?: string, details?: LambdaRequestProgress) => {
                const progressDetails = {
                    processedFrames: details?.processedFrames ?? 0,
                    totalFrames: details?.totalFrames ?? null,
                    failedFramesCount: details?.failedFramesCount ?? 0,
                    speed: details?.speed ?? null,
                };

                if (_status === RQStatus.FAILED || _status === RQStatus.UNKNOWN) {
                    dispatch(
                        modelsActions.getInferenceStatusFailed(
                            taskID,
                            {
                                status: _status,
                                progress: _progress,
                                functionID,
                                error: message as string,
                                id,
                                ...progressDetails,
                            },
                            new Error(`Inference status for the task ${taskID} is ${_status}. ${message}`),
                        ),
                    );

                    return;
                }

                dispatch(
                    modelsActions.getInferenceStatusSuccess(taskID, {
                        status: _status,
                        progress: _progress,
                        functionID,
                        error: message as string,
                        id,
                        ...progressDetails,
                    }),
                );
            },
        )
        .catch((e: unknown) => {
            const msg = e instanceof Error ? e.message : String(e);
            dispatch(
                modelsActions.getInferenceStatusFailed(taskID, {
                    status: RQStatus.UNKNOWN,
                    progress: 0,
                    error: msg,
                    id,
                    functionID,
                }, e instanceof Error ? e : new Error(msg)),
            );
        });
}

export function getInferenceStatusAsync(): ThunkAction {
    return async (dispatch, getState): Promise<void> => {
        const dispatchCallback = (action: ModelsActions): void => {
            dispatch(action);
        };

        const { requestedInferenceIDs } = getState().models;

        try {
            const requests = await core.lambda.requests();
            const newListenedIDs: Record<string, boolean> = {};
            requests
                .forEach((functionRequest): void => {
                    if (!(functionRequest.id in requestedInferenceIDs)) {
                        listen(functionRequest, dispatchCallback);
                        newListenedIDs[functionRequest.id] = true;
                    }
                });
            dispatch(modelsActions.getInferencesSuccess(newListenedIDs));
        } catch (error) {
            dispatch(modelsActions.fetchMetaFailed(error));
        }
    };
}

export function startInferenceAsync(taskId: number, model: MLModel, body: object): ThunkAction {
    return async (dispatch): Promise<void> => {
        try {
            const functionRequest = await core.lambda.run(taskId, model, body);
            const dispatchCallback = (action: ModelsActions): void => {
                dispatch(action);
            };

            listen(functionRequest, dispatchCallback);
            dispatch(modelsActions.getInferencesSuccess({ [functionRequest.id]: true }));
        } catch (error) {
            dispatch(modelsActions.startInferenceFailed(taskId, error));
        }
    };
}

// Shows the progress of an already queued request on the pages with tasks
export function trackInferenceAsync(functionRequest: SerializedFunctionRequest): ThunkAction {
    return async (dispatch): Promise<void> => {
        listen(functionRequest, (action: ModelsActions): void => {
            dispatch(action);
        });
        dispatch(modelsActions.getInferencesSuccess({ [functionRequest.id]: true }));
    };
}

export function cancelInferenceByIDAsync(requestID: string, taskID: number): ThunkAction {
    return async (dispatch, getState): Promise<void> => {
        await core.lambda.cancel(requestID);
        const inference = getState().models.inferences[taskID];
        if (inference?.id === requestID) {
            dispatch(modelsActions.cancelInferenceSuccess(taskID, inference));
        }
    };
}

export function cancelInferenceAsync(taskID: number): ThunkAction {
    return async (dispatch, getState): Promise<void> => {
        try {
            const inference = getState().models.inferences[taskID];
            await core.lambda.cancel(inference.id);
            dispatch(modelsActions.cancelInferenceSuccess(taskID, inference));
        } catch (error) {
            dispatch(modelsActions.cancelInferenceFailed(taskID, error));
        }
    };
}

export const getModelPreviewAsync = (model: MLModel): ThunkAction => async (dispatch) => {
    dispatch(modelsActions.getModelPreview(model.id));
    const fallback = resolveModelPreviewFallback(model);
    try {
        const result = await model.preview();
        dispatch(modelsActions.getModelPreviewSuccess(model.id, result || fallback || ''));
    } catch (error) {
        dispatch(modelsActions.getModelPreviewFailed(model.id, error));
    }
};

function isHubUnreachableError(error: unknown): boolean {
    if (error instanceof ServerError) {
        return [0, 502, 503, 504].includes(error.code);
    }
    const maybeCode = (error as { code?: unknown } | null | undefined)?.code;
    if (typeof maybeCode === 'number') {
        return [0, 502, 503, 504].includes(maybeCode);
    }
    return false;
}

function formatHubErrorMessage(error: unknown): string {
    if (error instanceof Error) {
        return error.message;
    }
    return String(error);
}

export function getHubModelsAsync(): ThunkAction<Promise<void>> {
    return async (dispatch): Promise<void> => {
        dispatch(modelsActions.getHubModels());
        try {
            const response = await core.lambda.hub.listModels();
            dispatch(modelsActions.getHubModelsSuccess(response.models || []));
        } catch (error) {
            const unreachable = isHubUnreachableError(error);
            const message = formatHubErrorMessage(error);
            dispatch(modelsActions.getHubModelsFailed(message, !unreachable));
        }
    };
}

export function getHubSystemAsync(): ThunkAction<Promise<void>> {
    return async (dispatch): Promise<void> => {
        dispatch(modelsActions.getHubSystem());
        try {
            const systemInfo = await core.lambda.hub.systemInfo();
            dispatch(modelsActions.getHubSystemSuccess(systemInfo));
        } catch (error) {
            const unreachable = isHubUnreachableError(error);
            const message = formatHubErrorMessage(error);
            dispatch(modelsActions.getHubSystemFailed(message, !unreachable));
        }
    };
}

export function refreshHubStateAsync(includeFunctions = true): ThunkAction<Promise<void>> {
    return async (dispatch, getState): Promise<void> => {
        await Promise.allSettled([
            dispatch(getHubModelsAsync()),
            dispatch(getHubSystemAsync()),
        ]);
        if (includeFunctions && getState().models.hub.available) {
            await dispatch(getModelsAsync());
        }
    };
}

export function loadHubModelAsync(
    modelName: string,
): ThunkAction<Promise<{ ok: boolean; error?: string }>> {
    return async (dispatch): Promise<{ ok: boolean; error?: string }> => {
        dispatch(modelsActions.hubModelActionStart(modelName, 'load'));
        try {
            await core.lambda.hub.loadModel(modelName);
            dispatch(modelsActions.hubModelActionSuccess(modelName));
            await dispatch(refreshHubStateAsync(false));
            return { ok: true };
        } catch (error) {
            const message = formatHubErrorMessage(error);
            dispatch(modelsActions.hubModelActionFailed(modelName, message));
            return { ok: false, error: message };
        }
    };
}

export function unloadHubModelAsync(
    modelName: string,
): ThunkAction<Promise<{ ok: boolean; error?: string }>> {
    return async (dispatch): Promise<{ ok: boolean; error?: string }> => {
        dispatch(modelsActions.hubModelActionStart(modelName, 'unload'));
        try {
            await core.lambda.hub.unloadModel(modelName);
            dispatch(modelsActions.hubModelActionSuccess(modelName));
            await dispatch(refreshHubStateAsync(false));
            return { ok: true };
        } catch (error) {
            const message = formatHubErrorMessage(error);
            dispatch(modelsActions.hubModelActionFailed(modelName, message));
            return { ok: false, error: message };
        }
    };
}

export function toggleHubModelEnabledAsync(
    modelName: string,
    enabled: boolean,
): ThunkAction<Promise<{ ok: boolean; error?: string }>> {
    return async (dispatch): Promise<{ ok: boolean; error?: string }> => {
        dispatch(modelsActions.hubModelActionStart(modelName, 'toggle'));
        try {
            await core.lambda.hub.updateModel(modelName, { enabled });
            dispatch(modelsActions.hubModelActionSuccess(modelName));
            await dispatch(refreshHubStateAsync(true));
            return { ok: true };
        } catch (error) {
            const message = formatHubErrorMessage(error);
            dispatch(modelsActions.hubModelActionFailed(modelName, message));
            return { ok: false, error: message };
        }
    };
}

export function updateHubModelAsync(
    modelName: string,
    payload: HubUpdateModelPayload,
): ThunkAction<Promise<HubModelRecord>> {
    return async (dispatch): Promise<HubModelRecord> => {
        dispatch(modelsActions.hubModelActionStart(modelName, 'update'));
        try {
            const updated = await core.lambda.hub.updateModel(modelName, payload);
            dispatch(modelsActions.hubModelActionSuccess(modelName));
            await dispatch(refreshHubStateAsync(true));
            return updated;
        } catch (error) {
            const message = formatHubErrorMessage(error);
            dispatch(modelsActions.hubModelActionFailed(modelName, message));
            throw error;
        }
    };
}

export function deleteHubModelAsync(
    modelName: string,
    deleteWeights = false,
): ThunkAction<Promise<void>> {
    return async (dispatch): Promise<void> => {
        dispatch(modelsActions.hubModelActionStart(modelName, 'delete'));
        try {
            await core.lambda.hub.deleteModel(modelName, deleteWeights);
            dispatch(modelsActions.hubModelActionSuccess(modelName));
            await dispatch(refreshHubStateAsync(true));
        } catch (error) {
            const message = formatHubErrorMessage(error);
            dispatch(modelsActions.hubModelActionFailed(modelName, message));
            throw error;
        }
    };
}
