// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

export type NavigationDirection = 1 | -1;

export interface PrefetchSelectionInput {
    currentChunkIndex: number;
    chunkCount: number;
    direction: NavigationDirection;
    decodedBlocksCacheSize: number;
    cachedChunks: ReadonlySet<number>;
    isPlaying?: boolean;
    forwardStep?: number;
    chunkSize?: number;
    currentFrameIndex?: number;
}

export function inferNavigationDirection(
    previousFrame: number | null,
    currentFrame: number,
    previousDirection: NavigationDirection = 1,
): NavigationDirection {
    if (previousFrame === null || currentFrame === previousFrame) {
        return previousDirection;
    }

    return currentFrame > previousFrame ? 1 : -1;
}

export function computeMaxPrefetchAhead(decodedBlocksCacheSize: number): number {
    if (decodedBlocksCacheSize <= 1) {
        return 0;
    }

    return Math.max(1, Math.floor(decodedBlocksCacheSize / 2));
}

export function chooseNextPrefetchChunk(input: PrefetchSelectionInput): number | null {
    const {
        currentChunkIndex,
        chunkCount,
        direction,
        decodedBlocksCacheSize,
        cachedChunks,
        isPlaying = false,
        forwardStep,
        chunkSize,
        currentFrameIndex,
    } = input;

    if (chunkCount <= 1 || currentChunkIndex < 0 || currentChunkIndex >= chunkCount) {
        return null;
    }

    const maxPrefetchAhead = computeMaxPrefetchAhead(decodedBlocksCacheSize);
    if (maxPrefetchAhead <= 0) {
        return null;
    }

    const effectiveDirection: NavigationDirection = isPlaying ? 1 : direction;

    if (
        chunkSize &&
        chunkSize > 0 &&
        currentFrameIndex !== undefined &&
        forwardStep &&
        forwardStep > chunkSize
    ) {
        const step = effectiveDirection * forwardStep;
        let probeFrameIndex = currentFrameIndex + step;
        let checkedChunks = 0;

        while (checkedChunks < maxPrefetchAhead) {
            const candidateChunk = Math.floor(probeFrameIndex / chunkSize);
            if (candidateChunk < 0 || candidateChunk >= chunkCount) {
                return null;
            }
            if (candidateChunk !== currentChunkIndex) {
                checkedChunks++;
                if (!cachedChunks.has(candidateChunk)) {
                    return candidateChunk;
                }
            }
            probeFrameIndex += step;
        }

        return null;
    }

    for (let offset = 1; offset <= maxPrefetchAhead; offset++) {
        const candidate = currentChunkIndex + effectiveDirection * offset;
        if (candidate < 0 || candidate >= chunkCount) {
            return null;
        }
        if (!cachedChunks.has(candidate)) {
            return candidate;
        }
    }

    return null;
}

export function shouldAbortPrefetch(
    inFlightPrefetchChunk: number | null,
    requestedChunkIndex: number,
    isRequestedChunkCached: boolean,
    desiredPrefetchChunk: number | null = null,
): boolean {
    if (inFlightPrefetchChunk === null) {
        return false;
    }

    if (!isRequestedChunkCached) {
        return inFlightPrefetchChunk !== requestedChunkIndex;
    }

    return desiredPrefetchChunk !== null && inFlightPrefetchChunk !== desiredPrefetchChunk;
}
