// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { downloadCSV } from 'utils/csv-writer';

export type CellValue = string | number | null;

function escapeCell(value: CellValue): string {
    if (value === null) return '';
    if (typeof value === 'number') return String(value);

    // A leading apostrophe stops spreadsheet programs from running the cell as a formula
    const safe = /^\s*[=+\-@]|^[\t\r\n]/.test(value) ? `'${value}` : value;
    return `"${safe.replace(/"/g, '""')}"`;
}

export function saveTableAsCSV(header: string[], rows: CellValue[][], name: string): void {
    const content = [header, ...rows].map((row) => row.map(escapeCell).join(',')).join('\r\n');
    const date = new Date().toISOString().split('T')[0];
    // The byte order mark makes Excel read the file as UTF-8
    downloadCSV(`\uFEFF${content}\r\n`, `${name}-${date}.csv`);
}
