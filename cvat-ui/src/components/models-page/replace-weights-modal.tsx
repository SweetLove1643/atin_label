// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, {
    useCallback, useEffect, useMemo, useRef, useState,
} from 'react';
import dayjs from 'dayjs';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Checkbox from 'antd/lib/checkbox';
import Col from 'antd/lib/grid/col';
import Empty from 'antd/lib/empty';
import Row from 'antd/lib/grid/row';
import Input from 'antd/lib/input';
import Modal from 'antd/lib/modal';
import Progress from 'antd/lib/progress';
import Select from 'antd/lib/select';
import Space from 'antd/lib/space';
import Spin from 'antd/lib/spin';
import Table from 'antd/lib/table';
import Tabs from 'antd/lib/tabs';
import Tag from 'antd/lib/tag';
import Typography from 'antd/lib/typography';
import Upload from 'antd/lib/upload';
import message from 'antd/lib/message';
import {
    InboxOutlined,
    ReloadOutlined,
    RollbackOutlined,
} from '@ant-design/icons';
import { useDispatch } from 'react-redux';

import { refreshHubStateAsync } from 'actions/models-actions';
import {
    getCore,
    HubInspectResponse,
    HubLabelDiff,
    HubModelRecord,
    HubModelVersion,
    HubSystemInfo,
    HubUploadResponse,
    ServerError,
} from 'cvat-core-wrapper';
import { ThunkDispatch } from 'utils/redux';
import {
    computeLocalLabelDiff,
    formatBytes,
    formatImgsz,
    KNOWN_WEIGHT_EXTENSIONS,
    labelsRecordToText,
    parseImgszInput,
    parseLabelsInput,
    validateUploadFilenameClient,
} from './hub-utils';

const core = getCore();
const { Text } = Typography;

interface ReplaceWeightsModalProps {
    model: HubModelRecord | null;
    open: boolean;
    initialTab?: 'weights' | 'versions';
    systemInfo: HubSystemInfo | null;
    onClose: () => void;
}

function renderLabelDiffSummary(diff: HubLabelDiff): JSX.Element {
    const addedEntries = Object.entries(diff.added);
    const removedEntries = Object.entries(diff.removed);
    const changedEntries = Object.entries(diff.changed);

    return (
        <div className='cvat-hub-label-diff-summary'>
            {addedEntries.length > 0 && (
                <div>
                    <Text strong>Added: </Text>
                    {addedEntries.map(([k, v]) => (
                        <Tag key={`add-${k}`} color='success'>{`${k}: ${v}`}</Tag>
                    ))}
                </div>
            )}
            {removedEntries.length > 0 && (
                <div>
                    <Text strong>Removed: </Text>
                    {removedEntries.map(([k, v]) => (
                        <Tag key={`rem-${k}`} color='error'>{`${k}: ${v}`}</Tag>
                    ))}
                </div>
            )}
            {changedEntries.length > 0 && (
                <div>
                    <Text strong>Changed: </Text>
                    {changedEntries.map(([k, pair]) => (
                        <Tag key={`chg-${k}`} color='warning'>{`${k}: ${pair.old} → ${pair.new}`}</Tag>
                    ))}
                </div>
            )}
        </div>
    );
}

export default function ReplaceWeightsModal(
    props: Readonly<ReplaceWeightsModalProps>,
): JSX.Element {
    const {
        model,
        open,
        initialTab = 'weights',
        systemInfo,
        onClose,
    } = props;
    const dispatch = useDispatch<ThunkDispatch>();

    const [activeTab, setActiveTab] = useState<'weights' | 'versions'>(initialTab);
    const [selectedFile, setSelectedFile] = useState<File | null>(null);
    const [uploading, setUploading] = useState(false);
    const [uploadPercent, setUploadPercent] = useState(0);
    const [uploadedBytes, setUploadedBytes] = useState(0);
    const [uploadError, setUploadError] = useState<string | null>(null);
    const [uploadResult, setUploadResult] = useState<HubUploadResponse | null>(null);

    const [inspecting, setInspecting] = useState(false);
    const [inspectError, setInspectError] = useState<string | null>(null);
    const [inspectResult, setInspectResult] = useState<HubInspectResponse | null>(null);

    const [framework, setFramework] = useState('auto');
    const [task, setTask] = useState('auto');
    const [imgszText, setImgszText] = useState('');
    const [labelsText, setLabelsText] = useState('');
    const [confirmLabelChange, setConfirmLabelChange] = useState(false);
    const [submitting, setSubmitting] = useState(false);
    const [replaceError, setReplaceError] = useState<string | null>(null);
    const [serverDiff, setServerDiff] = useState<HubLabelDiff | null>(null);

    const [versionsLoading, setVersionsLoading] = useState(false);
    const [versionsError, setVersionsError] = useState<string | null>(null);
    const [versions, setVersions] = useState<HubModelVersion[]>([]);
    const [currentVersion, setCurrentVersion] = useState<number>(1);
    const [rollingBackVersion, setRollingBackVersion] = useState<number | null>(null);
    const [pendingRollback, setPendingRollback] = useState<{
        version?: number;
        diff: HubLabelDiff;
    } | null>(null);
    const [rollbackError, setRollbackError] = useState<string | null>(null);

    const uploadAbortRef = useRef<AbortController | null>(null);
    const inspectAbortRef = useRef<AbortController | null>(null);
    const stagedUploadIdRef = useRef<string | null>(null);

    const cleanupStaged = useCallback((uploadId: string | null) => {
        if (uploadId) {
            core.lambda.hub.deleteUpload(uploadId).catch(() => {
                // Best-effort cleanup.
            });
        }
    }, []);

    const fetchVersions = useCallback(async (modelName: string) => {
        setVersionsLoading(true);
        setVersionsError(null);
        try {
            const resp = await core.lambda.hub.listVersions(modelName);
            setCurrentVersion(resp.current_version);
            const sorted = [...(resp.versions || [])].sort((a, b) => b.version - a.version);
            setVersions(sorted);
        } catch (err) {
            setVersionsError(err instanceof Error ? err.message : String(err));
        } finally {
            setVersionsLoading(false);
        }
    }, []);

    useEffect(() => {
        if (open && model) {
            uploadAbortRef.current?.abort();
            inspectAbortRef.current?.abort();
            stagedUploadIdRef.current = null;

            setActiveTab(initialTab);
            setSelectedFile(null);
            setUploading(false);
            setUploadPercent(0);
            setUploadedBytes(0);
            setUploadError(null);
            setUploadResult(null);
            setInspecting(false);
            setInspectError(null);
            setInspectResult(null);
            setFramework(model.framework || 'auto');
            setTask(model.task || 'auto');
            setImgszText(formatImgsz(model.defaults?.imgsz).replace('×', 'x'));
            setLabelsText(labelsRecordToText(model.labels));
            setConfirmLabelChange(false);
            setSubmitting(false);
            setReplaceError(null);
            setServerDiff(null);
            setPendingRollback(null);
            setRollbackError(null);
            setRollingBackVersion(null);

            fetchVersions(model.name);
        } else {
            uploadAbortRef.current?.abort();
            inspectAbortRef.current?.abort();
        }
    }, [open, model, initialTab, fetchVersions]);

    const handleClose = useCallback(() => {
        uploadAbortRef.current?.abort();
        inspectAbortRef.current?.abort();
        const pendingId = stagedUploadIdRef.current;
        stagedUploadIdRef.current = null;
        cleanupStaged(pendingId);
        onClose();
    }, [cleanupStaged, onClose]);

    const runInspect = useCallback(async (uploadId: string) => {
        inspectAbortRef.current?.abort();
        const controller = new AbortController();
        inspectAbortRef.current = controller;
        setInspecting(true);
        setInspectError(null);

        try {
            const inspected = await core.lambda.hub.inspectUpload(uploadId, {}, controller.signal);
            if (controller.signal.aborted) {
                return;
            }
            setInspectResult(inspected);
            setFramework(inspected.framework || 'auto');
            setTask(inspected.task || 'auto');
            if (inspected.imgsz !== null && inspected.imgsz !== undefined) {
                setImgszText(formatImgsz(inspected.imgsz).replace('×', 'x'));
            }
            if (Object.keys(inspected.labels || {}).length > 0) {
                setLabelsText(labelsRecordToText(inspected.labels));
            }
        } catch (err) {
            if (controller.signal.aborted) {
                return;
            }
            setInspectError(err instanceof Error ? err.message : String(err));
            const code = err instanceof ServerError ? err.code : 0;
            if ([404, 422, 504].includes(code)) {
                stagedUploadIdRef.current = null;
                setUploadResult(null);
            }
        } finally {
            if (inspectAbortRef.current === controller) {
                inspectAbortRef.current = null;
                setInspecting(false);
            }
        }
    }, []);

    const handleUpload = useCallback(async (file: File) => {
        const filenameErr = validateUploadFilenameClient(file.name);
        if (filenameErr) {
            setUploadError(filenameErr);
            return;
        }
        if (file.size <= 0) {
            setUploadError('Uploaded weight file is empty (0 bytes).');
            return;
        }
        const maxMb = systemInfo?.limits?.max_upload_mb;
        if (typeof maxMb === 'number' && maxMb > 0 && file.size > maxMb * 1024 * 1024) {
            setUploadError(`File size (${formatBytes(file.size)}) exceeds the ${maxMb} MB limit.`);
            return;
        }

        if (stagedUploadIdRef.current) {
            cleanupStaged(stagedUploadIdRef.current);
            stagedUploadIdRef.current = null;
        }

        uploadAbortRef.current?.abort();
        const controller = new AbortController();
        uploadAbortRef.current = controller;

        setSelectedFile(file);
        setUploading(true);
        setUploadPercent(0);
        setUploadedBytes(0);
        setUploadError(null);
        setUploadResult(null);
        setInspectResult(null);
        setInspectError(null);
        setReplaceError(null);
        setServerDiff(null);
        setConfirmLabelChange(false);

        try {
            const uploaded = await core.lambda.hub.uploadWeights(file, {
                signal: controller.signal,
                onProgress: (percent, loaded) => {
                    setUploadPercent(percent);
                    setUploadedBytes(loaded);
                },
            });
            if (controller.signal.aborted) {
                cleanupStaged(uploaded.upload_id);
                return;
            }
            stagedUploadIdRef.current = uploaded.upload_id;
            setUploadResult(uploaded);
            setUploadPercent(100);
            setUploadedBytes(file.size);
            await runInspect(uploaded.upload_id);
        } catch (err) {
            if (controller.signal.aborted) {
                setUploadError('Upload cancelled.');
            } else {
                setUploadError(err instanceof Error ? err.message : String(err));
            }
        } finally {
            if (uploadAbortRef.current === controller) {
                uploadAbortRef.current = null;
                setUploading(false);
            }
        }
    }, [cleanupStaged, runInspect, systemInfo?.limits?.max_upload_mb]);

    const localDiff = useMemo<HubLabelDiff | null>(() => {
        if (!model || !uploadResult) {
            return null;
        }
        try {
            const nextLabels = parseLabelsInput(labelsText);
            const diff = computeLocalLabelDiff(model.labels, nextLabels);
            return diff.labels_changed ? diff : null;
        } catch {
            return null;
        }
    }, [model, uploadResult, labelsText]);

    const activeDiff = serverDiff || localDiff;
    const requiresConfirmation = Boolean(activeDiff?.labels_changed);

    const handleReplaceSubmit = async (): Promise<void> => {
        if (!model || !uploadResult) {
            return;
        }
        setReplaceError(null);
        let parsedImgsz: number | [number, number] | undefined;
        let parsedLabels: Record<string, string>;
        try {
            parsedImgsz = parseImgszInput(imgszText);
            parsedLabels = parseLabelsInput(labelsText);
        } catch (err) {
            setReplaceError(err instanceof Error ? err.message : String(err));
            return;
        }

        setSubmitting(true);
        try {
            const res = await core.lambda.hub.replaceWeights(model.name, {
                upload_id: uploadResult.upload_id,
                framework,
                task,
                ...(Object.keys(parsedLabels).length > 0 ? { labels: parsedLabels } : {}),
                ...(parsedImgsz !== undefined ? { imgsz: parsedImgsz } : {}),
                confirm_label_change: confirmLabelChange,
                skip_inspect: Boolean(inspectError && !inspectResult),
            });

            if (res.confirmationRequired && res.labelDiff) {
                setServerDiff(res.labelDiff);
                return;
            }

            stagedUploadIdRef.current = null;
            setUploadResult(null);
            setSelectedFile(null);
            setInspectResult(null);
            setServerDiff(null);
            setConfirmLabelChange(false);
            await Promise.all([
                dispatch(refreshHubStateAsync(true)),
                fetchVersions(model.name),
            ]);
            const nextVersion = res.model?.version ?? (model.version + 1);
            message.success(`Updated "${model.name}" to v${nextVersion}`);
            setActiveTab('versions');
        } catch (err) {
            setReplaceError(err instanceof Error ? err.message : String(err));
        } finally {
            setSubmitting(false);
        }
    };

    const executeRollback = async (version?: number, confirm = false): Promise<void> => {
        if (!model) {
            return;
        }
        setRollbackError(null);
        setRollingBackVersion(version ?? -1);
        try {
            const res = await core.lambda.hub.rollbackModel(model.name, {
                ...(version !== undefined ? { version } : {}),
                confirm_label_change: confirm,
            });
            if (res.confirmationRequired && res.labelDiff) {
                setPendingRollback({ version, diff: res.labelDiff });
                return;
            }
            setPendingRollback(null);
            await Promise.all([
                dispatch(refreshHubStateAsync(true)),
                fetchVersions(model.name),
            ]);
            const restoredVersion = res.model?.version ?? version ?? currentVersion;
            message.success(`Rolled back "${model.name}" to v${restoredVersion}`);
        } catch (err) {
            setRollbackError(err instanceof Error ? err.message : String(err));
        } finally {
            setRollingBackVersion(null);
        }
    };

    const hasPreviousVersion = versions.some((item) => item.version !== currentVersion);

    let uploadProgressStatus: 'exception' | 'active' | 'success' = 'success';
    if (uploadError) {
        uploadProgressStatus = 'exception';
    } else if (uploading) {
        uploadProgressStatus = 'active';
    }

    return (
        <Modal
            open={open}
            title={model ? `Weights & Versions: ${model.name}` : 'Weights & Versions'}
            width={780}
            onCancel={handleClose}
            footer={[
                <Button key='close' onClick={handleClose}>
                    Close
                </Button>,
            ]}
            destroyOnClose
        >
            <Tabs
                activeKey={activeTab}
                onChange={(key) => setActiveTab(key as 'weights' | 'versions')}
                items={[
                    {
                        key: 'weights',
                        label: 'Replace weights',
                        children: (
                            <div className='cvat-hub-wizard-section'>
                                {model && model.in_use > 0 && (
                                    <Alert
                                        type='info'
                                        showIcon
                                        message={`${model.in_use} active request(s) currently running`}
                                        description='In-flight requests will finish using the previous weights version; new requests will use the updated weights.'
                                    />
                                )}

                                <Upload.Dragger
                                    multiple={false}
                                    showUploadList={false}
                                    disabled={uploading || submitting}
                                    accept={KNOWN_WEIGHT_EXTENSIONS.join(',')}
                                    beforeUpload={(file) => {
                                        handleUpload(file);
                                        return false;
                                    }}
                                >
                                    <p className='ant-upload-drag-icon'>
                                        <InboxOutlined />
                                    </p>
                                    <p className='ant-upload-text'>
                                        Click or drag replacement weight file
                                    </p>
                                    <p className='ant-upload-hint'>
                                        Retains up to the 3 most recent versions for instant rollback
                                    </p>
                                </Upload.Dragger>

                                {selectedFile && (
                                    <div className='cvat-hub-upload-progress-box'>
                                        <div className='cvat-hub-upload-progress-header'>
                                            <Text strong>{selectedFile.name}</Text>
                                            <Space>
                                                <Text type='secondary'>
                                                    {`${formatBytes(uploadedBytes)} / ` +
                                                        `${formatBytes(selectedFile.size)}`}
                                                </Text>
                                                {uploading && (
                                                    <Button
                                                        size='small'
                                                        onClick={() => uploadAbortRef.current?.abort()}
                                                    >
                                                        Cancel
                                                    </Button>
                                                )}
                                            </Space>
                                        </div>
                                        <Progress
                                            percent={uploadPercent}
                                            status={uploadProgressStatus}
                                        />
                                    </div>
                                )}

                                {uploadError && (
                                    <Alert
                                        type='error'
                                        showIcon
                                        message='Upload failed'
                                        description={uploadError}
                                    />
                                )}

                                {inspecting && (
                                    <div className='cvat-hub-centered-state'>
                                        <Spin />
                                        <Text type='secondary'>Inspecting replacement weights...</Text>
                                    </div>
                                )}

                                {inspectError && (
                                    <Alert
                                        type='error'
                                        showIcon
                                        message='Inspection error'
                                        description={inspectError}
                                    />
                                )}

                                {uploadResult && !inspecting && (
                                    <div className='cvat-hub-form-grid'>
                                        <Row gutter={12}>
                                            <Col span={8}>
                                                <div className='cvat-hub-form-field'>
                                                    <Text strong>Framework</Text>
                                                    <Select
                                                        value={framework}
                                                        onChange={setFramework}
                                                        options={[
                                                            { value: 'auto', label: 'Auto' },
                                                            { value: 'ultralytics', label: 'Ultralytics' },
                                                            { value: 'onnx', label: 'ONNX' },
                                                            { value: 'pytorch', label: 'PyTorch' },
                                                        ]}
                                                    />
                                                </div>
                                            </Col>
                                            <Col span={8}>
                                                <div className='cvat-hub-form-field'>
                                                    <Text strong>Task</Text>
                                                    <Select
                                                        value={task}
                                                        onChange={setTask}
                                                        options={[
                                                            { value: 'auto', label: 'Auto' },
                                                            { value: 'detection', label: 'Detection' },
                                                            { value: 'segmentation', label: 'Segmentation' },
                                                            { value: 'pose', label: 'Pose' },
                                                            { value: 'classification', label: 'Classification' },
                                                        ]}
                                                    />
                                                </div>
                                            </Col>
                                            <Col span={8}>
                                                <div className='cvat-hub-form-field'>
                                                    <Text strong>Image size</Text>
                                                    <Input
                                                        value={imgszText}
                                                        onChange={(e) => setImgszText(e.target.value)}
                                                        placeholder='640 or 736x1280'
                                                    />
                                                </div>
                                            </Col>
                                        </Row>

                                        <div className='cvat-hub-form-field'>
                                            <Text strong>Labels (id: name per line)</Text>
                                            <Input.TextArea
                                                rows={4}
                                                value={labelsText}
                                                onChange={(e) => setLabelsText(e.target.value)}
                                            />
                                        </div>

                                        {activeDiff && (
                                            <Alert
                                                type='warning'
                                                showIcon
                                                message='Labels changed compared to current version'
                                                description={(
                                                    <Space direction='vertical' size='small'>
                                                        <Text>
                                                            Existing task and project preset
                                                            {' '}
                                                            label mappings may become misaligned.
                                                        </Text>
                                                        {renderLabelDiffSummary(activeDiff)}
                                                        <Checkbox
                                                            checked={confirmLabelChange}
                                                            onChange={(e) => setConfirmLabelChange(e.target.checked)}
                                                        >
                                                            I understand label mappings may drift
                                                            {' '}
                                                            and confirm replacing weights
                                                        </Checkbox>
                                                    </Space>
                                                )}
                                            />
                                        )}

                                        {replaceError && (
                                            <Alert
                                                type='error'
                                                showIcon
                                                message='Could not replace weights'
                                                description={replaceError}
                                            />
                                        )}

                                        <div className='cvat-hub-wizard-footer'>
                                            <span />
                                            <Button
                                                type='primary'
                                                loading={submitting}
                                                disabled={requiresConfirmation && !confirmLabelChange}
                                                onClick={handleReplaceSubmit}
                                            >
                                                Apply new weights
                                            </Button>
                                        </div>
                                    </div>
                                )}
                            </div>
                        ),
                    },
                    {
                        key: 'versions',
                        label: `Version history (${versions.length})`,
                        children: (
                            <div className='cvat-hub-wizard-section'>
                                <div className='cvat-hub-versions-toolbar'>
                                    <Button
                                        icon={<ReloadOutlined />}
                                        loading={versionsLoading}
                                        onClick={() => model && fetchVersions(model.name)}
                                    >
                                        Refresh
                                    </Button>
                                    <Button
                                        type='primary'
                                        icon={<RollbackOutlined />}
                                        disabled={!hasPreviousVersion || rollingBackVersion !== null}
                                        loading={rollingBackVersion === -1}
                                        onClick={() => executeRollback(undefined, false)}
                                    >
                                        Roll back to previous version
                                    </Button>
                                </div>

                                {rollbackError && (
                                    <Alert
                                        type='error'
                                        showIcon
                                        message='Rollback failed'
                                        description={rollbackError}
                                    />
                                )}

                                {pendingRollback && (
                                    <Alert
                                        type='warning'
                                        showIcon
                                        message='Rollback changes model labels'
                                        description={(
                                            <Space direction='vertical' size='small'>
                                                <Text>
                                                    Rolling back will change labels, which can
                                                    {' '}
                                                    affect existing label mappings.
                                                </Text>
                                                {renderLabelDiffSummary(pendingRollback.diff)}
                                                <Space>
                                                    <Button
                                                        type='primary'
                                                        danger
                                                        loading={rollingBackVersion !== null}
                                                        onClick={() => executeRollback(pendingRollback.version, true)}
                                                    >
                                                        Confirm rollback
                                                    </Button>
                                                    <Button onClick={() => setPendingRollback(null)}>
                                                        Cancel
                                                    </Button>
                                                </Space>
                                            </Space>
                                        )}
                                    />
                                )}

                                {versionsError && (
                                    <Alert
                                        type='error'
                                        showIcon
                                        message='Could not load version history'
                                        description={versionsError}
                                        action={(
                                            <Button
                                                size='small'
                                                onClick={() => model && fetchVersions(model.name)}
                                            >
                                                Retry
                                            </Button>
                                        )}
                                    />
                                )}

                                {!versionsError && (
                                    <Table<HubModelVersion>
                                        size='small'
                                        rowKey='version'
                                        loading={versionsLoading}
                                        pagination={false}
                                        locale={{
                                            emptyText: (
                                                <Empty
                                                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                                                    description='No version history available'
                                                />
                                            ),
                                        }}
                                        dataSource={versions}
                                        columns={[
                                            {
                                                title: 'Version',
                                                dataIndex: 'version',
                                                key: 'version',
                                                render: (ver: number) => (
                                                    <Space size='small'>
                                                        <Tag>{`v${ver}`}</Tag>
                                                        {ver === currentVersion && (
                                                            <Tag color='success'>Current</Tag>
                                                        )}
                                                    </Space>
                                                ),
                                            },
                                            {
                                                title: 'Task / Framework',
                                                key: 'meta',
                                                render: (_: unknown, row: HubModelVersion) => (
                                                    <span>{`${row.task} · ${row.framework}`}</span>
                                                ),
                                            },
                                            {
                                                title: 'Labels',
                                                key: 'labels',
                                                render: (_: unknown, row: HubModelVersion) => (
                                                    <span>{Object.keys(row.labels || {}).length}</span>
                                                ),
                                            },
                                            {
                                                title: 'Created',
                                                dataIndex: 'created_at',
                                                key: 'created_at',
                                                render: (val?: string | null) => (
                                                    <span>{val ? dayjs(val).format('YYYY-MM-DD HH:mm') : '—'}</span>
                                                ),
                                            },
                                            {
                                                title: 'Action',
                                                key: 'action',
                                                align: 'right',
                                                render: (_: unknown, row: HubModelVersion) => (
                                                    <Button
                                                        size='small'
                                                        icon={<RollbackOutlined />}
                                                        disabled={
                                                            row.version === currentVersion ||
                                                            rollingBackVersion !== null
                                                        }
                                                        loading={rollingBackVersion === row.version}
                                                        onClick={() => executeRollback(row.version, false)}
                                                    >
                                                        Roll back
                                                    </Button>
                                                ),
                                            },
                                        ]}
                                    />
                                )}
                            </div>
                        ),
                    },
                ]}
            />
        </Modal>
    );
}
