// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

export function formatCount(value: number): string {
    return value.toLocaleString('en-US');
}

export function formatPercent(part: number, total: number): string {
    if (!total) return '0%';
    const percent = (part * 100) / total;
    if (percent > 0 && percent < 1) return '<1%';
    if (percent > 99 && percent < 100) return '>99%';
    return `${Math.round(percent)}%`;
}

export function capitalize(value: string): string {
    return value.charAt(0).toUpperCase() + value.slice(1);
}
