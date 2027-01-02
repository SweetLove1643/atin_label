// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { ObjectState, ObjectType, Source } from 'cvat-core-wrapper';

// Only shapes that nobody has touched: editing or accepting an object changes its source to semi-auto
export function isLowConfidence(state: ObjectState, threshold: number): boolean {
    return state.objectType === ObjectType.SHAPE && state.source === Source.AUTO &&
        typeof state.score === 'number' && state.score < threshold;
}

// the same condition for the frame search in cvat-core
export function getLowConfidenceFilter(threshold: number): object {
    return {
        and: [
            { '!=': [{ var: 'score' }, null] },
            { '<': [{ var: 'score' }, threshold] },
            { '==': [{ var: 'source' }, Source.AUTO] },
        ],
    };
}
