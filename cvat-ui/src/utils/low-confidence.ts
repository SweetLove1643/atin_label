// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { ObjectState, ObjectType } from 'cvat-core-wrapper';

// only shapes have a score, objects without a score are never considered as low-confidence ones
export function isLowConfidence(state: ObjectState, threshold: number, keptStatesID: number[]): boolean {
    return state.objectType === ObjectType.SHAPE && !state.isGroundTruth &&
        typeof state.score === 'number' && state.score < threshold &&
        !keptStatesID.includes(state.clientID as number);
}

// the same condition for the frame search in cvat-core
export function getLowConfidenceFilter(threshold: number, keptStatesID: number[]): object {
    return {
        and: [
            { '!=': [{ var: 'score' }, null] },
            { '<': [{ var: 'score' }, threshold] },
            { '!': [{ in: [{ var: 'objectID' }, keptStatesID] }] },
        ],
    };
}
