// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { Row, Col } from 'antd/lib/grid';
import Button from 'antd/lib/button';
import Input from 'antd/lib/input';
import Select from 'antd/lib/select';
import Space from 'antd/lib/space';
import { PlusOutlined } from '@ant-design/icons';

import { HubSystemInfo } from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';
import { usePlugins } from 'utils/hooks';
import dimensions from 'utils/dimensions';
import HubStatusBar from './hub-status-bar';
import { HubModelSortField, HubModelStatusFilter } from './hub-utils';

interface VisibleTopBarProps {
    search: string;
    statusFilter: HubModelStatusFilter;
    taskFilter: string;
    availableTasks: string[];
    sort: HubModelSortField;
    isAdmin: boolean;
    systemInfo: HubSystemInfo | null;
    systemFetching: boolean;
    systemError: string | null;
    hubAvailable: boolean;
    hubFetching: boolean;
    onSearchChange: (search: string) => void;
    onStatusFilterChange: (status: HubModelStatusFilter) => void;
    onTaskFilterChange: (task: string) => void;
    onSortChange: (sort: HubModelSortField) => void;
    onRefresh: () => void;
    onAddModel: () => void;
}

export default function TopBarComponent(props: Readonly<VisibleTopBarProps>): JSX.Element {
    const {
        search,
        statusFilter,
        taskFilter,
        availableTasks,
        sort,
        isAdmin,
        systemInfo,
        systemFetching,
        systemError,
        hubAvailable,
        hubFetching,
        onSearchChange,
        onStatusFilterChange,
        onTaskFilterChange,
        onSortChange,
        onRefresh,
        onAddModel,
    } = props;

    const plugins = usePlugins(
        (state: CombinedState) => state.plugins.components.modelsPage.topBar.items,
        props,
    );

    return (
        <Row
            className='cvat-models-page-top-bar cvat-resource-top-bar-wrapper cvat-resource-card-top-bar'
            justify='center'
            align='middle'
        >
            <Col {...dimensions}>
                <div className='cvat-models-page-top-bar-stack'>
                    <HubStatusBar
                        systemInfo={systemInfo}
                        systemFetching={systemFetching}
                        systemError={systemError}
                        hubAvailable={hubAvailable}
                        hubFetching={hubFetching}
                        onRefresh={onRefresh}
                    />

                    <div className='cvat-models-page-filters-wrapper'>
                        <Space size='small' wrap>
                            <Input.Search
                                allowClear
                                enterButton
                                value={search}
                                onChange={(e) => onSearchChange(e.target.value)}
                                onSearch={(phrase) => onSearchChange(phrase)}
                                className='cvat-models-page-search-bar'
                                placeholder='Search models or labels...'
                            />
                            <Select<HubModelStatusFilter>
                                value={statusFilter}
                                onChange={onStatusFilterChange}
                                className='cvat-models-page-filter-select'
                                options={[
                                    { value: 'all', label: 'All statuses' },
                                    { value: 'loaded', label: 'Loaded' },
                                    { value: 'ready', label: 'Ready' },
                                    { value: 'disabled', label: 'Disabled' },
                                ]}
                            />
                            <Select<string>
                                value={taskFilter}
                                onChange={onTaskFilterChange}
                                className='cvat-models-page-filter-select'
                                options={[
                                    { value: 'all', label: 'All tasks' },
                                    ...availableTasks.map((task) => ({ value: task, label: task })),
                                ]}
                            />
                            <Select<HubModelSortField>
                                value={sort}
                                onChange={onSortChange}
                                className='cvat-models-page-filter-select'
                                options={[
                                    { value: 'name', label: 'Sort: Name (A-Z)' },
                                    { value: '-name', label: 'Sort: Name (Z-A)' },
                                    { value: 'status', label: 'Sort: Status' },
                                    { value: 'task', label: 'Sort: Task' },
                                    { value: '-created_at', label: 'Sort: Newest' },
                                    { value: 'created_at', label: 'Sort: Oldest' },
                                ]}
                            />
                        </Space>

                        <Space size='small'>
                            {plugins.map(({ component: Component }, index) => (
                                <Component key={index} targetProps={props} />
                            ))}
                            {isAdmin && (
                                <Button
                                    type='primary'
                                    icon={<PlusOutlined />}
                                    disabled={!hubAvailable}
                                    onClick={onAddModel}
                                >
                                    Add model
                                </Button>
                            )}
                        </Space>
                    </div>
                </div>
            </Col>
        </Row>
    );
}
