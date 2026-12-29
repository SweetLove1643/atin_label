// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useMemo } from 'react';
import Button from 'antd/lib/button';
import Card from 'antd/lib/card';
import Dropdown from 'antd/lib/dropdown';
import type { MenuProps } from 'antd/lib/menu';
import Tag from 'antd/lib/tag';
import Typography from 'antd/lib/typography';
import {
    DeleteOutlined,
    EditOutlined,
    ExperimentOutlined,
    HistoryOutlined,
    LoadingOutlined,
    MoreOutlined,
    PauseCircleOutlined,
    PlayCircleOutlined,
    PoweroffOutlined,
    SwapOutlined,
} from '@ant-design/icons';

import CopyableModelCode from 'components/common/copyable-model-code';
import CVATTooltip from 'components/common/cvat-tooltip';
import { HubModelRecord } from 'cvat-core-wrapper';
import { HubModelActionState } from 'reducers';
import {
    formatImgsz,
    getHubModelDisplayName,
    getHubModelStatus,
} from './hub-utils';

const { Text } = Typography;

interface HubModelCardProps {
    model: HubModelRecord;
    actionState?: HubModelActionState;
    isAdmin: boolean;
    canTest: boolean;
    onOpenDetails: (model: HubModelRecord) => void;
    onTest: (model: HubModelRecord) => void;
    onEdit: (model: HubModelRecord) => void;
    onToggleLoad: (model: HubModelRecord) => void;
    onToggleEnabled: (model: HubModelRecord) => void;
    onReplaceWeights: (model: HubModelRecord) => void;
    onOpenVersions: (model: HubModelRecord) => void;
    onDelete: (model: HubModelRecord) => void;
}

function HubModelCard(props: Readonly<HubModelCardProps>): JSX.Element {
    const {
        model,
        actionState,
        isAdmin,
        canTest,
        onOpenDetails,
        onTest,
        onEdit,
        onToggleLoad,
        onToggleEnabled,
        onReplaceWeights,
        onOpenVersions,
        onDelete,
    } = props;

    const displayName = getHubModelDisplayName(model);
    const status = getHubModelStatus(model, actionState);
    const labelEntries = Object.entries(model.labels || {});
    const isBusy = Boolean(actionState?.loading);
    const conf = model.defaults?.conf ?? 0.25;
    const iou = model.defaults?.iou ?? 0.45;
    const imgsz = formatImgsz(model.defaults?.imgsz);

    const menuItems = useMemo((): NonNullable<MenuProps['items']> => {
        const items: NonNullable<MenuProps['items']> = [];

        if (canTest) {
            items.push({
                key: 'test',
                icon: <ExperimentOutlined />,
                label: 'Test',
                disabled: isBusy,
                onClick: ({ domEvent }) => {
                    domEvent.stopPropagation();
                    onTest(model);
                },
            });
        }

        if (isAdmin) {
            items.push(
                {
                    key: 'edit',
                    icon: <EditOutlined />,
                    label: 'Edit',
                    disabled: isBusy,
                    onClick: ({ domEvent }) => {
                        domEvent.stopPropagation();
                        onEdit(model);
                    },
                },
                {
                    key: 'load-toggle',
                    icon: model.loaded ? <PauseCircleOutlined /> : <PlayCircleOutlined />,
                    label: model.loaded ? 'Unload from VRAM' : 'Load into VRAM',
                    disabled: isBusy || (!model.enabled && !model.loaded),
                    onClick: ({ domEvent }) => {
                        domEvent.stopPropagation();
                        onToggleLoad(model);
                    },
                },
                {
                    key: 'enable-toggle',
                    icon: <PoweroffOutlined />,
                    label: model.enabled ? 'Disable' : 'Enable',
                    disabled: isBusy,
                    onClick: ({ domEvent }) => {
                        domEvent.stopPropagation();
                        onToggleEnabled(model);
                    },
                },
                {
                    key: 'replace-weights',
                    icon: <SwapOutlined />,
                    label: 'Replace weights',
                    disabled: isBusy,
                    onClick: ({ domEvent }) => {
                        domEvent.stopPropagation();
                        onReplaceWeights(model);
                    },
                },
                {
                    key: 'versions',
                    icon: <HistoryOutlined />,
                    label: 'Versions & rollback',
                    disabled: isBusy,
                    onClick: ({ domEvent }) => {
                        domEvent.stopPropagation();
                        onOpenVersions(model);
                    },
                },
                { type: 'divider' },
                {
                    key: 'delete',
                    icon: <DeleteOutlined />,
                    label: 'Delete',
                    danger: true,
                    disabled: isBusy,
                    onClick: ({ domEvent }) => {
                        domEvent.stopPropagation();
                        onDelete(model);
                    },
                },
            );
        }

        return items;
    }, [
        canTest,
        isAdmin,
        model,
        isBusy,
        onTest,
        onEdit,
        onToggleLoad,
        onToggleEnabled,
        onReplaceWeights,
        onOpenVersions,
        onDelete,
    ]);

    const statusTag = (
        <Tag
            color={status.color}
            icon={status.key === 'loading' ? <LoadingOutlined /> : undefined}
        >
            {status.label}
        </Tag>
    );

    const cardContent = (
        <Card
            hoverable
            size='small'
            className={`cvat-hub-model-card${!model.enabled ? ' cvat-hub-model-card-disabled' : ''}`}
            onClick={(event) => {
                const target = event.target as Element;
                if (target.closest('.cvat-hub-model-card-menu-trigger')) {
                    return;
                }
                const selection = window.getSelection();
                if (selection && !selection.isCollapsed) {
                    return;
                }
                onOpenDetails(model);
            }}
        >
            <div className='cvat-hub-model-card-header'>
                <div className='cvat-hub-model-card-titles'>
                    <Text strong ellipsis={{ tooltip: displayName }} className='cvat-hub-model-card-title'>
                        {displayName}
                    </Text>
                    <Text type='secondary' ellipsis={{ tooltip: model.name }} className='cvat-hub-model-card-name'>
                        {model.name}
                    </Text>
                </div>
                {menuItems.length > 0 && (
                    <Dropdown
                        trigger={['click']}
                        destroyPopupOnHide
                        menu={{ items: menuItems }}
                    >
                        <Button
                            type='text'
                            size='small'
                            icon={<MoreOutlined />}
                            className='cvat-hub-model-card-menu-trigger cvat-actions-menu-button'
                            aria-label={`Actions for ${model.name}`}
                            onClick={(event) => event.stopPropagation()}
                        />
                    </Dropdown>
                )}
            </div>

            <div className='cvat-hub-model-card-tags'>
                {status.key === 'error' && actionState?.error ? (
                    <CVATTooltip title={actionState.error}>
                        {statusTag}
                    </CVATTooltip>
                ) : statusTag}
                {model.code && <CopyableModelCode code={model.code} />}
                <Tag>{model.task}</Tag>
                <Tag>{model.framework}</Tag>
                <Tag>{`v${model.version}`}</Tag>
                {model.in_use > 0 && (
                    <Tag color='orange'>{`In use (${model.in_use})`}</Tag>
                )}
            </div>

            <div className='cvat-hub-model-card-metrics'>
                <div className='cvat-hub-model-card-metric'>
                    <Text type='secondary'>Labels</Text>
                    <Text strong>{labelEntries.length}</Text>
                </div>
                <div className='cvat-hub-model-card-metric'>
                    <Text type='secondary'>Conf</Text>
                    <Text strong>{conf}</Text>
                </div>
                <div className='cvat-hub-model-card-metric'>
                    <Text type='secondary'>IoU</Text>
                    <Text strong>{iou}</Text>
                </div>
                <div className='cvat-hub-model-card-metric'>
                    <Text type='secondary'>Img</Text>
                    <Text strong>{imgsz}</Text>
                </div>
            </div>

            <div className='cvat-hub-model-card-labels'>
                {labelEntries.length > 0 ? (
                    <>
                        {labelEntries.slice(0, 4).map(([classId, labelName]) => (
                            <Tag key={classId}>{labelName}</Tag>
                        ))}
                        {labelEntries.length > 4 && (
                            <Tag>{`+${labelEntries.length - 4} more`}</Tag>
                        )}
                    </>
                ) : (
                    <Text type='secondary'>No labels configured</Text>
                )}
            </div>
        </Card>
    );

    if (menuItems.length === 0) {
        return cardContent;
    }

    return (
        <Dropdown
            trigger={['contextMenu']}
            destroyPopupOnHide
            menu={{ items: menuItems }}
        >
            <div>{cardContent}</div>
        </Dropdown>
    );
}

export default React.memo(HubModelCard);
