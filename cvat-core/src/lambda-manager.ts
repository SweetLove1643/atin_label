// Copyright (C) 2019-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import serverProxy from './server-proxy';
import { ArgumentError } from './exceptions';
import MLModel from './ml-model';
import { ModelKind, RQStatus, ShapeType } from './enums';
import {
    HubDeleteModelResponse,
    HubInspectResponse,
    HubLoadModelResponse,
    HubModelMutationResult,
    HubModelRecord,
    HubModelsListResponse,
    HubPredictionResult,
    HubSystemInfo,
    HubUnloadModelResponse,
    HubUploadResponse,
    HubVersionsResponse,
    SerializedAutolabelPreset,
    SerializedAutolabelSnapshot,
    SerializedCollection,
    SerializedFunctionRequest,
} from './server-response-types';
import {
    AutolabelPresetCreatePayload,
    AutolabelPresetsFilter,
    AutolabelPresetUpdatePayload,
    AutolabelSnapshotTarget,
    HubInspectPayload,
    HubPredictFileParams,
    HubRegisterModelPayload,
    HubReplaceWeightsPayload,
    HubRollbackModelPayload,
    HubUpdateModelPayload,
    HubUploadOptions,
} from './server-request-types';
import { PaginatedResource } from './core-types';
import { mask2Rle } from './rle-utils';

export interface MinimalShape {
    type: ShapeType;
    points: number[];
}

interface InteractorShape extends MinimalShape {
    attributes: { spec_id: number; value: string }[]
}

// This type is compatible with our SerializedCollection, however the client only supports it partly
// The idea behind is to let us extend it in the future by necessary
// And at the same type to keep compatibility with existing interactors by converting old type in runtime
// Also supported service "confidence" attribute in attributes list with "spec_id" equal to 0
export type InteractorResults = {
    shapes: InteractorShape[];
};

export interface TrackerResults {
    states: any[];
    shapes: MinimalShape[];
}

export const POLL_INTERVAL_STARTED_MS = 2000;
export const POLL_INTERVAL_QUEUED_MS = 5000;
export const POLL_INTERVAL_HIDDEN_MS = 15000;
export const STATUS_REQUEST_TIMEOUT_MS = 10000;
export const ERROR_BACKOFF_BASE_MS = 5000;
export const ERROR_BACKOFF_MAX_MS = 30000;
export const MAX_CONSECUTIVE_ERRORS = 5;

export interface LambdaRequestProgress {
    processedFrames: number;
    totalFrames: number | null;
    failedFrames: number[];
    failedFramesCount: number;
    speed: number | null;
}

export type LambdaStatusCallback = (
    status: RQStatus,
    progress: number,
    message?: string,
    details?: LambdaRequestProgress,
) => void;

interface ListeningEntry {
    onUpdate: LambdaStatusCallback[];
    timeout: ReturnType<typeof globalThis.setTimeout> | null;
    inFlight: boolean;
    abortController: AbortController | null;
    lastStatus: RQStatus;
    lastProgress: number;
    lastDetails: LambdaRequestProgress;
    lastPollAt: number;
    consecutiveErrors: number;
}

function isPageHidden(): boolean {
    return typeof document !== 'undefined' && document.visibilityState === 'hidden';
}

function getPollDelay(status: RQStatus, consecutiveErrors: number): number {
    if (consecutiveErrors > 0) {
        const backoff = Math.min(
            ERROR_BACKOFF_BASE_MS * (2 ** (consecutiveErrors - 1)),
            ERROR_BACKOFF_MAX_MS,
        );
        return isPageHidden() ? Math.max(backoff, POLL_INTERVAL_HIDDEN_MS) : backoff;
    }

    if (isPageHidden()) {
        return POLL_INTERVAL_HIDDEN_MS;
    }

    return status === RQStatus.QUEUED ? POLL_INTERVAL_QUEUED_MS : POLL_INTERVAL_STARTED_MS;
}

function isTransientPollError(error: unknown): boolean {
    const code = (error as { code?: unknown } | null | undefined)?.code;
    if (typeof code !== 'number') {
        return true;
    }

    return code === 0 || code === 408 || code === 429 || code >= 500;
}

function extractProgressDetails(response: SerializedFunctionRequest): LambdaRequestProgress {
    const failedFrames = Array.isArray(response.failed_frames) ?
        response.failed_frames.filter((frame) => typeof frame === 'number') :
        [];
    const failedFramesCount = (
        typeof response.failed_frames_count === 'number' &&
        Number.isFinite(response.failed_frames_count)
    ) ?
        response.failed_frames_count :
        failedFrames.length;
    const processedFrames = (
        typeof response.processed_frames === 'number' &&
        Number.isFinite(response.processed_frames)
    ) ?
        response.processed_frames :
        0;
    const totalFrames = (
        typeof response.total_frames === 'number' &&
        Number.isFinite(response.total_frames)
    ) ?
        response.total_frames :
        null;
    const speed = (
        typeof response.speed === 'number' &&
        Number.isFinite(response.speed)
    ) ?
        response.speed :
        null;

    return {
        processedFrames,
        totalFrames,
        failedFrames,
        failedFramesCount,
        speed,
    };
}

export class LambdaManager {
    private listening: Record<string, ListeningEntry>;
    private visibilityListenerAttached = false;

    constructor() {
        this.listening = {};
    }

    private handleVisibilityChange = (): void => {
        const now = Date.now();
        for (const [requestID, entry] of Object.entries(this.listening)) {
            if (entry.inFlight || entry.consecutiveErrors > 0 || entry.lastPollAt === 0) {
                continue;
            }

            const targetDelay = getPollDelay(entry.lastStatus, 0);
            const elapsed = Math.max(0, now - entry.lastPollAt);
            const remaining = Math.max(0, targetDelay - elapsed);
            this.schedulePoll(requestID, remaining);
        }
    };

    private ensureVisibilityListener(): void {
        if (this.visibilityListenerAttached || typeof document === 'undefined') {
            return;
        }

        document.addEventListener('visibilitychange', this.handleVisibilityChange);
        this.visibilityListenerAttached = true;
    }

    private detachVisibilityListenerIfIdle(): void {
        if (
            !this.visibilityListenerAttached ||
            typeof document === 'undefined' ||
            Object.keys(this.listening).length > 0
        ) {
            return;
        }

        document.removeEventListener('visibilitychange', this.handleVisibilityChange);
        this.visibilityListenerAttached = false;
    }

    private schedulePoll(requestID: string, delay: number): void {
        const entry = this.listening[requestID];
        if (!entry || entry.inFlight) {
            return;
        }

        if (entry.timeout !== null) {
            globalThis.clearTimeout(entry.timeout);
            entry.timeout = null;
        }

        entry.timeout = globalThis.setTimeout(() => {
            this.poll(requestID);
        }, Math.max(0, delay));
    }

    private stopListening(requestID: string): void {
        const entry = this.listening[requestID];
        if (!entry) {
            return;
        }

        if (entry.timeout !== null) {
            globalThis.clearTimeout(entry.timeout);
            entry.timeout = null;
        }

        delete this.listening[requestID];
        entry.abortController?.abort();
        entry.abortController = null;
        this.detachVisibilityListenerIfIdle();
    }

    private poll(requestID: string): void {
        const entry = this.listening[requestID];
        if (!entry || entry.inFlight) {
            return;
        }

        if (entry.timeout !== null) {
            globalThis.clearTimeout(entry.timeout);
            entry.timeout = null;
        }

        entry.inFlight = true;
        const abortController = typeof AbortController !== 'undefined' ? new AbortController() : null;
        entry.abortController = abortController;

        serverProxy.lambda.status(requestID, {
            timeout: STATUS_REQUEST_TIMEOUT_MS,
            signal: abortController?.signal,
        }).then((response) => {
            if (this.listening[requestID] !== entry) {
                return;
            }

            entry.inFlight = false;
            entry.abortController = null;
            entry.lastPollAt = Date.now();
            entry.consecutiveErrors = 0;

            const { status } = response;
            const details = extractProgressDetails(response);
            entry.lastDetails = details;

            if ([RQStatus.QUEUED, RQStatus.STARTED].includes(status)) {
                const progress = response.progress ?? 0;
                entry.lastStatus = status;
                entry.lastProgress = progress;

                const callbacks = [...entry.onUpdate];
                callbacks.forEach((update) => update(status, progress, undefined, details));
                if (this.listening[requestID] === entry) {
                    this.schedulePoll(requestID, getPollDelay(status, 0));
                }
            } else {
                const progress = status === RQStatus.FINISHED ?
                    (response.progress ?? 100) :
                    (response.progress ?? 0);
                const message = status === RQStatus.FINISHED ? undefined : (response.exc_info ?? '');
                const callbacks = [...entry.onUpdate];
                this.stopListening(requestID);
                callbacks.forEach((update) => update(status, progress, message, details));
            }
        }).catch((error) => {
            if (this.listening[requestID] !== entry) {
                return;
            }

            entry.inFlight = false;
            entry.abortController = null;
            entry.lastPollAt = Date.now();

            if (
                isTransientPollError(error) &&
                entry.consecutiveErrors + 1 < MAX_CONSECUTIVE_ERRORS
            ) {
                entry.consecutiveErrors += 1;
                const delay = getPollDelay(entry.lastStatus, entry.consecutiveErrors);
                this.schedulePoll(requestID, delay);
                return;
            }

            const { lastProgress, lastDetails } = entry;
            const callbacks = [...entry.onUpdate];
            this.stopListening(requestID);
            callbacks.forEach((update) => update(
                RQStatus.UNKNOWN,
                lastProgress,
                `Could not get a status of the request ${requestID}. ${error.toString()}`,
                lastDetails,
            ));
        });
    }

    async list(): Promise<{ models: MLModel[], count: number }> {
        const lambdaFunctions = await serverProxy.lambda.list();
        const models = [];

        for (const model of lambdaFunctions) {
            models.push(
                new MLModel({
                    ...model,
                }),
            );
        }

        return { models, count: lambdaFunctions.length };
    }

    async run(taskID: number, model: MLModel, args: any): Promise<SerializedFunctionRequest> {
        if (!Number.isInteger(taskID) || taskID < 0) {
            throw new ArgumentError(`Argument taskID must be a positive integer. Got "${taskID}"`);
        }

        if (!(model instanceof MLModel)) {
            throw new ArgumentError(
                `Argument model is expected to be an instance of MLModel class, but got ${typeof model}`,
            );
        }

        if (args && typeof args !== 'object') {
            throw new ArgumentError(`Argument args is expected to be an object, but got ${typeof model}`);
        }

        const body = {
            ...args,
            task: taskID,
            function: model.id,
        };

        return serverProxy.lambda.run(body);
    }

    async call(taskID, model, args): Promise<TrackerResults | InteractorResults | SerializedCollection> {
        if (!Number.isInteger(taskID) || taskID < 0) {
            throw new ArgumentError(`Argument taskID must be a positive integer. Got "${taskID}"`);
        }

        const body = { ...args, task: taskID };
        const result = await serverProxy.lambda.call(model.id, body);

        if (model.kind === ModelKind.INTERACTOR && typeof result === 'object') {
            if ('mask' in result) {
                // wrap old interactor interfaces for backward compatibility
                const maskHeight = result.mask.length;
                const maskWidth = result.mask[0].length;
                let rle = mask2Rle(result.mask.flat());
                if (rle.length < 2) {
                    rle = [0, 0, 0, 0, 0];
                } else {
                    rle.push(0, 0, maskWidth - 1, maskHeight - 1);
                }
                return { shapes: [{ points: rle, type: ShapeType.MASK, attributes: [] }] };
            }

            if (Array.isArray(result.shapes)) {
                return {
                    shapes: (result as InteractorResults).shapes.map((item) => ({
                        points: item.points,
                        attributes: Array.isArray(item.attributes) && item.attributes.every(
                            (attr) => typeof attr === 'object' &&
                                typeof attr.spec_id === 'number' &&
                                typeof attr.value === 'string',
                        ) ? item.attributes : [],
                        type: item.type ?? ShapeType.MASK,
                    })),
                };
            }
        }

        return result;
    }

    async requests(): Promise<SerializedFunctionRequest[]> {
        const lambdaRequests = await serverProxy.lambda.requests();
        return lambdaRequests
            .filter((request) => [RQStatus.QUEUED, RQStatus.STARTED].includes(request.status));
    }

    async cancel(requestID: string): Promise<void> {
        if (typeof requestID !== 'string') {
            throw new ArgumentError(`Request id argument is required to be a string. But got ${requestID}`);
        }

        await serverProxy.lambda.cancel(requestID);
        this.stopListening(requestID);
    }

    // One request for the current state, unlike "requests" works for finished and failed requests too
    async status(requestID: string): Promise<SerializedFunctionRequest> {
        return serverProxy.lambda.status(requestID);
    }

    async retry(requestID: string): Promise<SerializedFunctionRequest> {
        if (typeof requestID !== 'string') {
            throw new ArgumentError(`Request id argument is required to be a string. But got ${requestID}`);
        }

        return serverProxy.lambda.retry(requestID);
    }

    async listSnapshots(target: AutolabelSnapshotTarget): Promise<SerializedAutolabelSnapshot[]> {
        return serverProxy.lambda.snapshots.list(target);
    }

    async restoreSnapshot(snapshotID: string, target: AutolabelSnapshotTarget): Promise<void> {
        await serverProxy.lambda.snapshots.restore(snapshotID, target);
    }

    async listen(
        requestID: string,
        callback: LambdaStatusCallback,
    ): Promise<void> {
        if (requestID in this.listening) {
            if (!this.listening[requestID].onUpdate.includes(callback)) {
                this.listening[requestID].onUpdate.push(callback);
            }
            // already listening, avoid sending extra requests
            return;
        }

        this.listening[requestID] = {
            onUpdate: [callback],
            timeout: null,
            inFlight: false,
            abortController: null,
            lastStatus: RQStatus.QUEUED,
            lastProgress: 0,
            lastDetails: {
                processedFrames: 0,
                totalFrames: null,
                failedFrames: [],
                failedFramesCount: 0,
                speed: null,
            },
            lastPollAt: 0,
            consecutiveErrors: 0,
        };
        this.ensureVisibilityListener();
        this.schedulePoll(requestID, 0);
    }

    async hubSystemInfo(): Promise<HubSystemInfo> {
        return serverProxy.lambda.hub.systemInfo();
    }

    async hubListModels(): Promise<HubModelsListResponse> {
        return serverProxy.lambda.hub.listModels();
    }

    async hubGetModel(modelName: string): Promise<HubModelRecord> {
        return serverProxy.lambda.hub.getModel(modelName);
    }

    async hubUploadWeights(file: File, options?: HubUploadOptions): Promise<HubUploadResponse> {
        return serverProxy.lambda.hub.uploadWeights(file, options);
    }

    async hubDeleteUpload(uploadId: string): Promise<{ deleted: boolean; upload_id: string }> {
        return serverProxy.lambda.hub.deleteUpload(uploadId);
    }

    async hubInspectUpload(
        uploadId: string,
        payload?: HubInspectPayload,
        signal?: AbortSignal,
    ): Promise<HubInspectResponse> {
        return serverProxy.lambda.hub.inspectUpload(uploadId, payload, signal);
    }

    async hubRegisterModel(payload: HubRegisterModelPayload): Promise<HubModelRecord> {
        return serverProxy.lambda.hub.registerModel(payload);
    }

    async hubUpdateModel(
        modelName: string,
        payload: HubUpdateModelPayload,
    ): Promise<HubModelRecord> {
        return serverProxy.lambda.hub.updateModel(modelName, payload);
    }

    async hubDeleteModel(
        modelName: string,
        deleteWeights = false,
    ): Promise<HubDeleteModelResponse> {
        return serverProxy.lambda.hub.deleteModel(modelName, deleteWeights);
    }

    async hubLoadModel(modelName: string): Promise<HubLoadModelResponse> {
        return serverProxy.lambda.hub.loadModel(modelName);
    }

    async hubUnloadModel(modelName: string): Promise<HubUnloadModelResponse> {
        return serverProxy.lambda.hub.unloadModel(modelName);
    }

    async hubReloadModels(
        modelName?: string,
    ): Promise<{ reloaded: string[]; loaded_models: string[] }> {
        return serverProxy.lambda.hub.reloadModels(modelName);
    }

    async hubListVersions(modelName: string): Promise<HubVersionsResponse> {
        return serverProxy.lambda.hub.listVersions(modelName);
    }

    async hubReplaceWeights(
        modelName: string,
        payload: HubReplaceWeightsPayload,
    ): Promise<HubModelMutationResult> {
        return serverProxy.lambda.hub.replaceWeights(modelName, payload);
    }

    async hubRollbackModel(
        modelName: string,
        payload?: HubRollbackModelPayload,
    ): Promise<HubModelMutationResult> {
        return serverProxy.lambda.hub.rollbackModel(modelName, payload);
    }

    async hubPredictFile(
        modelName: string,
        imageBlob: Blob,
        filename: string,
        params?: HubPredictFileParams,
        signal?: AbortSignal,
    ): Promise<HubPredictionResult> {
        return serverProxy.lambda.hub.predictFile(modelName, imageBlob, filename, params, signal);
    }

    async hubFetchTaskFrame(
        taskId: number,
        frameNumber: number,
        quality: 'compressed' | 'original' = 'compressed',
        signal?: AbortSignal,
    ): Promise<Blob> {
        return serverProxy.lambda.hub.fetchTaskFrame(taskId, frameNumber, quality, signal);
    }

    async listPresets(
        filter: AutolabelPresetsFilter = {},
    ): Promise<PaginatedResource<SerializedAutolabelPreset>> {
        return serverProxy.lambda.presets.list(filter);
    }

    async createPreset(payload: AutolabelPresetCreatePayload): Promise<SerializedAutolabelPreset> {
        return serverProxy.lambda.presets.create(payload);
    }

    async updatePreset(
        id: number,
        payload: AutolabelPresetUpdatePayload,
    ): Promise<SerializedAutolabelPreset> {
        return serverProxy.lambda.presets.update(id, payload);
    }

    async deletePreset(id: number): Promise<void> {
        return serverProxy.lambda.presets.delete(id);
    }
}

export default new LambdaManager();
