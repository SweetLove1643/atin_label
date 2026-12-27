// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    chooseNextPrefetchChunk,
    computeMaxPrefetchAhead,
    inferNavigationDirection,
    shouldAbortPrefetch,
} from '../src/frames-prefetch.ts';

test('inferNavigationDirection tracks initial, forward, backward, and stationary moves', () => {
    assert.equal(inferNavigationDirection(null, 0), 1);
    assert.equal(inferNavigationDirection(null, 50, -1), -1);
    assert.equal(inferNavigationDirection(0, 1, 1), 1);
    assert.equal(inferNavigationDirection(10, 9, 1), -1);
    assert.equal(inferNavigationDirection(9, 9, -1), -1);
    assert.equal(inferNavigationDirection(9, 9, 1), 1);
});

test('computeMaxPrefetchAhead respects cache capacity ceiling', () => {
    assert.equal(computeMaxPrefetchAhead(0), 0);
    assert.equal(computeMaxPrefetchAhead(1), 0);
    assert.equal(computeMaxPrefetchAhead(2), 1);
    assert.equal(computeMaxPrefetchAhead(3), 1);
    assert.equal(computeMaxPrefetchAhead(4), 2);
    assert.equal(computeMaxPrefetchAhead(6), 3);
    assert.equal(computeMaxPrefetchAhead(10), 5);
});

test('chooseNextPrefetchChunk prefetches immediately on frame 0 without waiting for half chunk', () => {
    assert.equal(
        chooseNextPrefetchChunk({
            currentChunkIndex: 0,
            chunkCount: 10,
            direction: 1,
            decodedBlocksCacheSize: 6,
            cachedChunks: new Set([0]),
            currentFrameIndex: 0,
            chunkSize: 36,
        }),
        1,
    );
});

test('chooseNextPrefetchChunk skips already cached chunks up to prefetch ceiling', () => {
    assert.equal(
        chooseNextPrefetchChunk({
            currentChunkIndex: 2,
            chunkCount: 10,
            direction: 1,
            decodedBlocksCacheSize: 6, // max ahead = 3 -> checks 3, 4, 5
            cachedChunks: new Set([2, 3, 4]),
        }),
        5,
    );

    assert.equal(
        chooseNextPrefetchChunk({
            currentChunkIndex: 2,
            chunkCount: 10,
            direction: 1,
            decodedBlocksCacheSize: 6, // max ahead = 3 -> 3, 4, 5 all cached
            cachedChunks: new Set([2, 3, 4, 5]),
        }),
        null,
    );
});

test('chooseNextPrefetchChunk prefetches backward when navigating backward and respects start boundary', () => {
    assert.equal(
        chooseNextPrefetchChunk({
            currentChunkIndex: 4,
            chunkCount: 10,
            direction: -1,
            decodedBlocksCacheSize: 6,
            cachedChunks: new Set([4]),
        }),
        3,
    );

    assert.equal(
        chooseNextPrefetchChunk({
            currentChunkIndex: 4,
            chunkCount: 10,
            direction: -1,
            decodedBlocksCacheSize: 4, // max ahead = 2 -> checks 3, 2
            cachedChunks: new Set([4, 3]),
        }),
        2,
    );

    assert.equal(
        chooseNextPrefetchChunk({
            currentChunkIndex: 0,
            chunkCount: 10,
            direction: -1,
            decodedBlocksCacheSize: 6,
            cachedChunks: new Set([0]),
        }),
        null,
    );
});

test('chooseNextPrefetchChunk respects end boundary, playing override, and minimal cache', () => {
    assert.equal(
        chooseNextPrefetchChunk({
            currentChunkIndex: 9,
            chunkCount: 10,
            direction: 1,
            decodedBlocksCacheSize: 6,
            cachedChunks: new Set([9]),
        }),
        null,
    );

    assert.equal(
        chooseNextPrefetchChunk({
            currentChunkIndex: 4,
            chunkCount: 10,
            direction: -1,
            isPlaying: true,
            decodedBlocksCacheSize: 6,
            cachedChunks: new Set([4]),
        }),
        5,
    );

    assert.equal(
        chooseNextPrefetchChunk({
            currentChunkIndex: 2,
            chunkCount: 10,
            direction: 1,
            decodedBlocksCacheSize: 1,
            cachedChunks: new Set([2]),
        }),
        null,
    );
});

test('chooseNextPrefetchChunk handles forwardStep larger than chunkSize', () => {
    assert.equal(
        chooseNextPrefetchChunk({
            currentChunkIndex: 0,
            chunkCount: 10,
            direction: 1,
            decodedBlocksCacheSize: 6,
            cachedChunks: new Set([0]),
            forwardStep: 100,
            chunkSize: 36,
            currentFrameIndex: 0,
        }),
        2,
    );

    assert.equal(
        chooseNextPrefetchChunk({
            currentChunkIndex: 5,
            chunkCount: 10,
            direction: -1,
            decodedBlocksCacheSize: 6,
            cachedChunks: new Set([5]),
            forwardStep: 80,
            chunkSize: 36,
            currentFrameIndex: 185,
        }),
        2,
    );
});

test('shouldAbortPrefetch aborts on far jump or direction change, preserves matching in-flight prefetch', () => {
    assert.equal(shouldAbortPrefetch(null, 3, false), false);
    assert.equal(shouldAbortPrefetch(1, 5, false), true);
    assert.equal(shouldAbortPrefetch(1, 1, false), false);

    assert.equal(shouldAbortPrefetch(3, 2, true, 3), false);
    assert.equal(shouldAbortPrefetch(1, 2, true, 3), true);
    assert.equal(shouldAbortPrefetch(1, 0, true, null), false);
});
