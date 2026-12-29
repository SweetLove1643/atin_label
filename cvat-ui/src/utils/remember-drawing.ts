// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { Job, Label, ShapeType } from 'cvat-core-wrapper';

export interface RememberedDrawing {
    labelID: number;
    shapeType: ShapeType;
}

// labels belong to a project or to a task without a project, so the latest drawing is remembered for them
function getKey(job: Job): string {
    return job.projectId ? `latestDrawingProject${job.projectId}` : `latestDrawingTask${job.taskId}`;
}

export function writeLatestDrawing(job: Job, drawing: RememberedDrawing): void {
    try {
        localStorage.setItem(getKey(job), JSON.stringify(drawing));
    } catch {
        // the storage may be full or disabled, it is not a reason to interrupt drawing
    }
}

export function readLatestDrawing(job: Job): RememberedDrawing | null {
    try {
        const drawing = JSON.parse(localStorage.getItem(getKey(job)) ?? 'null');
        const label = job.labels.find((_label: Label) => _label.id === drawing?.labelID);
        const shapeIsApplicable = Object.values(ShapeType).includes(drawing?.shapeType) &&
            label && ['any', drawing.shapeType].includes(label.type) &&
            (drawing.shapeType !== ShapeType.SKELETON || label.type === ShapeType.SKELETON);
        return shapeIsApplicable ? { labelID: drawing.labelID, shapeType: drawing.shapeType } : null;
    } catch {
        return null;
    }
}
