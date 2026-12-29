// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import dayjs from 'dayjs';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Descriptions from 'antd/lib/descriptions';
import Divider from 'antd/lib/divider';
import Modal from 'antd/lib/modal';
import Space from 'antd/lib/space';
import Tag from 'antd/lib/tag';
import Typography from 'antd/lib/typography';

import { HubModelRecord } from 'cvat-core-wrapper';
import { HubModelActionState } from 'reducers';
import CopyableModelCode from 'components/common/copyable-model-code';
import {
    formatImgsz,
    getHubModelDisplayName,
    getHubModelStatus,
} from './hub-utils';

const { Text } = Typography;

interface HubModelDetailsModalProps {
    model: HubModelRecord | null;
    actionState?: HubModelActionState;
    open: boolean;
    isAdmin: boolean;
    canTest: boolean;
    onClose: () => void;
    onTest: (model: HubModelRecord) => void;
    onEdit: (model: HubModelRecord) => void;
    onToggleLoad: (model: HubModelRecord) => void;
    onToggleEnabled: (model: HubModelRecord) => void;
    onReplaceWeights: (model: HubModelRecord) => void;
    onOpenVersions: (model: HubModelRecord) => void;
    onDelete: (model: HubModelRecord) => void;
}

export default function HubModelDetailsModal(
    props: Readonly<HubModelDetailsModalProps>,
): JSX.Element {
    const {
        model,
        actionState,
        open,
        isAdmin,
        canTest,
        onClose,
        onTest,
        onEdit,
        onToggleLoad,
        onToggleEnabled,
        onReplaceWeights,
        onOpenVersions,
        onDelete,
    } = props;

    if (!model) {
        return <Modal open={false} footer={null} />;
    }

    const displayName = getHubModelDisplayName(model);
    const status = getHubModelStatus(model, actionState);
    const labelEntries = Object.entries(model.labels || {});
    const isBusy = Boolean(actionState?.loading);

    const footerButtons: React.ReactNode[] = [];
    if (canTest) {
        footerButtons.push(
            <Button
                key='test'
                type='primary'
                disabled={isBusy}
                onClick={() => {
                    onClose();
                    onTest(model);
                }}
            >
                Test model
            </Button>,
        );
    }
    if (isAdmin) {
        footerButtons.push(
            <Button
                key='edit'
                disabled={isBusy}
                onClick={() => {
                    onClose();
                    onEdit(model);
                }}
            >
                Edit
            </Button>,
            <Button
                key='load'
                loading={isBusy && (actionState?.action === 'load' || actionState?.action === 'unload')}
                disabled={isBusy || (!model.enabled && !model.loaded)}
                onClick={() => onToggleLoad(model)}
            >
                {model.loaded ? 'Unload' : 'Load'}
            </Button>,
            <Button
                key='toggle'
                loading={isBusy && actionState?.action === 'toggle'}
                disabled={isBusy}
                onClick={() => onToggleEnabled(model)}
            >
                {model.enabled ? 'Disable' : 'Enable'}
            </Button>,
            <Button
                key='replace'
                disabled={isBusy}
                onClick={() => {
                    onClose();
                    onReplaceWeights(model);
                }}
            >
                Replace weights
            </Button>,
            <Button
                key='versions'
                disabled={isBusy}
                onClick={() => {
                    onClose();
                    onOpenVersions(model);
                }}
            >
                Versions
            </Button>,
            <Button
                key='delete'
                danger
                disabled={isBusy}
                onClick={() => {
                    onClose();
                    onDelete(model);
                }}
            >
                Delete
            </Button>,
        );
    }
    footerButtons.push(
        <Button key='close' onClick={onClose}>
            Close
        </Button>,
    );

    return (
        <Modal
            open={open}
            onCancel={onClose}
            width={720}
            title={(
                <Space size='small' wrap>
                    <span>{displayName}</span>
                    <Tag color={status.color}>{status.label}</Tag>
                    <Tag>{`v${model.version}`}</Tag>
                </Space>
            )}
            footer={footerButtons}
        >
            {actionState?.error && (
                <Alert
                    type='error'
                    showIcon
                    message='Last action failed'
                    description={actionState.error}
                    style={{ marginBottom: 16 }}
                />
            )}

            {model.description ? (
                <Text style={{ display: 'block', marginBottom: 16 }}>{model.description}</Text>
            ) : (
                <Text type='secondary' style={{ display: 'block', marginBottom: 16 }}>
                    No description is available for this model.
                </Text>
            )}

            <Descriptions bordered size='small' column={2}>
                <Descriptions.Item label='Model ID'>{model.name}</Descriptions.Item>
                <Descriptions.Item label='Model code'>
                    {model.code ? <CopyableModelCode code={model.code} /> : '—'}
                </Descriptions.Item>
                <Descriptions.Item label='Version'>{`v${model.version}`}</Descriptions.Item>
                <Descriptions.Item label='Framework'>{model.framework}</Descriptions.Item>
                <Descriptions.Item label='Task'>{model.task}</Descriptions.Item>
                <Descriptions.Item label='Confidence'>{model.defaults?.conf ?? 0.25}</Descriptions.Item>
                <Descriptions.Item label='IoU'>{model.defaults?.iou ?? 0.45}</Descriptions.Item>
                <Descriptions.Item label='Image size'>{formatImgsz(model.defaults?.imgsz)}</Descriptions.Item>
                <Descriptions.Item label='Device'>{model.defaults?.device || 'auto'}</Descriptions.Item>
                <Descriptions.Item label='Active requests'>{model.in_use}</Descriptions.Item>
                <Descriptions.Item label='Weights'>{model.weights}</Descriptions.Item>
                <Descriptions.Item label='Created'>
                    {model.created_at ? dayjs(model.created_at).format('YYYY-MM-DD HH:mm') : '—'}
                </Descriptions.Item>
                <Descriptions.Item label='Updated'>
                    {model.updated_at ? dayjs(model.updated_at).format('YYYY-MM-DD HH:mm') : '—'}
                </Descriptions.Item>
                {model.sha256 && (
                    <Descriptions.Item label='SHA-256' span={2}>
                        <Text code copyable>{model.sha256}</Text>
                    </Descriptions.Item>
                )}
            </Descriptions>

            <Divider />
            <div className='cvat-model-info-labels-heading'>
                <Text strong>Labels</Text>
                <Text type='secondary'>{labelEntries.length}</Text>
            </div>
            <div className='cvat-model-info-modal-labels-list'>
                {labelEntries.length > 0 ? labelEntries.map(([classId, labelName]) => (
                    <Tag key={classId}>{`${classId}: ${labelName}`}</Tag>
                )) : (
                    <Text type='secondary'>No labels configured</Text>
                )}
            </div>
        </Modal>
    );
}
