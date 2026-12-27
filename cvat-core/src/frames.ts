// Copyright (C) 2021-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import _, { range, sortedIndexOf } from 'lodash';
import {
    FrameDecoder, BlockType, DimensionType, ChunkQuality, decodeContextImages, RequestOutdatedError,
} from 'cvat-data';
import PluginRegistry from './plugins';
import { MediaType } from './enums';
import serverProxy, { PREVIEW_DEFAULT, PreviewResponse } from './server-proxy';
import { SerializedChapterMetaData, SerializedFramesMetaData } from './server-response-types';
import { ArgumentError } from './exceptions';
import { FieldUpdateTrigger } from './common';
import config from './config';
import {
    chooseNextPrefetchChunk,
    computeMaxPrefetchAhead,
    inferNavigationDirection,
    NavigationDirection,
    PrefetchSelectionInput,
    shouldAbortPrefetch,
} from './frames-prefetch';

export {
    chooseNextPrefetchChunk,
    computeMaxPrefetchAhead,
    inferNavigationDirection,
    shouldAbortPrefetch,
};
export type { NavigationDirection, PrefetchSelectionInput };

interface DemandRequestState {
    chunkIndex: number;
    controller: AbortController;
    aborted: boolean;
    error: unknown;
    promise: Promise<void>;
}

interface PrefetchRequestState {
    chunkIndex: number;
    controller: AbortController;
    aborted: boolean;
    promise: Promise<void>;
}

// frame storage by job id
const frameDataCache: Record<string, {
    metaFetchedTimestamp: number;
    chunkSize: number;
    mode: 'annotation' | 'interpolation';
    jobStartFrame: number;
    decodeForward: boolean;
    forwardStep: number;
    latestFrameDecodeRequest: number | null;
    latestContextImagesRequest: number | null;
    lastRequestedFrame: number | null;
    currentChunkIndex: number | null;
    direction: NavigationDirection;
    provider: FrameDecoder;
    decodedBlocksCacheSize: number;
    activeDemandRequest: DemandRequestState | null;
    activePrefetchRequest: PrefetchRequestState | null;
    activeContextRequest: Promise<Record<number, ImageBitmap>> | null;
    segmentFrameNumbers: number[];
    contextCache: Record<number, {
        data: Record<number, ImageBitmap>;
        timestamp: number;
        size: number;
    }>;
    getChunk: (chunkIndex: number, quality: ChunkQuality, signal?: AbortSignal) => Promise<ArrayBuffer>;
    getMeta: () => Promise<FramesMetaData>;
}> = {};

// frame meta data storage by job id
const frameMetaCacheSync: Record<string, FramesMetaData> = {};
const frameMetaCache: Record<string, Promise<FramesMetaData>> = new Proxy({}, {
    set(target, prop, value): boolean {
        if (typeof prop === 'string' && value instanceof Promise) {
            const result = Reflect.set(target, prop, value);

            // automatically update synced storage each time new promise set
            if (result) {
                value.then((metaData: FramesMetaData) => {
                    if (target[prop]) {
                        frameMetaCacheSync[prop] = metaData;
                    }
                }).catch(() => {
                    // do nothing
                });
            }

            return result;
        }
        return Reflect.set(target, prop, value);
    },
    deleteProperty(target, prop): boolean {
        if (typeof prop === 'string') {
            const result = Reflect.deleteProperty(target, prop);
            if (result) {
                delete frameMetaCacheSync[prop];
            }
            return result;
        }

        return Reflect.deleteProperty(target, prop);
    },
});

enum DeletedFrameState {
    DELETED = 'deleted',
    RESTORED = 'restored',
}

interface FramesMetaDataUpdatedData {
    cloudStorageId?: boolean;
    deletedFrames?: Record<number, DeletedFrameState>;
}

export class ChapterMetaData {
    readonly #title: string;

    constructor(initialData: SerializedChapterMetaData) {
        this.#title = initialData.title;
    }

    get title(): string {
        return this.#title;
    }
}

export class Chapter {
    public id: number;
    public start: number;
    public stop: number;
    public metadata: ChapterMetaData;
}

export class FramesMetaData {
    public chunkSize: number;
    public chapters: Chapter[] | null;
    public deletedFrames: Record<number, boolean>;
    public includedFrames: number[] | null;
    public frameFilter: string;
    public frames: {
        width: number;
        height: number;
        name: string;
        related_files: number;
    }[];
    public imageQuality: number;
    public size: number;
    public startFrame: number;
    public stopFrame: number;
    public frameStep: number;
    public chunkCount: number;
    public chunksUpdatedDate: string;
    public storage: string;
    public cloudStorageId: number | null;

    #updateTrigger: FieldUpdateTrigger;

    constructor(initialData: Omit<SerializedFramesMetaData, 'deleted_frames'> & { deleted_frames: Record<number, boolean> }) {
        const data: typeof initialData = {
            chunk_size: undefined,
            chapters: [],
            deleted_frames: {},
            included_frames: null,
            frame_filter: undefined,
            frames: [],
            image_quality: undefined,
            size: undefined,
            start_frame: undefined,
            stop_frame: undefined,
            chunks_updated_date: undefined,
            storage: undefined,
            cloud_storage_id: undefined,
        };

        this.#updateTrigger = new FieldUpdateTrigger();

        for (const property in data) {
            if (Object.prototype.hasOwnProperty.call(data, property) && property in initialData) {
                if (property === 'deleted_frames') {
                    const update = (frame: string, remove: boolean): void => {
                        const [state, oppositeState] = remove ?
                            [DeletedFrameState.DELETED, DeletedFrameState.RESTORED] :
                            [DeletedFrameState.RESTORED, DeletedFrameState.DELETED];
                        if (this.#updateTrigger.get(`deletedFrames:${frame}:${oppositeState}`)) {
                            this.#updateTrigger.resetField(`deletedFrames:${frame}:${oppositeState}`);
                        } else {
                            this.#updateTrigger.update(`deletedFrames:${frame}:${state}`);
                        }
                    };

                    const handler = {
                        set: (target, prop, value) => {
                            update(prop, value);
                            return Reflect.set(target, prop, value);
                        },
                        deleteProperty: (target, prop) => {
                            if (prop in target) {
                                update(prop, false);
                            }
                            return Reflect.deleteProperty(target, prop);
                        },
                    };
                    data[property] = new Proxy(initialData[property], handler);
                } else {
                    data[property] = initialData[property];
                }
            }
        }

        const frameStep: number = (() => {
            if (data.frame_filter) {
                const frameStepParts = data.frame_filter.split('=', 2);
                if (frameStepParts.length !== 2) {
                    throw new ArgumentError(`Invalid frame filter '${data.frame_filter}'`);
                }
                return +frameStepParts[1];
            }
            return 1;
        })();

        Object.defineProperties(
            this,
            Object.freeze({
                chunkSize: {
                    get: () => data.chunk_size,
                },
                chapters: {
                    get: () => data.chapters,
                },
                deletedFrames: {
                    get: () => data.deleted_frames,
                },
                includedFrames: {
                    get: () => data.included_frames,
                },
                frameFilter: {
                    get: () => data.frame_filter,
                },
                imageQuality: {
                    get: () => data.image_quality,
                },
                size: {
                    get: () => data.size,
                },
                startFrame: {
                    get: () => data.start_frame,
                },
                stopFrame: {
                    get: () => data.stop_frame,
                },
                frameStep: {
                    get: () => frameStep,
                },
                chunksUpdatedDate: {
                    get: () => data.chunks_updated_date,
                },
                storage: {
                    get: () => data.storage,
                },
                cloudStorageId: {
                    get: () => data.cloud_storage_id,
                    set: (cloudStorageId) => {
                        this.#updateTrigger.update('cloudStorageId');
                        data.cloud_storage_id = cloudStorageId;
                    },
                },
            }),
        );

        const frameNumbers = this.getDataFrameNumbers();
        const chunkCount: number = Math.ceil(frameNumbers.length / this.chunkSize);

        let framesInfo = [];
        if (initialData.frames.length === 1) {
            // it may be a videofile or one image
            framesInfo = frameNumbers.map(() => initialData.frames[0]);
        } else if (this.includedFrames?.length) {
            // Only simple GT jobs have includedFrames, so this condition works only for them
            const framesNumbers = new Set(this.includedFrames.map((dataFrameNumber: number) => (
                Math.floor((dataFrameNumber - this.startFrame) / this.frameStep)
            )));
            // Frames must contain placeholders on positions out of includedFrames.
            // That is, we can use frames with indices corresponding to frame numbers
            framesInfo = initialData.frames.filter((frame, idx) => framesNumbers.has(idx));
        } else {
            framesInfo = initialData.frames;
        }

        Object.defineProperties(
            this,
            Object.freeze({
                chunkCount: {
                    get: () => chunkCount,
                },
                frames: {
                    get: () => framesInfo,
                },
            }),
        );
    }

    getDataFrameNumber(jobRelativeFrame: number): number {
        return this.frameStep * jobRelativeFrame + this.startFrame;
    }

    getJobRelativeFrameNumber(dataFrameNumber: number): number {
        return (dataFrameNumber - this.startFrame) / this.frameStep;
    }

    getUpdated(): FramesMetaDataUpdatedData {
        const updatedFields: FramesMetaDataUpdatedData = {};
        for (const key of Object.keys(this.#updateTrigger.getUpdated(this))) {
            if (key.startsWith('deletedFrames')) {
                updatedFields.deletedFrames = updatedFields.deletedFrames ?? {};
                const [, frame, state] = key.split(':');
                updatedFields.deletedFrames[frame] = state;
            } else if (key === 'cloudStorageId') {
                updatedFields.cloudStorageId = true;
            }
        }
        return updatedFields;
    }

    hasUnsavedChanges(): boolean {
        return Object.keys(this.getUpdated()).length > 0;
    }

    resetUpdated(): void {
        this.#updateTrigger.reset();
    }

    getFrameIndex(dataFrameNumber: number): number {
        // Here we use absolute (task source data) frame numbers.
        // TODO: migrate from data frame numbers to local frame numbers to simplify code.
        // Requires server changes in api/jobs/{id}/data/meta/
        // for included_frames, start_frame, stop_frame fields

        if (dataFrameNumber < this.startFrame || dataFrameNumber > this.stopFrame) {
            throw new ArgumentError(`Frame number ${dataFrameNumber} doesn't belong to the job`);
        }

        let frameIndex = null;
        if (this.includedFrames) {
            frameIndex = sortedIndexOf(this.includedFrames, dataFrameNumber);
            if (frameIndex === -1) {
                throw new ArgumentError(`Frame number ${dataFrameNumber} doesn't belong to the job`);
            }
        } else {
            frameIndex = Math.floor((dataFrameNumber - this.startFrame) / this.frameStep);
        }
        return frameIndex;
    }

    getFrameChunkIndex(dataFrameNumber: number): number {
        return Math.floor(this.getFrameIndex(dataFrameNumber) / this.chunkSize);
    }

    getSegmentFrameNumbers(jobStartFrame: number): number[] {
        const frames = this.getDataFrameNumbers();
        return frames.map((frame) => this.getJobRelativeFrameNumber(frame) + jobStartFrame);
    }

    getDataFrameNumbers(): number[] {
        if (this.includedFrames) {
            return this.includedFrames.slice(0);
        }

        return range(this.startFrame, this.stopFrame + 1, this.frameStep);
    }
}

export class FrameData {
    public readonly filename: string;
    public readonly width: number;
    public readonly height: number;
    public readonly number: number;
    public readonly relatedFiles: number;
    public readonly deleted: boolean;
    public readonly jobID: number;

    constructor({
        width,
        height,
        name,
        jobID,
        frameNumber,
        deleted,
        related_files: relatedFiles,
    }) {
        Object.defineProperties(
            this,
            Object.freeze({
                filename: {
                    value: name,
                    writable: false,
                },
                width: {
                    value: width,
                    writable: false,
                },
                height: {
                    value: height,
                    writable: false,
                },
                jobID: {
                    value: jobID,
                    writable: false,
                },
                number: {
                    value: frameNumber,
                    writable: false,
                },
                relatedFiles: {
                    value: relatedFiles,
                    writable: false,
                },
                deleted: {
                    value: deleted,
                    writable: false,
                },
            }),
        );
    }

    async data(onServerRequest = () => {}): Promise<{
        renderWidth: number;
        renderHeight: number;
        imageData: ImageBitmap | Blob;
    }> {
        const result = await PluginRegistry.apiWrapper.call(this, FrameData.prototype.data, onServerRequest);
        return result;
    }
}

function isAbortError(error: unknown): boolean {
    return error instanceof Error && error.name === 'AbortError';
}

function cancelPrefetch(jobID: number): void {
    const cache = frameDataCache[jobID];
    if (!cache?.activePrefetchRequest) {
        return;
    }

    const request = cache.activePrefetchRequest;
    cache.activePrefetchRequest = null;
    request.aborted = true;
    request.controller.abort();
}

function cancelDemand(jobID: number): void {
    const cache = frameDataCache[jobID];
    if (!cache?.activeDemandRequest) {
        return;
    }

    const request = cache.activeDemandRequest;
    cache.activeDemandRequest = null;
    request.aborted = true;
    request.controller.abort();
}

function schedulePrefetch(jobID: number, meta: FramesMetaData): void {
    const cache = frameDataCache[jobID];
    if (
        !cache ||
        cache.currentChunkIndex === null ||
        cache.activeDemandRequest !== null ||
        cache.decodedBlocksCacheSize <= 1
    ) {
        return;
    }

    const { currentChunkIndex } = cache;
    const cachedChunks = new Set<number>(cache.provider.cachedChunks(false));
    let currentFrameIndex: number | undefined;
    if (cache.lastRequestedFrame !== null) {
        try {
            const dataFrameNumber = meta.getDataFrameNumber(cache.lastRequestedFrame - cache.jobStartFrame);
            currentFrameIndex = meta.getFrameIndex(dataFrameNumber);
        } catch {
            currentFrameIndex = undefined;
        }
    }

    const desiredChunk = chooseNextPrefetchChunk({
        currentChunkIndex,
        chunkCount: meta.chunkCount,
        direction: cache.direction,
        decodedBlocksCacheSize: cache.decodedBlocksCacheSize,
        cachedChunks,
        isPlaying: cache.decodeForward,
        forwardStep: cache.forwardStep,
        chunkSize: cache.chunkSize,
        currentFrameIndex,
    });

    if (
        shouldAbortPrefetch(
            cache.activePrefetchRequest?.chunkIndex ?? null,
            currentChunkIndex,
            true,
            desiredChunk,
        )
    ) {
        cancelPrefetch(jobID);
    }

    if (cache.activePrefetchRequest !== null || desiredChunk === null || desiredChunk === currentChunkIndex) {
        return;
    }

    const controller = new AbortController();
    let resolvePrefetch!: () => void;
    const promise = new Promise<void>((resolvePromise) => {
        resolvePrefetch = resolvePromise;
    });

    const prefetchState: PrefetchRequestState = {
        chunkIndex: desiredChunk,
        controller,
        aborted: false,
        promise,
    };
    cache.activePrefetchRequest = prefetchState;

    const releasePrefetch = (chainNext: boolean): void => {
        if (cache.activePrefetchRequest === prefetchState) {
            cache.activePrefetchRequest = null;
        }
        resolvePrefetch();
        if (
            chainNext &&
            !prefetchState.aborted &&
            frameDataCache[jobID] === cache &&
            cache.activeDemandRequest === null
        ) {
            schedulePrefetch(jobID, meta);
        }
    };

    cache.getChunk(desiredChunk, ChunkQuality.COMPRESSED, controller.signal).then((chunk: ArrayBuffer) => {
        if (
            prefetchState.aborted ||
            frameDataCache[jobID] !== cache ||
            cache.activePrefetchRequest !== prefetchState ||
            cache.activeDemandRequest !== null ||
            cache.decodedBlocksCacheSize <= 1 ||
            cache.provider.isChunkCached(desiredChunk)
        ) {
            releasePrefetch(false);
            return;
        }

        if (cache.currentChunkIndex !== null) {
            cache.provider.setProtectedChunk(cache.currentChunkIndex);
        }

        const chunkFrameNumbers = cache.segmentFrameNumbers.slice(
            desiredChunk * cache.chunkSize,
            (desiredChunk + 1) * cache.chunkSize,
        );
        if (!chunkFrameNumbers.length) {
            releasePrefetch(false);
            return;
        }

        cache.provider.requestDecodeBlock(
            chunk,
            desiredChunk,
            chunkFrameNumbers,
            () => {},
            () => {
                releasePrefetch(true);
            },
            () => {
                releasePrefetch(false);
            },
        );
    }).catch(() => {
        releasePrefetch(false);
    });
}

Object.defineProperty(FrameData.prototype.data, 'implementation', {
    async value(this: FrameData, onServerRequest) {
        const cache = frameDataCache[this.jobID];
        if (!cache) {
            return Promise.reject(this.number);
        }

        const requestId = +_.uniqueId();
        cache.latestFrameDecodeRequest = requestId;
        const meta = await cache.getMeta();
        if (frameDataCache[this.jobID] !== cache) {
            return Promise.reject(this.number);
        }

        if (cache.latestFrameDecodeRequest !== requestId) {
            // A newer request must not take away a frame that is ready:
            // the canvas and a tool often ask for the same frame at the same time.
            const readyFrame = cache.provider.frame(this.number);
            if (readyFrame) {
                return { renderWidth: this.width, renderHeight: this.height, imageData: readyFrame };
            }
            return Promise.reject(this.number);
        }

        const requestedDataFrameNumber = meta.getDataFrameNumber(this.number - cache.jobStartFrame);
        const chunkIndex = meta.getFrameChunkIndex(requestedDataFrameNumber);

        cache.direction = inferNavigationDirection(
            cache.lastRequestedFrame,
            this.number,
            cache.direction,
        );
        cache.lastRequestedFrame = this.number;
        cache.currentChunkIndex = chunkIndex;
        cache.provider.setProtectedChunk(chunkIndex);

        const cachedFrame = cache.provider.frame(this.number);
        if (cachedFrame) {
            if (cache.activeDemandRequest && cache.activeDemandRequest.chunkIndex !== chunkIndex) {
                cancelDemand(this.jobID);
            }
            schedulePrefetch(this.jobID, meta);
            return {
                renderWidth: this.width,
                renderHeight: this.height,
                imageData: cachedFrame,
            };
        }

        onServerRequest();

        if (shouldAbortPrefetch(cache.activePrefetchRequest?.chunkIndex ?? null, chunkIndex, false)) {
            cancelPrefetch(this.jobID);
        }

        if (cache.activeDemandRequest && cache.activeDemandRequest.chunkIndex !== chunkIndex) {
            cancelDemand(this.jobID);
        }

        if (cache.activePrefetchRequest && cache.activePrefetchRequest.chunkIndex === chunkIndex) {
            await cache.activePrefetchRequest.promise;
            if (frameDataCache[this.jobID] !== cache || cache.latestFrameDecodeRequest !== requestId) {
                throw this.number;
            }

            const prefetchedFrame = cache.provider.frame(this.number);
            if (prefetchedFrame) {
                schedulePrefetch(this.jobID, meta);
                return {
                    renderWidth: this.width,
                    renderHeight: this.height,
                    imageData: prefetchedFrame,
                };
            }
        }

        if (cache.activeDemandRequest && cache.activeDemandRequest.chunkIndex === chunkIndex) {
            const existingDemand = cache.activeDemandRequest;
            await existingDemand.promise;
            if (frameDataCache[this.jobID] !== cache || cache.latestFrameDecodeRequest !== requestId) {
                throw this.number;
            }

            const demandFrame = cache.provider.frame(this.number);
            if (demandFrame) {
                schedulePrefetch(this.jobID, meta);
                return {
                    renderWidth: this.width,
                    renderHeight: this.height,
                    imageData: demandFrame,
                };
            }

            if (existingDemand.error && !existingDemand.aborted && !isAbortError(existingDemand.error)) {
                throw existingDemand.error;
            }
        }

        const controller = new AbortController();
        let resolveDemandPromise!: () => void;
        const demandPromise = new Promise<void>((resolvePromise) => {
            resolveDemandPromise = resolvePromise;
        });

        const demandState: DemandRequestState = {
            chunkIndex,
            controller,
            aborted: false,
            error: null,
            promise: demandPromise,
        };
        cache.activeDemandRequest = demandState;

        return new Promise<{
            renderWidth: number;
            renderHeight: number;
            imageData: ImageBitmap | Blob;
        }>((resolve, reject) => {
            let wasResolved = false;

            const finishDemand = (): void => {
                if (cache.activeDemandRequest === demandState) {
                    cache.activeDemandRequest = null;
                }
                resolveDemandPromise();
            };

            const failDemand = (error: unknown): void => {
                demandState.error = error;
                finishDemand();
                if (
                    demandState.aborted ||
                    isAbortError(error) ||
                    error instanceof RequestOutdatedError ||
                    frameDataCache[this.jobID] !== cache ||
                    cache.latestFrameDecodeRequest !== requestId
                ) {
                    reject(this.number);
                } else {
                    reject(error);
                }
            };

            cache.getChunk(chunkIndex, ChunkQuality.COMPRESSED, controller.signal).then((chunk: ArrayBuffer) => {
                if (
                    demandState.aborted ||
                    frameDataCache[this.jobID] !== cache ||
                    cache.latestFrameDecodeRequest !== requestId
                ) {
                    finishDemand();
                    reject(this.number);
                    return;
                }

                const chunkFrameNumbers = cache.segmentFrameNumbers.slice(
                    chunkIndex * cache.chunkSize,
                    (chunkIndex + 1) * cache.chunkSize,
                );

                cache.provider.requestDecodeBlock(
                    chunk,
                    chunkIndex,
                    chunkFrameNumbers,
                    (_frame: number, bitmap: ImageBitmap | Blob) => {
                        if (cache.decodeForward || demandState.aborted) {
                            // resolve immediately only if is not playing
                            return;
                        }

                        if (
                            frameDataCache[this.jobID] === cache &&
                            cache.latestFrameDecodeRequest === requestId &&
                            this.number === _frame
                        ) {
                            wasResolved = true;
                            resolve({
                                renderWidth: this.width,
                                renderHeight: this.height,
                                imageData: bitmap,
                            });
                        }
                    },
                    () => {
                        finishDemand();
                        if (demandState.aborted || frameDataCache[this.jobID] !== cache) {
                            if (!wasResolved) {
                                reject(this.number);
                            }
                            return;
                        }

                        if (cache.latestFrameDecodeRequest === requestId && !wasResolved) {
                            const decodedFrame = cache.provider.frame(this.number);
                            if (decodedFrame) {
                                wasResolved = true;
                                resolve({
                                    renderWidth: this.width,
                                    renderHeight: this.height,
                                    imageData: decodedFrame,
                                });
                            } else {
                                reject(this.number);
                            }
                        } else if (!wasResolved) {
                            reject(this.number);
                        }

                        if (cache.currentChunkIndex !== null) {
                            schedulePrefetch(this.jobID, meta);
                        }
                    },
                    (error: Error | RequestOutdatedError) => {
                        failDemand(error);
                    },
                );
            }).catch((error: unknown) => {
                failDemand(error);
            });
        });
    },
    writable: false,
});

function mergeMetaData(
    nextData: SerializedFramesMetaData,
    previousData?: Promise<FramesMetaData>,
): Promise<FramesMetaData> {
    const framesMetaData = new FramesMetaData({
        ...nextData,
        deleted_frames: Object.fromEntries(nextData.deleted_frames.map((_frame) => [_frame, true])),
    });

    if (previousData instanceof Promise) {
        return previousData.then((prevMeta) => {
            const updatedFields = prevMeta.getUpdated();
            if (updatedFields.deletedFrames) {
                for (const [frame, state] of Object.entries(updatedFields.deletedFrames)) {
                    if (state === DeletedFrameState.DELETED) {
                        framesMetaData.deletedFrames[frame] = true;
                    } else if (state === DeletedFrameState.RESTORED) {
                        delete framesMetaData.deletedFrames[frame];
                    }
                }
            }

            if (updatedFields.cloudStorageId) {
                framesMetaData.cloudStorageId = prevMeta.cloudStorageId;
            }

            return framesMetaData;
        });
    }

    return Promise.resolve(framesMetaData);
}

export function hasUnsavedFrameChanges(jobID: number): boolean {
    return frameMetaCacheSync[jobID]?.hasUnsavedChanges() ?? false;
}

export function getJobFramesMetaSync(jobID: number): FramesMetaData {
    const cached = frameMetaCacheSync[jobID];
    if (!cached) {
        throw new Error('Frames meta cache was not initialized for this job');
    }
    return cached;
}

export function getFramesMeta(type: 'job' | 'task', id: number, forceReload = false): Promise<FramesMetaData> {
    if (type === 'task') {
        // we do not cache task meta currently. So, each new call will results to the server request
        return serverProxy.frames.getMeta('task', id).then((serialized) => (
            new FramesMetaData({
                ...serialized,
                deleted_frames: Object.fromEntries(serialized.deleted_frames.map((_frame) => [_frame, true])),
            })
        ));
    }

    if (!(id in frameMetaCache) || forceReload) {
        const previousCache = frameMetaCache[id];
        frameMetaCache[id] = new Promise((resolve, reject) => {
            serverProxy.frames.getMeta('job', id).then((serialized) => {
                // When we get new framesMetaData from server there can be some unsaved data
                // here we merge new meta data with cached one
                mergeMetaData(serialized, previousCache).then((mergedData) => {
                    resolve(mergedData);
                });
            }).catch((error: unknown) => {
                delete frameMetaCache[id];
                if (previousCache instanceof Promise) {
                    frameMetaCache[id] = previousCache;
                }
                reject(error);
            });
        });
    }

    return frameMetaCache[id];
}

function saveMeta(meta: FramesMetaData, session: 'job' | 'task', id: number): Promise<FramesMetaData> {
    const newMeta = new Promise<FramesMetaData>((resolve, reject) => {
        serverProxy.frames.saveMeta(session, id, {
            deleted_frames: Object.keys(meta.deletedFrames).map((frame) => +frame),
            cloud_storage_id: meta.cloudStorageId,
        }).then((serverMeta) => {
            const updatedMetaData = new FramesMetaData({
                ...serverMeta,
                deleted_frames: Object.fromEntries(serverMeta.deleted_frames.map((_frame) => [_frame, true])),
            });
            resolve(updatedMetaData);
        }).catch((error) => {
            if (session === 'job') {
                frameMetaCache[id] = Promise.resolve(meta);
            }
            reject(error);
        });
    });

    if (session === 'job') {
        frameMetaCache[id] = newMeta;
    }

    return newMeta;
}

async function refreshJobCacheIfOutdated(jobID: number): Promise<void> {
    const cached = frameDataCache[jobID];
    if (!cached) {
        throw new Error('Frames meta cache was not initialized for this job');
    }

    const isOutdated = (Date.now() - cached.metaFetchedTimestamp) > config.jobMetaDataReloadPeriod;

    if (isOutdated) {
        // get metadata again if outdated
        const prevMeta = await cached.getMeta();
        const meta = await getFramesMeta('job', jobID, true);
        if (new Date(meta.chunksUpdatedDate) > new Date(prevMeta.chunksUpdatedDate)) {
            // chunks were re-defined. Existing data not relevant anymore
            // currently we only re-write meta, remove all cached frames from provider and clear cached context images
            // other parameters (e.g. chunkSize) are not supposed to be changed
            cached.provider.cleanup(Number.MAX_SAFE_INTEGER);
            for (const frame of Object.keys(cached.contextCache)) {
                for (const image of Object.values(cached.contextCache[+frame].data)) {
                    // close images to immediate memory release
                    image.close();
                }
            }
            cached.contextCache = {};
        }

        cached.metaFetchedTimestamp = Date.now();
    }
}

export async function getContextImage(
    jobID: number,
    frame: number,
    getImageContext: (frame: number) => Promise<ArrayBuffer>,
): Promise<Record<string, ImageBitmap>> {
    if (!(jobID in frameDataCache)) {
        throw new Error(
            'Frame data was not initialized for this job. Try first requesting any frame.',
        );
    }

    const frameData = frameDataCache[jobID];
    const meta = await frameData.getMeta();
    const requestId = frame;
    const { jobStartFrame } = frameData;
    const dataFrameNumber = meta.getDataFrameNumber(frame - jobStartFrame);
    const frameIndex = meta.getFrameIndex(dataFrameNumber);
    const { related_files: relatedFiles } = meta.frames[frameIndex];
    return new Promise<Record<string, ImageBitmap>>((resolve, reject) => {
        if (relatedFiles === 0) {
            resolve({});
        } else if (frame in frameData.contextCache) {
            resolve(frameData.contextCache[frame].data);
        } else {
            frameData.latestContextImagesRequest = requestId;
            const executor = (): void => {
                if (frameData.latestContextImagesRequest !== requestId) {
                    reject(frame);
                } else if (frame in frameData.contextCache) {
                    resolve(frameData.contextCache[frame].data);
                } else {
                    frameData.activeContextRequest = getImageContext(frame)
                        .then((encodedImages) => decodeContextImages(encodedImages, 0, relatedFiles));
                    frameData.activeContextRequest.then((images) => {
                        const size = Object.values(images)
                            .reduce((acc, image) => acc + image.width * image.height * 4, 0);
                        const totalSize = Object.values(frameData.contextCache)
                            .reduce((acc, item) => acc + item.size, 0);
                        if (totalSize > 512 * 1024 * 1024) {
                            const [leastTimestampFrame] = Object.entries(frameData.contextCache)
                                .sort(([, item1], [, item2]) => item1.timestamp - item2.timestamp)[0];
                            delete frameData.contextCache[leastTimestampFrame];
                        }

                        frameData.contextCache[frame] = {
                            data: images,
                            timestamp: Date.now(),
                            size,
                        };

                        if (frameData.latestContextImagesRequest !== requestId) {
                            reject(frame);
                        } else {
                            resolve(images);
                        }
                    }).finally(() => {
                        frameData.activeContextRequest = null;
                    });
                }
            };

            if (!frameData.activeContextRequest) {
                executor();
            } else {
                const checkAndExecute = (): void => {
                    if (frameData.activeContextRequest) {
                        // if we just execute in finally
                        // it might raise multiple server requests for context images
                        // if the promise was pending before and several requests came for the same frame
                        // all these requests will stuck on "finally"
                        // and when the promise is fulfilled, it will run all the microtasks
                        // since they all have the same request id, all they will perform in executor()
                        frameData.activeContextRequest.finally(() => setTimeout(checkAndExecute));
                    } else {
                        executor();
                    }
                };

                setTimeout(checkAndExecute);
            }
        }
    });
}

export function decodePreview(preview: Blob): Promise<string> {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => {
            resolve(reader.result as string);
        };
        reader.onerror = (error) => {
            reject(error);
        };
        reader.readAsDataURL(preview);
    });
}

export async function resolvePreviewResponse(
    response: PreviewResponse,
    mediaType?: MediaType,
): Promise<string> {
    if (response === PREVIEW_DEFAULT) {
        return (mediaType && config.previewPlaceholders[mediaType]) || '';
    }

    if (response) {
        return decodePreview(response);
    }

    return '';
}

export async function getFrame(
    jobID: number,
    chunkSize: number,
    chunkType: 'video' | 'imageset',
    mode: 'interpolation' | 'annotation', // todo: obsolete, need to remove
    frame: number,
    jobStartFrame: number,
    isPlaying: boolean,
    step: number,
    dimension: DimensionType,
    getChunk: (chunkIndex: number, quality: ChunkQuality, signal?: AbortSignal) => Promise<ArrayBuffer>,
): Promise<FrameData> {
    const dataCacheExists = jobID in frameDataCache;

    if (!dataCacheExists) {
        const blockType = chunkType === 'video' ? BlockType.MP4VIDEO : BlockType.ARCHIVE;
        const meta = await getFramesMeta('job', jobID);

        const mean = meta.frames.reduce((a, b) => a + b.width * b.height, 0) / meta.frames.length;
        const stdDev = Math.sqrt(
            meta.frames.map((x) => (x.width * x.height - mean) ** 2).reduce((a, b) => a + b) /
            meta.frames.length,
        );

        // limit of decoded frames cache by 2GB
        const decodedBlocksCacheSize = Math.min(
            Math.floor((2048 * 1024 * 1024) / ((mean + stdDev) * 4 * chunkSize)) || 1, 10,
        );

        const dataFrameNumberGetter = (frameNumber: number): number => (
            meta.getDataFrameNumber(frameNumber - jobStartFrame)
        );

        frameDataCache[jobID] = {
            metaFetchedTimestamp: Date.now(),
            chunkSize,
            mode,
            jobStartFrame,
            segmentFrameNumbers: meta.getSegmentFrameNumbers(jobStartFrame),
            decodeForward: Boolean(isPlaying),
            forwardStep: step || 1,
            lastRequestedFrame: null,
            currentChunkIndex: null,
            direction: 1,
            provider: new FrameDecoder(
                blockType,
                decodedBlocksCacheSize,
                (frameNumber: number): number => (
                    meta.getFrameChunkIndex(dataFrameNumberGetter(frameNumber))
                ),
                dimension,
            ),
            decodedBlocksCacheSize,
            activeDemandRequest: null,
            activePrefetchRequest: null,
            activeContextRequest: null,
            latestFrameDecodeRequest: null,
            latestContextImagesRequest: null,
            contextCache: {},
            getChunk,
            getMeta: () => {
                const cached = frameMetaCache[jobID];
                if (!(cached instanceof Promise)) {
                    throw new Error('Frame meta data is not initialized');
                }
                return cached;
            },
        };
    }

    // basically the following functions may be affected if job cache is outdated
    // - getFrame
    // - getContextImage
    // - getCachedChunks
    // And from this idea we should call refreshJobCacheIfOutdated from each one
    // However, following from the order, these methods are usually called
    // it may lead to even more confusing behaviour
    //
    // Usually user first receives frame, then user receives ranges and finally user receives context images
    // In this case (extremely rare, but nevertheless possible) user may get context images related to another frame
    // - if cache gets outdated after getFrame() call
    // - and before getContextImage() call
    // - and both calls refer to the same frame that is refreshed honeypot frame and this frame has context images
    // Thus, it is better to only call `refreshJobCacheIfOutdated` from getFrame()
    await refreshJobCacheIfOutdated(jobID);

    const framesMetaData = await frameDataCache[jobID].getMeta();
    const dataFrameNumber = framesMetaData.getDataFrameNumber(frame - jobStartFrame);
    const frameIndex = framesMetaData.getFrameIndex(dataFrameNumber);
    const frameMeta = framesMetaData.frames[frameIndex];
    frameDataCache[jobID].provider.setRenderSize(frameMeta.width, frameMeta.height);
    frameDataCache[jobID].decodeForward = Boolean(isPlaying);
    frameDataCache[jobID].forwardStep = step || 1;

    const meta = await frameDataCache[jobID].getMeta();

    return new FrameData({
        width: frameMeta.width,
        height: frameMeta.height,
        name: frameMeta.name,
        related_files: frameMeta.related_files,
        frameNumber: frame,
        deleted: frame in meta.deletedFrames,
        jobID,
    });
}

export async function deleteFrame(jobID: number, frame: number): Promise<void> {
    const meta = await frameMetaCache[jobID];
    meta.deletedFrames[frame] = true;
}

export async function restoreFrame(jobID: number, frame: number): Promise<void> {
    const meta = await frameMetaCache[jobID];
    delete meta.deletedFrames[frame];
}

export async function patchMeta(id: number, meta?: FramesMetaData, session: 'job' | 'task' = 'job'): Promise<FramesMetaData> {
    const oldMeta = (session === 'job' ? await frameMetaCache[id] : meta);
    const updatedFields = oldMeta.getUpdated();
    if (Object.keys(updatedFields).length) {
        const newMeta = await saveMeta(oldMeta, session, id);
        return session === 'job' ? frameMetaCache[id] : newMeta;
    }
    return oldMeta;
}

export async function findFrame(
    jobID: number,
    frameFrom: number,
    frameTo: number,
    filters: { offset?: number, notDeleted: boolean, chapterMark?: boolean },
): Promise<number | null> {
    const offset = filters.offset || 1;
    const chapterMark = filters.chapterMark || false;
    const meta = await getFramesMeta('job', jobID);

    const sign = Math.sign(frameTo - frameFrom);
    const predicate = sign > 0 ? (frame) => frame <= frameTo : (frame) => frame >= frameTo;
    const update = sign > 0 ? (frame) => frame + 1 : (frame) => frame - 1;
    let framesCounter = 0;
    let lastUndeletedFrame = null;
    const check = (frame): boolean => {
        if (meta.includedFrames) {
            // meta.includedFrames contains absolute frame numbers
            const jobStartFrame = 0; // this is only true when includedFrames is set
            return (
                meta.includedFrames.includes(meta.getDataFrameNumber(frame - jobStartFrame))
            ) && (!filters.notDeleted || !(frame in meta.deletedFrames));
        }

        if (filters.notDeleted) {
            return !(frame in meta.deletedFrames);
        }

        if (chapterMark) {
            return meta.chapters.some((chapter) => chapter.start === frame);
        }

        return true;
    };
    for (let frame = frameFrom; predicate(frame); frame = update(frame)) {
        if (check(frame)) {
            lastUndeletedFrame = frame;
            framesCounter++;
            if (framesCounter === offset) {
                return lastUndeletedFrame;
            }
        }
    }

    return lastUndeletedFrame;
}

export function getCachedChunks(jobID: number): number[] {
    if (!(jobID in frameDataCache)) {
        return [];
    }

    return frameDataCache[jobID].provider.cachedChunks(true);
}

export async function getJobFrameNumbers(jobID: number): Promise<number[]> {
    if (!(jobID in frameDataCache)) {
        return [];
    }

    const { segmentFrameNumbers } = frameDataCache[jobID];
    return segmentFrameNumbers.slice(0);
}

export function clear(jobID: number): void {
    if (jobID in frameDataCache) {
        cancelPrefetch(jobID);
        cancelDemand(jobID);
        frameDataCache[jobID].provider.close();
        for (const contextImagesByFrame of Object.values(frameDataCache[jobID].contextCache)) {
            for (const image of Object.values(contextImagesByFrame.data)) {
                image.close();
            }
        }

        delete frameDataCache[jobID];
    }

    if (jobID in frameMetaCache) {
        delete frameMetaCache[jobID];
    }
}
