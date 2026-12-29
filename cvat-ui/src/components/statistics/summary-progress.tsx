// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './summary-progress.scss';
import React from 'react';

import type { Project, Task } from 'cvat-core-wrapper';
import { formatCount, formatPercent } from './format';

interface Props {
    summary: (Project | Task)['summary'];
}

// Small progress bar for list cards. The figures come with the list itself.
export default function SummaryProgress({ summary }: Readonly<Props>): JSX.Element {
    const { totalFrames = 0, annotatedFrames = 0 } = summary ?? {};

    if (!totalFrames) {
        return <span className='cvat-summary-progress cvat-summary-progress-empty'>No frames</span>;
    }

    const percent = formatPercent(annotatedFrames, totalFrames);
    const text = `${formatCount(annotatedFrames)} of ${formatCount(totalFrames)} frames annotated (${percent})`;
    return (
        <span className='cvat-summary-progress' title={text}>
            <span
                className='cvat-summary-progress-bar'
                role='progressbar'
                aria-label={text}
                aria-valuemin={0}
                aria-valuemax={totalFrames}
                aria-valuenow={annotatedFrames}
            >
                <span style={{ width: `${Math.min(100, (annotatedFrames * 100) / totalFrames)}%` }} />
            </span>
            <span>{percent}</span>
        </span>
    );
}
