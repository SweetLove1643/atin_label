// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useState } from 'react';
import Button from 'antd/lib/button';

import { formatCount, formatPercent } from './format';

export interface ChartItem {
    key: string;
    name: string;
    value: number;
    color?: string;
}

interface HorizontalBarsProps {
    ariaLabel: string;
    items: (ChartItem & { completed?: number })[];
    itemTooltip?: string;
    onItemClick?: (item: ChartItem) => void;
}

const VISIBLE_BARS = 15;

export function HorizontalBars(props: Readonly<HorizontalBarsProps>): JSX.Element {
    const {
        ariaLabel, items, itemTooltip, onItemClick,
    } = props;
    const [expanded, setExpanded] = useState(false);
    const max = Math.max(1, ...items.map((item) => item.value));
    const visibleItems = expanded ? items : items.slice(0, VISIBLE_BARS);

    return (
        <div className='cvat-statistics-bars'>
            <ul aria-label={ariaLabel}>
                {visibleItems.map((item) => {
                    const { completed } = item;
                    const text = completed === undefined ?
                        formatCount(item.value) : `${formatCount(completed)} / ${formatCount(item.value)}`;
                    const content = (
                        <>
                            <span className='cvat-statistics-bar-name' title={item.name}>{item.name}</span>
                            <span className='cvat-statistics-bar-track' aria-hidden>
                                <span
                                    className={`cvat-statistics-bar-fill${
                                        completed === undefined ? '' : ' cvat-statistics-bar-fill-partial'}`}
                                    style={{
                                        width: `${(item.value * 100) / max}%`,
                                        ...(item.color ? { background: item.color } : {}),
                                    }}
                                >
                                    {completed !== undefined && (
                                        <span style={{ width: `${(completed * 100) / (item.value || 1)}%` }} />
                                    )}
                                </span>
                            </span>
                            <span className='cvat-statistics-bar-value'>{text}</span>
                        </>
                    );

                    return (
                        <li key={item.key}>
                            {onItemClick ? (
                                <button
                                    type='button'
                                    className='cvat-statistics-bar'
                                    title={itemTooltip}
                                    disabled={!item.value}
                                    onClick={() => onItemClick(item)}
                                >
                                    {content}
                                </button>
                            ) : <div className='cvat-statistics-bar'>{content}</div>}
                        </li>
                    );
                })}
            </ul>
            {items.length > VISIBLE_BARS && (
                <Button type='link' size='small' onClick={() => setExpanded(!expanded)}>
                    {expanded ? 'Show fewer' : `Show all ${items.length}`}
                </Button>
            )}
        </div>
    );
}

export function StackedBar({ ariaLabel, items }: Readonly<{ ariaLabel: string; items: ChartItem[] }>): JSX.Element {
    const total = items.reduce((acc, item) => acc + item.value, 0);

    return (
        <div className='cvat-statistics-stacked'>
            <div className='cvat-statistics-stacked-bar' aria-hidden>
                {items.filter((item) => item.value > 0).map((item) => (
                    <span
                        key={item.key}
                        title={`${item.name}: ${formatCount(item.value)}`}
                        style={{ flexGrow: item.value, background: item.color }}
                    />
                ))}
            </div>
            <ul aria-label={ariaLabel}>
                {items.map((item) => (
                    <li key={item.key}>
                        <span className='cvat-statistics-swatch' style={{ background: item.color }} aria-hidden />
                        <span>{item.name}</span>
                        <strong>{formatCount(item.value)}</strong>
                        <span className='cvat-statistics-secondary'>{formatPercent(item.value, total)}</span>
                    </li>
                ))}
            </ul>
        </div>
    );
}

export function Histogram({ ariaLabel, items }: Readonly<{ ariaLabel: string; items: ChartItem[] }>): JSX.Element {
    const max = Math.max(1, ...items.map((item) => item.value));

    return (
        <ul className='cvat-statistics-histogram' aria-label={ariaLabel}>
            {items.map((item) => (
                <li key={item.key} title={`${item.name}: ${formatCount(item.value)}`}>
                    <span className='cvat-statistics-histogram-value'>{formatCount(item.value)}</span>
                    <span className='cvat-statistics-histogram-column' aria-hidden>
                        <span style={{ height: `${(item.value * 100) / max}%` }} />
                    </span>
                    <span className='cvat-statistics-histogram-name'>{item.name}</span>
                </li>
            ))}
        </ul>
    );
}
