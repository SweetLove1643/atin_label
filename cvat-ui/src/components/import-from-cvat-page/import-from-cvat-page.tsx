// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, {
    useCallback, useEffect, useMemo, useRef, useState,
} from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { Link } from 'react-router-dom';
import {
    CheckCircleOutlined,
    ClockCircleOutlined,
    CloseCircleOutlined,
    DeleteOutlined,
    FileZipOutlined,
    InboxOutlined,
    LoadingOutlined,
    PauseCircleOutlined,
    PlayCircleOutlined,
    ReloadOutlined,
    SyncOutlined,
} from '@ant-design/icons';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Card from 'antd/lib/card';
import Empty from 'antd/lib/empty';
import { Col, Row } from 'antd/lib/grid';
import Progress from 'antd/lib/progress';
import Select from 'antd/lib/select';
import Space from 'antd/lib/space';
import Tag from 'antd/lib/tag';
import Typography from 'antd/lib/typography';
import Upload, { RcFile } from 'antd/lib/upload';
import message from 'antd/lib/message';

import { updateRequestProgress } from 'actions/requests-actions';
import {
    getCore, RQStatus, Storage, StorageLocation,
} from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';
import { useIsMounted } from 'utils/hooks';
import {
    BackupResourceType,
    detectBackupType,
    DetectedBackupType,
} from './zip-backup-detector';

const { Title, Text } = Typography;
const core = getCore();

type QueueItemStatus = 'queued' | 'uploading' | 'processing' | 'completed' | 'failed';

interface ImportQueueItem {
    id: string;
    file: File;
    filename: string;
    sizeBytes: number;
    backupType: BackupResourceType;
    detectedType: DetectedBackupType | null;
    detecting: boolean;
    status: QueueItemStatus;
    progress: number;
    stageText: string;
    rqID: string | null;
    resultId: number | null;
    error: string | null;
}

const ZIP_MIME_TYPES = new Set([
    'application/zip',
    'application/x-zip-compressed',
    'application/x-zip',
]);

function isZipArchiveFile(file: File): boolean {
    return file.name.toLowerCase().endsWith('.zip') || ZIP_MIME_TYPES.has(file.type);
}

function inferBackupTypeFromFilename(filename: string): BackupResourceType {
    return /project/i.test(filename) ? 'project' : 'task';
}

function formatFileSize(bytes: number): string {
    if (bytes < 1024) {
        return `${bytes} B`;
    }
    const units = ['KB', 'MB', 'GB'];
    let value = bytes / 1024;
    let unitIndex = 0;
    while (value >= 1024 && unitIndex < units.length - 1) {
        value /= 1024;
        unitIndex += 1;
    }
    return `${value.toFixed(value >= 10 ? 1 : 2)} ${units[unitIndex]}`;
}

function getErrorMessage(error: unknown): string {
    if (error instanceof Error) {
        return error.message;
    }
    return String(error);
}

function renderStatusTag(item: ImportQueueItem): JSX.Element {
    if (item.detecting) {
        return <Tag icon={<LoadingOutlined />} color='default'>Inspecting</Tag>;
    }
    switch (item.status) {
        case 'queued':
            return <Tag icon={<ClockCircleOutlined />} color='default'>Queued</Tag>;
        case 'uploading':
            return <Tag icon={<SyncOutlined spin />} color='processing'>Uploading</Tag>;
        case 'processing':
            return <Tag icon={<SyncOutlined spin />} color='processing'>Importing</Tag>;
        case 'completed':
            return <Tag icon={<CheckCircleOutlined />} color='success'>Completed</Tag>;
        case 'failed':
            return <Tag icon={<CloseCircleOutlined />} color='error'>Failed</Tag>;
        default:
            return <Tag>{item.status}</Tag>;
    }
}

function ImportFromCvatPageComponent(): JSX.Element {
    const dispatch = useDispatch();
    const isMounted = useIsMounted();
    const currentOrganization = useSelector((state: CombinedState) => state.organizations.current);

    const [items, setItems] = useState<ImportQueueItem[]>([]);
    const [isPaused, setIsPaused] = useState(false);

    const nextIdRef = useRef(1);
    const activeItemIdRef = useRef<string | null>(null);

    const updateItem = useCallback((id: string, patch: Partial<ImportQueueItem>) => {
        if (!isMounted()) {
            return;
        }
        setItems((prev) => prev.map((item) => (item.id === id ? { ...item, ...patch } : item)));
    }, [isMounted]);

    const enqueueFile = useCallback((file: File) => {
        const id = `import-${Date.now()}-${nextIdRef.current}`;
        nextIdRef.current += 1;

        const newItem: ImportQueueItem = {
            id,
            file,
            filename: file.name,
            sizeBytes: file.size,
            backupType: inferBackupTypeFromFilename(file.name),
            detectedType: null,
            detecting: true,
            status: 'queued',
            progress: 0,
            stageText: 'Inspecting archive...',
            rqID: null,
            resultId: null,
            error: null,
        };

        setItems((prev) => [...prev, newItem]);

        detectBackupType(file).then((detected) => {
            if (!isMounted()) {
                return;
            }
            setItems((prev) => prev.map((item) => {
                if (item.id !== id) {
                    return item;
                }
                const resolvedType = detected === 'unknown' ?
                    inferBackupTypeFromFilename(item.filename) : detected;
                return {
                    ...item,
                    detecting: false,
                    detectedType: detected,
                    backupType: resolvedType,
                    stageText: 'Waiting in queue',
                };
            }));
        });
    }, [isMounted]);

    const runItemImport = useCallback(async (item: ImportQueueItem): Promise<void> => {
        if (activeItemIdRef.current !== null) {
            return;
        }
        activeItemIdRef.current = item.id;

        updateItem(item.id, {
            status: 'uploading',
            progress: 0,
            stageText: 'Uploading backup (0%)',
            error: null,
            rqID: null,
            resultId: null,
        });

        try {
            const storage = new Storage({ location: StorageLocation.LOCAL });
            const restoreFn = item.backupType === 'project' ?
                core.classes.Project.restore.bind(core.classes.Project) :
                core.classes.Task.restore.bind(core.classes.Task);

            const rqID = await restoreFn(storage, item.file, (fraction: number) => {
                const clamped = Math.max(0, Math.min(1, fraction));
                const uploadPct = Math.round(clamped * 100);
                updateItem(item.id, {
                    status: 'uploading',
                    progress: Math.min(60, Math.round(clamped * 60)),
                    stageText: `Uploading backup (${uploadPct}%)`,
                });
            });

            updateItem(item.id, {
                status: 'processing',
                rqID,
                progress: 60,
                stageText: 'Queued on server',
            });

            const finishedRequest = await core.requests.listen(rqID, {
                callback: (updatedRequest) => {
                    updateRequestProgress(updatedRequest, dispatch);
                    if (updatedRequest.status === RQStatus.QUEUED) {
                        updateItem(item.id, {
                            status: 'processing',
                            progress: 60,
                            stageText: 'Queued on server',
                        });
                    } else if (updatedRequest.status === RQStatus.STARTED) {
                        const srvFraction = Math.max(0, Math.min(1, updatedRequest.progress ?? 0));
                        const srvPct = Math.round(srvFraction * 100);
                        const progress = Math.min(99, 60 + Math.round(srvFraction * 40));
                        updateItem(item.id, {
                            status: 'processing',
                            progress,
                            stageText: updatedRequest.message || `Restoring on server (${srvPct}%)`,
                        });
                    }
                },
            });

            if (finishedRequest?.status && finishedRequest.status !== RQStatus.FINISHED) {
                throw new Error(finishedRequest.message || 'Import was cancelled');
            }

            updateItem(item.id, {
                status: 'completed',
                progress: 100,
                stageText: 'Import completed',
                resultId: finishedRequest?.resultID ?? null,
                error: null,
            });
        } catch (error: unknown) {
            updateItem(item.id, {
                status: 'failed',
                stageText: 'Import failed',
                error: getErrorMessage(error),
            });
        } finally {
            activeItemIdRef.current = null;
        }
    }, [dispatch, updateItem]);

    useEffect(() => {
        if (isPaused || activeItemIdRef.current !== null) {
            return;
        }
        const hasActiveItem = items.some(
            (item) => item.status === 'uploading' || item.status === 'processing',
        );
        if (hasActiveItem) {
            return;
        }
        const nextQueued = items.find((item) => item.status === 'queued' && !item.detecting);
        if (nextQueued) {
            runItemImport(nextQueued);
        }
    }, [items, isPaused, runItemImport]);

    const handleBeforeUpload = useCallback((file: RcFile) => {
        if (!isZipArchiveFile(file)) {
            message.error(`"${file.name}" is not a ZIP backup archive`);
            return Upload.LIST_IGNORE;
        }
        enqueueFile(file);
        return false;
    }, [enqueueFile]);

    const handleTypeChange = useCallback((id: string, value: BackupResourceType) => {
        updateItem(id, { backupType: value });
    }, [updateItem]);

    const handleRetryItem = useCallback((id: string) => {
        updateItem(id, {
            status: 'queued',
            progress: 0,
            stageText: 'Waiting in queue',
            rqID: null,
            resultId: null,
            error: null,
        });
    }, [updateItem]);

    const handleRetryAllFailed = useCallback(() => {
        setItems((prev) => prev.map((item) => (
            item.status === 'failed' ? {
                ...item,
                status: 'queued',
                progress: 0,
                stageText: 'Waiting in queue',
                rqID: null,
                resultId: null,
                error: null,
            } : item
        )));
    }, []);

    const handleRemoveItem = useCallback((id: string) => {
        setItems((prev) => prev.filter((item) => item.id !== id));
    }, []);

    const handleClearCompleted = useCallback(() => {
        setItems((prev) => prev.filter((item) => item.status !== 'completed'));
    }, []);

    const stats = useMemo(() => {
        let queuedOrActive = 0;
        let completed = 0;
        let failed = 0;
        items.forEach((item) => {
            if (item.status === 'completed') {
                completed += 1;
            } else if (item.status === 'failed') {
                failed += 1;
            } else {
                queuedOrActive += 1;
            }
        });
        return {
            total: items.length,
            queuedOrActive,
            completed,
            failed,
        };
    }, [items]);

    const workspaceLabel = currentOrganization?.name || currentOrganization?.slug || 'Personal workspace';

    return (
        <div className='cvat-import-cvat-page'>
            <div className='cvat-import-cvat-container'>
                <div className='cvat-import-cvat-header'>
                    <div className='cvat-import-cvat-header-text'>
                        <Title level={3} className='cvat-import-cvat-title'>
                            Import from CVAT
                        </Title>
                        <Text type='secondary'>
                            {`Upload CVAT project or task backup archives (.zip) into ${workspaceLabel}`}
                        </Text>
                    </div>
                    <Space wrap>
                        <Button
                            icon={isPaused ? <PlayCircleOutlined /> : <PauseCircleOutlined />}
                            onClick={() => setIsPaused((prev) => !prev)}
                            disabled={!items.length}
                        >
                            {isPaused ? 'Resume queue' : 'Pause queue'}
                        </Button>
                        <Button
                            icon={<ReloadOutlined />}
                            onClick={handleRetryAllFailed}
                            disabled={stats.failed === 0}
                        >
                            Retry failed
                        </Button>
                        <Button
                            onClick={handleClearCompleted}
                            disabled={stats.completed === 0}
                        >
                            Clear completed
                        </Button>
                    </Space>
                </div>

                <Alert
                    type='info'
                    showIcon
                    message='Backup scope'
                    description={
                        'Backups preserve media, labels, attributes, annotations, deleted frames, ' +
                        'job splits, and status. Accounts, permissions, assignees, and review issues ' +
                        'are not included.'
                    }
                />

                <Row gutter={[16, 16]}>
                    <Col xs={12} sm={6}>
                        <Card size='small' className='cvat-import-cvat-stat-card'>
                            <Text type='secondary'>Total files</Text>
                            <div className='cvat-import-cvat-stat-value'>{stats.total}</div>
                        </Card>
                    </Col>
                    <Col xs={12} sm={6}>
                        <Card size='small' className='cvat-import-cvat-stat-card'>
                            <Text type='secondary'>Queued / Active</Text>
                            <div className='cvat-import-cvat-stat-value'>{stats.queuedOrActive}</div>
                        </Card>
                    </Col>
                    <Col xs={12} sm={6}>
                        <Card size='small' className='cvat-import-cvat-stat-card'>
                            <Text type='secondary'>Completed</Text>
                            <div className='cvat-import-cvat-stat-value'>{stats.completed}</div>
                        </Card>
                    </Col>
                    <Col xs={12} sm={6}>
                        <Card size='small' className='cvat-import-cvat-stat-card'>
                            <Text type='secondary'>Failed</Text>
                            <div className='cvat-import-cvat-stat-value'>{stats.failed}</div>
                        </Card>
                    </Col>
                </Row>

                <Card className='cvat-import-cvat-section-card'>
                    <Upload.Dragger
                        multiple
                        showUploadList={false}
                        accept='.zip,application/zip,application/x-zip-compressed'
                        beforeUpload={handleBeforeUpload}
                        className='cvat-import-cvat-dragger'
                    >
                        <p className='ant-upload-drag-icon'>
                            <InboxOutlined />
                        </p>
                        <p className='ant-upload-text'>
                            Click or drag CVAT backup ZIP files here to add them to the import queue
                        </p>
                        <p className='ant-upload-hint'>
                            You can drop multiple project and task backup files at once; they are imported sequentially.
                        </p>
                    </Upload.Dragger>
                </Card>

                <Card
                    title='Import queue'
                    className='cvat-import-cvat-section-card'
                    extra={isPaused ? <Tag color='warning'>Queue paused</Tag> : null}
                >
                    {!items.length ? (
                        <Empty
                            image={Empty.PRESENTED_IMAGE_SIMPLE}
                            description='No backup files queued yet'
                        />
                    ) : (
                        <div className='cvat-import-cvat-queue-list'>
                            {items.map((item) => {
                                const isRunning = item.status === 'uploading' || item.status === 'processing';
                                const canEditType = item.status === 'queued' || item.status === 'failed';
                                const progressStatus = (() => {
                                    if (item.status === 'failed') return 'exception';
                                    if (item.status === 'completed') return 'success';
                                    if (isRunning) return 'active';
                                    return 'normal';
                                })();
                                const targetRoute = item.backupType === 'project' ?
                                    `/projects/${item.resultId}` : `/tasks/${item.resultId}`;

                                return (
                                    <div key={item.id} className='cvat-import-cvat-queue-row'>
                                        <div className='cvat-import-cvat-queue-row-top'>
                                            <div className='cvat-import-cvat-queue-file'>
                                                <FileZipOutlined className='cvat-import-cvat-file-icon' />
                                                <div className='cvat-import-cvat-file-info'>
                                                    <div className='cvat-import-cvat-file-title-line'>
                                                        <Text strong className='cvat-import-cvat-file-name'>
                                                            {item.filename}
                                                        </Text>
                                                        {renderStatusTag(item)}
                                                        {item.detectedType === 'unknown' && (
                                                            <Tag color='warning'>Unrecognized manifest</Tag>
                                                        )}
                                                    </div>
                                                    <div className='cvat-import-cvat-file-meta'>
                                                        {`${formatFileSize(item.sizeBytes)} · ${item.stageText}`}
                                                    </div>
                                                </div>
                                            </div>
                                            <div className='cvat-import-cvat-queue-controls'>
                                                <Select<BackupResourceType>
                                                    size='small'
                                                    value={item.backupType}
                                                    disabled={!canEditType || item.detecting}
                                                    onChange={(value) => handleTypeChange(item.id, value)}
                                                    className='cvat-import-cvat-type-select'
                                                    aria-label={`Backup type for ${item.filename}`}
                                                    options={[
                                                        { value: 'project', label: 'Project' },
                                                        { value: 'task', label: 'Task' },
                                                    ]}
                                                />
                                                {item.status === 'completed' && item.resultId !== null ? (
                                                    <Link to={targetRoute}>
                                                        <Button type='primary' ghost size='small'>
                                                            {item.backupType === 'project' ?
                                                                `Open project #${item.resultId}` :
                                                                `Open task #${item.resultId}`}
                                                        </Button>
                                                    </Link>
                                                ) : null}
                                                {item.status === 'failed' ? (
                                                    <Button
                                                        type='primary'
                                                        size='small'
                                                        icon={<ReloadOutlined />}
                                                        onClick={() => handleRetryItem(item.id)}
                                                    >
                                                        Retry
                                                    </Button>
                                                ) : null}
                                                {!isRunning ? (
                                                    <Button
                                                        type='text'
                                                        size='small'
                                                        icon={<DeleteOutlined />}
                                                        onClick={() => handleRemoveItem(item.id)}
                                                        aria-label={`Remove ${item.filename}`}
                                                    />
                                                ) : null}
                                            </div>
                                        </div>
                                        <div className='cvat-import-cvat-progress-row'>
                                            <Progress
                                                percent={item.progress}
                                                status={progressStatus}
                                                size='small'
                                            />
                                            {item.error ? (
                                                <Text className='cvat-import-cvat-error'>
                                                    {item.error}
                                                </Text>
                                            ) : null}
                                        </div>
                                    </div>
                                );
                            })}
                        </div>
                    )}
                </Card>
            </div>
        </div>
    );
}

export default React.memo(ImportFromCvatPageComponent);
