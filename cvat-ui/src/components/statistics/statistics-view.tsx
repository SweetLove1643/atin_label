// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React from 'react';

import { Job } from 'cvat-core-wrapper';
import {
    ChartItem, Histogram, HorizontalBars, StackedBar,
} from './charts';
import { capitalize, formatCount, formatPercent } from './format';
import { StatisticsSection, TitleWithDefinition } from './section';

export type ServerStatistics = Awaited<ReturnType<Job['statistics']>>;

interface Props {
    statistics: ServerStatistics;
    onLabelClick?: (labelName: string) => void;
}

const SOURCE_NAMES: Record<string, string> = {
    manual: 'Manual',
    auto: 'Auto',
    'semi-auto': 'Semi-auto',
    file: 'File',
    consensus: 'Consensus',
};

const SOURCE_COLORS: Record<string, string> = {
    manual: 'var(--cvat-color-primary)',
    auto: 'var(--cvat-color-warning)',
    'semi-auto': 'var(--cvat-color-success)',
    file: 'var(--cvat-color-text-tertiary)',
    consensus: 'var(--cvat-color-error)',
};

const STATE_COLORS: Record<string, string> = {
    new: 'var(--cvat-color-text-quaternary)',
    'in progress': 'var(--cvat-color-primary)',
    completed: 'var(--cvat-color-success)',
    rejected: 'var(--cvat-color-error)',
};

const TRACK_NOTE = 'A track counts as one object, whatever its number of keyframes.';

export default function StatisticsView({ statistics, onLabelClick }: Readonly<Props>): JSX.Element {
    const {
        scope, data, objects, sources, ai_quality: ai, progress, sizes,
    } = statistics;
    const fileName = `${scope}-${statistics.object_id}`;
    const isJob = scope === 'job';

    const cards = [{
        title: 'Frames',
        value: formatCount(data.total_frames),
        details: data.deleted_frames ? `including ${formatCount(data.deleted_frames)} deleted` : null,
        definition: 'All images or video frames, including deleted ones.',
    }, {
        title: 'Annotated',
        value: formatCount(data.annotated_frames),
        details: `${formatPercent(data.annotated_frames, data.annotated_frames + data.empty_frames)}, ${
            formatCount(data.empty_frames)} empty`,
        definition: 'Frames with at least one tag, shape or visible track. ' +
            'The percentage and the empty frames leave out deleted frames.',
    }, {
        title: 'Objects',
        value: formatCount(objects.total),
        details: `${formatCount(objects.shapes)} shapes, ${formatCount(objects.tracks)} tracks, ${
            formatCount(objects.tags)} tags`,
        definition: `Shapes, tracks and tags. ${TRACK_NOTE} ` +
            `The ${formatCount(objects.keyframes)} keyframes of tracks are not added.`,
    }, {
        title: 'Objects per frame',
        value: objects.average_per_frame.toLocaleString('en-US', { maximumFractionDigits: 2 }),
        details: `${objects.average_per_annotated_frame.toLocaleString('en-US', {
            maximumFractionDigits: 2,
        })} per annotated frame`,
        definition: `Objects divided by all frames that are not deleted. ${TRACK_NOTE}`,
    }, {
        title: 'Edited AI labels',
        value: ai.edited_rate === null ? '\u2013' : formatPercent(ai.edited_rate, 1),
        details: ai.edited_rate === null ? 'No AI labels' :
            `${formatCount(ai.semi_auto_count)} of ${formatCount(ai.auto_count + ai.semi_auto_count)}`,
        definition: 'Semi-auto labels as a share of auto and semi-auto labels. ' +
            'AI labels that were deleted are not included, because they are no longer stored.',
    }, ...(isJob ? [] : [{
        title: 'Jobs completed',
        value: `${formatCount(progress.jobs_completed)} / ${formatCount(progress.jobs_total)}`,
        details: formatPercent(progress.jobs_completed, progress.jobs_total),
        definition: 'Jobs in the acceptance stage with the completed state.',
    }]), {
        title: 'Open issues',
        value: formatCount(progress.open_issues),
        details: `${formatCount(progress.resolved_issues)} resolved`,
        definition: 'Review issues that are not resolved yet.',
    }];

    const sourceItems: ChartItem[] = Object.entries(sources)
        .filter(([key, value]) => value > 0 || key !== 'consensus')
        .map(([key, value]) => ({
            key,
            name: SOURCE_NAMES[key] ?? capitalize(key),
            value,
            color: SOURCE_COLORS[key] ?? 'var(--cvat-color-text-secondary)',
        }));
    const typeItems: ChartItem[] = Object.entries(objects.by_type)
        .filter(([, value]) => value > 0)
        .sort(([, a], [, b]) => b - a)
        .map(([key, value]) => ({ key, name: capitalize(key), value }));
    const scoreItems: ChartItem[] = ai.score_distribution.map((bucket) => ({
        key: String(bucket.range_start),
        name: `${bucket.range_start.toFixed(1)}\u2013${bucket.range_end.toFixed(1)}`,
        value: bucket.count,
    }));
    const { small_max: smallMax, medium_max: mediumMax } = sizes.thresholds;
    const sizeItems: ChartItem[] = [
        { key: 'small', name: `Small (< ${formatCount(smallMax)} px\u00B2)`, value: sizes.small },
        { key: 'medium', name: `Medium (< ${formatCount(mediumMax)} px\u00B2)`, value: sizes.medium },
        { key: 'large', name: `Large (\u2265 ${formatCount(mediumMax)} px\u00B2)`, value: sizes.large },
    ];
    const resolutionItems: ChartItem[] = data.resolutions.map(({ width, height, count }) => ({
        key: `${width}x${height}`, name: `${width} \u00D7 ${height}`, value: count,
    }));
    const states = Object.keys(progress.by_state);
    const isEmpty = (items: ChartItem[]): boolean => items.every((item) => !item.value);

    return (
        <div className='cvat-statistics-view'>
            <dl className='cvat-statistics-cards'>
                {cards.map((card) => (
                    <div key={card.title} className='cvat-statistics-card'>
                        <dt><TitleWithDefinition title={card.title} definition={card.definition} /></dt>
                        <dd className='cvat-statistics-card-value'>{card.value}</dd>
                        {card.details && <dd className='cvat-statistics-secondary'>{card.details}</dd>}
                    </div>
                ))}
            </dl>
            <div className='cvat-statistics-sections'>
                <StatisticsSection
                    wide
                    name='labels'
                    title='Objects per label'
                    definition={`Shapes, tracks and tags of each label. ${TRACK_NOTE} ` +
                        'Points of a skeleton are not counted separately.'}
                    fileName={fileName}
                    header={['Label', 'Objects', 'Shapes', 'Tracks', 'Tags', 'Keyframes']}
                    rows={objects.by_label.map((label) => [
                        label.label_name, label.total, label.shapes, label.tracks, label.tags, label.keyframes,
                    ])}
                    isEmpty={!objects.by_label.length}
                    emptyText='No labels'
                >
                    <HorizontalBars
                        ariaLabel='Objects per label'
                        items={objects.by_label.map((label) => ({
                            key: String(label.label_id),
                            name: label.label_name,
                            value: label.total,
                            color: label.color || undefined,
                        }))}
                        itemTooltip='Show only this label and go to the first frame with it'
                        onItemClick={onLabelClick ? (item) => onLabelClick(item.name) : undefined}
                    />
                </StatisticsSection>
                <StatisticsSection
                    name='sources'
                    title='Label sources'
                    definition={'Manual: drawn by a person. Auto: created by a model and not changed since. ' +
                        'Semi-auto: created with an AI tool, or by a model and then edited. ' +
                        `File: imported. ${TRACK_NOTE}`}
                    fileName={fileName}
                    header={['Source', 'Objects']}
                    rows={sourceItems.map((item) => [item.name, item.value])}
                    isEmpty={isEmpty(sourceItems)}
                    emptyText='No objects yet'
                >
                    <StackedBar ariaLabel='Label sources' items={sourceItems} />
                </StatisticsSection>
                <StatisticsSection
                    name='types'
                    title='Objects per type'
                    definition={`Shapes and tracks by geometry, plus tags. ${TRACK_NOTE}`}
                    fileName={fileName}
                    header={['Type', 'Objects']}
                    rows={typeItems.map((item) => [item.name, item.value])}
                    isEmpty={!typeItems.length}
                    emptyText='No objects yet'
                >
                    <HorizontalBars ariaLabel='Objects per type' items={typeItems} />
                </StatisticsSection>
                <StatisticsSection
                    name='scores'
                    title={ai.average_score === null ?
                        'Score distribution' : `Score distribution (average ${ai.average_score.toFixed(2)})`}
                    definition={'Confidence given by the model, for auto shapes only. ' +
                        'Tracks, tags and shapes edited by a person are not included. ' +
                        'Shapes stored without a score have the default score 1.0.'}
                    fileName={fileName}
                    header={['From', 'To', 'Shapes']}
                    rows={ai.score_distribution.map((bucket) => [
                        bucket.range_start, bucket.range_end, bucket.count,
                    ])}
                    isEmpty={isEmpty(scoreItems)}
                    emptyText='No auto shapes with a score'
                >
                    <Histogram ariaLabel='Score distribution' items={scoreItems} />
                </StatisticsSection>
                <StatisticsSection
                    name='sizes'
                    title='Box sizes'
                    definition='Rectangle shapes by area in pixels. Tracks and other geometry are not included.'
                    fileName={fileName}
                    header={['Size', 'Boxes']}
                    rows={sizeItems.map((item) => [item.name, item.value])}
                    isEmpty={isEmpty(sizeItems)}
                    emptyText='No rectangle shapes'
                >
                    <Histogram ariaLabel='Box sizes' items={sizeItems} />
                </StatisticsSection>
                {!isJob && (
                    <>
                        <StatisticsSection
                            name='assignees'
                            title='Progress per assignee'
                            definition={'Completed jobs out of all jobs assigned to each person. ' +
                                'Completed means the acceptance stage with the completed state.'}
                            fileName={fileName}
                            header={['Assignee', 'Jobs', 'Completed', ...states.map((state) => (
                                `State: ${state}`
                            ))]}
                            rows={progress.by_assignee.map((row) => [
                                row.username ?? 'Unassigned', row.jobs_total, row.jobs_completed,
                                ...states.map((state) => row.by_state[state] ?? 0),
                            ])}
                            isEmpty={!progress.by_assignee.length}
                            emptyText='No jobs'
                        >
                            <HorizontalBars
                                ariaLabel='Completed jobs per assignee'
                                items={progress.by_assignee.map((row) => ({
                                    key: String(row.user_id),
                                    name: row.username ?? 'Unassigned',
                                    value: row.jobs_total,
                                    completed: row.jobs_completed,
                                }))}
                            />
                        </StatisticsSection>
                        <StatisticsSection
                            name='states'
                            title='Jobs per state'
                            definition='Jobs by their current state, in any stage.'
                            fileName={fileName}
                            header={['State', 'Jobs']}
                            rows={states.map((state) => [capitalize(state), progress.by_state[state]])}
                            isEmpty={!progress.jobs_total}
                            emptyText='No jobs'
                        >
                            <StackedBar
                                ariaLabel='Jobs per state'
                                items={states.map((state) => ({
                                    key: state,
                                    name: capitalize(state),
                                    value: progress.by_state[state],
                                    color: STATE_COLORS[state] ?? 'var(--cvat-color-text-secondary)',
                                }))}
                            />
                        </StatisticsSection>
                    </>
                )}
                <StatisticsSection
                    name='resolutions'
                    title='Resolutions'
                    definition='Frames by width and height in pixels.'
                    fileName={fileName}
                    header={['Resolution', 'Frames']}
                    rows={resolutionItems.map((item) => [item.name, item.value])}
                    isEmpty={!resolutionItems.length}
                    emptyText='Resolution is not known'
                >
                    <HorizontalBars ariaLabel='Resolutions' items={resolutionItems} />
                </StatisticsSection>
            </div>
        </div>
    );
}
