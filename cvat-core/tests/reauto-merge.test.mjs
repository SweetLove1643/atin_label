// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    computeIoU, getBoundingBox, mergeReautoResults, parseTextPrompts,
} from '../src/reauto-merge.ts';

const box = (source, points, extra = {}) => ({
    objectType: 'shape', shapeType: 'rectangle', labelID: 1, source, points, ...extra,
});

const existing = [
    box('manual', [0, 0, 10, 10]), // 0
    box('auto', [20, 0, 30, 10]), // 1
    box('semi-auto', [40, 0, 50, 10]), // 2
    box('file', [60, 0, 70, 10]), // 3
    box('auto', [80, 0, 90, 10], { objectType: 'track' }), // 4
    box('auto', [100, 0, 110, 10], { lock: true }), // 5
    box('auto', [120, 0, 130, 10], { hidden: true, labelID: 2 }), // 6
    { objectType: 'tag', labelID: 3, source: 'auto' }, // 7
    { objectType: 'tag', labelID: 4, source: 'manual' }, // 8
    box('Ground truth', [140, 0, 150, 10]), // 9
];

const results = [
    box('auto', [20, 0, 30, 10], { score: 0.9 }), // 0, same place as the auto box
    box('auto', [200, 0, 210, 10], { score: 0.3 }), // 1, new and weak
    box('auto', [0, 0, 10, 10], { score: 0.8 }), // 2, same place as the manual box
    box('auto', [0, 0, 10, 10], { score: 0.8, labelID: 2 }), // 3, same place, another label
    { objectType: 'tag', labelID: 4, source: 'auto' }, // 4, the image has this tag
];

test('replace_auto removes only untouched and unlocked auto objects', () => {
    const merged = mergeReautoResults(existing, results, { mode: 'replace_auto' });
    assert.deepEqual(merged, {
        add: [0, 1, 3], remove: [1, 6, 7], duplicates: 2, trackCount: 1, lockedCount: 1,
    });
});

test('add_missing removes nothing and skips objects already in the image', () => {
    const merged = mergeReautoResults(existing, results, { mode: 'add_missing' });
    assert.deepEqual(merged.remove, []);
    assert.deepEqual(merged.add, [1, 3]);
    assert.equal(merged.duplicates, 3);
});

test('replace_all keeps tracks, locked and ground truth objects', () => {
    const merged = mergeReautoResults(existing, results, { mode: 'replace_all' });
    assert.deepEqual(merged.remove, [0, 1, 2, 3, 6, 7, 8]);
    assert.deepEqual(merged.add, [0, 1, 2, 3, 4]);
    assert.equal(merged.trackCount, 1);
});

test('threshold filters results and keeps the equal score', () => {
    const add = (threshold) => mergeReautoResults([], results, { mode: 'add_missing', threshold }).add;
    assert.deepEqual(add(0.3), [0, 1, 2, 3, 4]);
    assert.deepEqual(add(0.31), [0, 2, 3, 4]);
    assert.deepEqual(add(0.9), [0, 4]);
});

test('chosen labels limit both sides', () => {
    const merged = mergeReautoResults(existing, results, { mode: 'replace_all', labelIDs: [2] });
    assert.deepEqual(merged.remove, [6]);
    assert.deepEqual(merged.add, [3]);
});

test('a region limits removal by the object center and leaves tags alone', () => {
    const merged = mergeReautoResults(existing, results, { mode: 'replace_all', region: [0, 0, 26, 20] });
    assert.deepEqual(merged.remove, [0, 1]);
    assert.ok(!merged.add.includes(4));
});

test('IoU on both sides of 0.7', () => {
    const add = (xbr) => mergeReautoResults(
        [box('manual', [0, 0, 100, 10])], [box('auto', [0, 0, xbr, 10], { score: 1 })], { mode: 'add_missing' },
    ).add;
    assert.deepEqual(add(70), []);
    assert.deepEqual(add(69), [0]);
    assert.equal(computeIoU([0, 0, 10, 10], [10, 0, 20, 10]), 0);
});

test('bounding boxes of masks, ellipses, skeletons and rotated boxes', () => {
    assert.deepEqual(getBoundingBox({ shapeType: 'mask', points: [0, 4, 2, 3, 3, 4] }), [2, 3, 4, 5]);
    assert.deepEqual(getBoundingBox({ shapeType: 'ellipse', points: [10, 10, 15, 7] }), [5, 7, 15, 13]);
    assert.deepEqual(getBoundingBox({
        shapeType: 'skeleton',
        points: null,
        elements: [{ points: [1, 2] }, { points: [5, 8] }, { points: [99, 99], outside: true }],
    }), [1, 2, 5, 8]);
    const rotated = getBoundingBox({ shapeType: 'rectangle', points: [0, 0, 20, 10], rotation: 90 });
    assert.deepEqual(rotated.map(Math.round), [5, -5, 15, 15]);
});

test('text prompts are trimmed, unique and limited', () => {
    assert.deepEqual(parseTextPrompts(' person  with helmet, car\ncar,, '), {
        prompts: ['person with helmet', 'car'], error: null,
    });
    assert.ok(parseTextPrompts('a,b,c,d,e,f,g,h,i,j,k').error);
    assert.ok(parseTextPrompts('x'.repeat(65)).error);
    assert.equal(parseTextPrompts('x'.repeat(64)).error, null);
});
