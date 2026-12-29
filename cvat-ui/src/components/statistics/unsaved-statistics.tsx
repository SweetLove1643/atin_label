// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React from 'react';

import { Job } from 'cvat-core-wrapper';
import { HorizontalBars } from './charts';
import { capitalize } from './format';
import { StatisticsSection } from './section';

type ClientStatistics = Awaited<ReturnType<Job['annotations']['statistics']>>;

interface Props {
    job: Job;
    data: ClientStatistics;
    onLabelClick: (labelName: string) => void;
}

const SHAPE_TYPES = [
    'rectangle', 'polygon', 'polyline', 'points', 'ellipse', 'cuboid', 'skeleton',
] as const;

// Only what the browser can count exactly, see cvat-core/src/statistics.ts
export default function UnsavedStatistics({ job, data, onLabelClick }: Readonly<Props>): JSX.Element {
    const counts = data.label;
    const rows = job.labels.filter((label) => label.name in counts).map((label) => {
        const stats = counts[label.name];
        const types = [
            ...SHAPE_TYPES.map((type) => stats[type].shape + stats[type].track),
            stats.mask.shape,
            stats.tag,
        ];
        return {
            key: String(label.id),
            name: label.name,
            color: label.color,
            types,
            value: types.reduce((acc, count) => acc + count, 0),
            interpolated: stats.interpolated,
            total: stats.total,
        };
    }).sort((a, b) => b.value - a.value);

    return (
        <div className='cvat-statistics'>
            <StatisticsSection
                name='labels-unsaved'
                title='Objects per label and type'
                definition={'Shapes, tracks and tags, with unsaved changes. A track counts as one object. ' +
                    'In the table, "Frame positions" also counts every frame where a track is visible, ' +
                    'including the "Interpolated" frames between keyframes.'}
                fileName={`job-${job.id}`}
                header={[
                    'Label', 'Objects', ...SHAPE_TYPES.map(capitalize), 'Mask', 'Tag',
                    'Interpolated', 'Frame positions',
                ]}
                rows={rows.map((row) => [row.name, row.value, ...row.types, row.interpolated, row.total])}
                isEmpty={!rows.length}
                emptyText='No labels'
            >
                <HorizontalBars
                    ariaLabel='Objects per label'
                    items={rows}
                    itemTooltip='Show only this label and go to the first frame with it'
                    onItemClick={(item) => onLabelClick(item.name)}
                />
            </StatisticsSection>
        </div>
    );
}
