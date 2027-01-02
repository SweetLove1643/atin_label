// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    buildAutoMapping, chooseSettings, getSuggestionStatus, pickSuggestion, SuggestionStore,
} from '../src/model-suggestions.ts';

const modelLabels = [
    { name: 'car', type: 'rectangle', attributes: [{ name: 'color' }, { name: 'size' }] },
    { name: 'road', type: 'mask' },
    { name: 'cat', type: 'rectangle' },
];
const taskLabels = [
    { name: 'car', type: 'any', attributes: [{ name: 'color' }] },
    { name: 'road', type: 'polygon' },
    { name: 'cat', type: 'skeleton' },
];
const model = { id: 'm1', labels: modelLabels };
const preset = (extra) => ({
    function_id: 'm1',
    is_default: true,
    threshold: 0.3,
    conv_mask_to_poly: false,
    mapping: { car: { name: 'car' }, road: { name: 'gone' } },
    ...extra,
});

test('labels are matched by name and compatible type', () => {
    assert.deepEqual(buildAutoMapping(modelLabels, taskLabels), {
        car: { name: 'car', attributes: { color: 'color' } },
        road: { name: 'road', attributes: {} },
    });
});

test('the default preset is used only for the same model', () => {
    const used = chooseSettings(model, taskLabels, [preset()]);
    assert.deepEqual(Object.keys(used.mapping), ['car']);
    assert.equal(used.threshold, 0.3);

    for (const other of [preset({ function_id: 'm2' }), preset({ is_default: false })]) {
        const auto = chooseSettings(model, taskLabels, [other]);
        assert.deepEqual(Object.keys(auto.mapping), ['car', 'road']);
        assert.equal(auto.threshold, null);
        assert.equal(auto.convMaskToPoly, true);
        assert.notEqual(auto.signature, used.signature);
    }
});

test('status of an image', () => {
    const base = {
        modelsReady: true, hasModel: true, mapping: { a: { name: 'a' } }, resultsCount: null, failed: false,
    };
    assert.equal(getSuggestionStatus(base), 'running');
    assert.equal(getSuggestionStatus({ ...base, modelsReady: false }), 'running');
    assert.equal(getSuggestionStatus({ ...base, hasModel: false }), 'unavailable');
    assert.equal(getSuggestionStatus({ ...base, mapping: {} }), 'unmatched');
    assert.equal(getSuggestionStatus({ ...base, failed: true }), 'unavailable');
    assert.equal(getSuggestionStatus({ ...base, resultsCount: 0 }), 'empty');
    assert.equal(getSuggestionStatus({ ...base, resultsCount: 2 }), 'ready');
});

test('one request at a time, the last answers are kept, old answers are dropped', async () => {
    const store = new SuggestionStore(2);
    store.setSignature('a');
    let finish;
    const first = store.request('1', () => new Promise((resolve) => { finish = resolve; }));
    assert.equal(await store.request('2', async () => 'two'), false);
    finish('one');
    await first;
    assert.equal(store.get('1'), 'one');

    await store.request('2', async () => 'two');
    await store.request('3', async () => 'three');
    assert.equal(store.get('1'), null);

    const late = store.request('4', () => new Promise((resolve) => { finish = resolve; }));
    store.setSignature('b');
    finish('four');
    await late;
    assert.equal(store.get('4'), null);
    assert.equal(store.get('3'), null);

    await store.request('5', async () => { throw new Error('off'); });
    assert.equal(store.isFailed('5'), true);
    store.retry();
    assert.equal(store.isFailed('5'), false);

    const object = {};
    store.addHandled('1', [object]);
    store.setSignature('c');
    assert.deepEqual(store.getHandled('1'), [object]);
    store.removeHandled('1', [object]);
    assert.deepEqual(store.getHandled('1'), []);
});

test('picking a suggestion under the pointer', () => {
    const rect = (points) => ({ shapeType: 'rectangle', points, box: points });
    const shapes = [rect([0, 0, 100, 100]), rect([10, 10, 30, 30])];
    assert.equal(pickSuggestion(shapes, 20, 20, 2, false), 1);
    assert.equal(pickSuggestion(shapes, 60, 60, 2, false), 0);
    assert.equal(pickSuggestion(shapes, 200, 200, 2, false), null);
    assert.equal(pickSuggestion(shapes, 20, 20, 2, true), null);
    assert.equal(pickSuggestion(shapes, 101, 50, 2, true), 0);
    const triangle = { shapeType: 'polygon', points: [0, 0, 10, 0, 0, 10], box: [0, 0, 10, 10] };
    assert.equal(pickSuggestion([triangle], 2, 2, 0.5, false), 0);
    assert.equal(pickSuggestion([triangle], 9, 9, 0.5, false), null);
});

test('a mask is picked by its pixels or its border, not by its empty corners', () => {
    // 20x20, the left half belongs to the mask
    const runs = Array.from({ length: 20 }, () => [10, 10]).flat();
    const mask = { shapeType: 'mask', points: [0, ...runs, 100, 100, 119, 119], box: [100, 100, 120, 120] };
    assert.equal(pickSuggestion([mask], 105, 110, 1, false), 0);
    assert.equal(pickSuggestion([mask], 115, 110, 1, false), null);
    assert.equal(pickSuggestion([mask], 119.5, 110, 1, false), 0);
    assert.equal(pickSuggestion([mask], 105, 110, 1, true), null);
});

test('of two skeletons the one with a point under the pointer is picked', () => {
    const skeleton = (box, ...elements) => ({
        shapeType: 'skeleton', points: [], box, elements: elements.map((points) => ({ points })),
    });
    const small = skeleton([0, 0, 50, 50], [0, 0], [50, 50]);
    const large = skeleton([0, 0, 90, 90], [0, 0], [25, 25], [90, 90]);
    assert.equal(pickSuggestion([small, large], 26, 25, 3, false), 1);
    assert.equal(pickSuggestion([small, large], 35, 25, 3, false), 0);
});
