// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import {
    getCore, Label, ObjectState, ObjectType,
} from 'cvat-core-wrapper';

const core = getCore();

export type DetectorResults = Extract<
    Awaited<ReturnType<typeof core.lambda.call>>,
    { tags: unknown[]; shapes: unknown[]; tracks: unknown[] }
>;

// Turns the answer of a detector on one frame into objects that can be added to the job
export default function createStatesFromDetections(
    result: DetectorResults, frame: number, labels: Label[], zOrder: number,
): ObjectState[] {
    function loadAttributes(attributes: { spec_id: number; value: string }[]): Record<number, string> {
        return Object.fromEntries(attributes.map((a) => [a.spec_id, a.value]));
    }

    const tagStates = result.tags.map((tag) => {
        const jobLabel = labels
            .find((jLabel) => jLabel.id === tag.label_id)!;

        return new core.classes.ObjectState({
            attributes: loadAttributes(tag.attributes),
            frame,
            label: jobLabel,
            objectType: ObjectType.TAG,
            score: tag.score,
            source: core.enums.Source.AUTO,
        });
    });

    const shapeStates = result.shapes.map((shape) => {
        const jobLabel = labels
            .find((jLabel) => jLabel.id === shape.label_id)!;

        return new core.classes.ObjectState({
            attributes: loadAttributes(shape.attributes),
            elements: shape.elements?.map((element) => {
                const jobSublabel = jobLabel.structure!.sublabels
                    .find((sublabel) => sublabel.id === element.label_id)!;

                return {
                    attributes: loadAttributes(element.attributes),
                    frame,
                    label: jobSublabel,
                    objectType: ObjectType.SHAPE,
                    occluded: element.occluded,
                    outside: element.outside,
                    points: element.points,
                    score: element.score,
                    shapeType: element.type,
                    source: core.enums.Source.AUTO,
                };
            }),
            frame,
            label: jobLabel,
            objectType: ObjectType.SHAPE,
            occluded: shape.occluded,
            points: shape.points,
            rotation: shape.rotation,
            score: shape.score,
            shapeType: shape.type,
            source: core.enums.Source.AUTO,
            zOrder,
        });
    });

    return [...tagStates, ...shapeStates];
}
