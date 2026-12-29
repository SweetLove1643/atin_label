// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useState } from 'react';
import Button from 'antd/lib/button';
import Empty from 'antd/lib/empty';
import Segmented from 'antd/lib/segmented';
import Table from 'antd/lib/table';
import { DownloadOutlined, QuestionCircleOutlined } from '@ant-design/icons';

import CVATTooltip from 'components/common/cvat-tooltip';
import { CellValue, saveTableAsCSV } from './csv';
import { formatCount } from './format';

interface DefinitionProps {
    title: string;
    definition: string;
}

export function TitleWithDefinition({ title, definition }: Readonly<DefinitionProps>): JSX.Element {
    return (
        <CVATTooltip title={definition}>
            <span className='cvat-statistics-title'>
                {title}
                <QuestionCircleOutlined aria-label={definition} />
            </span>
        </CVATTooltip>
    );
}

interface Props extends DefinitionProps {
    name: string;
    fileName: string;
    header: string[];
    rows: CellValue[][];
    emptyText?: string;
    isEmpty?: boolean;
    wide?: boolean;
    children: React.ReactNode;
}

function compareCells(a: CellValue, b: CellValue): number {
    if (typeof a === 'number' && typeof b === 'number') return a - b;
    return String(a ?? '').localeCompare(String(b ?? ''));
}

export function StatisticsSection(props: Readonly<Props>): JSX.Element {
    const {
        title, definition, name, fileName, header, rows, emptyText, isEmpty, wide, children,
    } = props;
    const [view, setView] = useState<string>('Chart');

    let content = children;
    if (isEmpty) {
        content = <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={emptyText ?? 'No data yet'} />;
    } else if (view === 'Table') {
        content = (
            <Table
                size='small'
                pagination={rows.length > 20 ? { pageSize: 20, size: 'small', showSizeChanger: false } : false}
                scroll={{ x: 'max-content' }}
                columns={header.map((column, idx) => ({
                    title: column,
                    key: column,
                    align: idx ? 'right' as const : 'left' as const,
                    sorter: (a: { cells: CellValue[] }, b: { cells: CellValue[] }) => (
                        compareCells(a.cells[idx], b.cells[idx])
                    ),
                    render: (_: unknown, row: { cells: CellValue[] }) => {
                        const cell = row.cells[idx];
                        return typeof cell === 'number' ? formatCount(cell) : cell;
                    },
                }))}
                dataSource={rows.map((cells, idx) => ({ key: idx, cells }))}
            />
        );
    }

    return (
        <section
            className={`cvat-statistics-section cvat-statistics-section-${name}${
                wide ? ' cvat-statistics-section-wide' : ''}`}
            aria-label={title}
        >
            <header>
                <TitleWithDefinition title={title} definition={definition} />
                {!isEmpty && (
                    <div>
                        <Segmented
                            size='small'
                            aria-label={`${title}: view`}
                            options={['Chart', 'Table']}
                            value={view}
                            onChange={(value) => setView(String(value))}
                        />
                        <CVATTooltip title='Download as CSV'>
                            <Button
                                type='text'
                                size='small'
                                className='cvat-statistics-download-csv'
                                aria-label={`Download ${title} as CSV`}
                                icon={<DownloadOutlined />}
                                onClick={() => saveTableAsCSV(header, rows, `${fileName}-${name}`)}
                            />
                        </CVATTooltip>
                    </div>
                )}
            </header>
            {content}
        </section>
    );
}
