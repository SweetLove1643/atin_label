// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, {
    useCallback, useEffect, useMemo, useState,
} from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { Link } from 'react-router-dom';
import dayjs from 'dayjs';
import {
    CloseCircleOutlined,
    FolderAddOutlined,
    PlusOutlined,
    ReloadOutlined,
    RobotOutlined,
} from '@ant-design/icons';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Card from 'antd/lib/card';
import Empty from 'antd/lib/empty';
import Modal from 'antd/lib/modal';
import Progress from 'antd/lib/progress';
import Skeleton from 'antd/lib/skeleton';
import Space from 'antd/lib/space';
import Tag from 'antd/lib/tag';
import Typography from 'antd/lib/typography';
import { Col, Row } from 'antd/lib/grid';

import { cancelInferenceAsync, getInferenceStatusAsync } from 'actions/models-actions';
import JobStageStateBadges from 'components/job-item/job-status-visuals';
import {
    getCore, Job, MLModel, RQStatus,
} from 'cvat-core-wrapper';
import { ActiveInference, CombinedState } from 'reducers';
import { shallowEqual } from 'utils/redux';
import { readLatestFrameStorage } from 'utils/remember-latest-frame';
import { useIsMounted } from 'utils/hooks';

const { Title, Text } = Typography;
const core = getCore();

interface SectionState<T> {
    loading: boolean;
    error: string | null;
    items: T[];
    total: number;
}

interface AutolabelEntry {
    taskID: number;
    inference: ActiveInference;
    modelName: string;
}

function getErrorMessage(error: unknown): string {
    if (error instanceof Error) {
        return error.message;
    }
    return String(error);
}

function JobSummaryRow({
    job,
    latestFrame,
}: Readonly<{ job: Job; latestFrame?: number }>): JSX.Element {
    const frameCount = job.stopFrame - job.startFrame + 1;
    const updatedLabel = job.updatedDate ? dayjs(job.updatedDate).fromNow() : '';

    return (
        <div className='cvat-my-work-job-row'>
            <div className='cvat-my-work-job-main'>
                <div className='cvat-my-work-job-title-line'>
                    <Link to={`/tasks/${job.taskId}/jobs/${job.id}`} className='cvat-my-work-job-link'>
                        <Text strong>{`Job #${job.id}`}</Text>
                    </Link>
                    <JobStageStateBadges stage={job.stage} state={job.state} />
                    {typeof latestFrame === 'number' && (
                        <Tag className='cvat-my-work-frame-tag'>{`Frame #${latestFrame}`}</Tag>
                    )}
                </div>
                <div className='cvat-my-work-job-meta'>
                    {job.projectId ? (
                        <>
                            <Link to={`/projects/${job.projectId}`} className='cvat-my-work-meta-link'>
                                {job.projectName || `Project #${job.projectId}`}
                            </Link>
                            <span className='cvat-my-work-meta-sep'>›</span>
                        </>
                    ) : null}
                    {job.taskId ? (
                        <Link to={`/tasks/${job.taskId}`} className='cvat-my-work-meta-link'>
                            {job.taskName || `Task #${job.taskId}`}
                        </Link>
                    ) : null}
                    <span className='cvat-my-work-meta-sep'>·</span>
                    <Text type='secondary'>{`${frameCount} frames`}</Text>
                    {updatedLabel ? (
                        <>
                            <span className='cvat-my-work-meta-sep'>·</span>
                            <Text type='secondary'>{`Updated ${updatedLabel}`}</Text>
                        </>
                    ) : null}
                </div>
            </div>
            <div className='cvat-my-work-job-action'>
                <Link to={`/tasks/${job.taskId}/jobs/${job.id}`}>
                    <Button type='primary' ghost size='small'>
                        Open
                    </Button>
                </Link>
            </div>
        </div>
    );
}

function MyWorkPageComponent(): JSX.Element {
    const dispatch = useDispatch();
    const isMounted = useIsMounted();

    const {
        user,
        currentOrganization,
        inferences,
        detectors,
        reid,
    } = useSelector((state: CombinedState) => ({
        user: state.auth.user,
        currentOrganization: state.organizations.current,
        inferences: state.models.inferences,
        detectors: state.models.detectors,
        reid: state.models.reid,
    }), shallowEqual);

    const [assigned, setAssigned] = useState<SectionState<Job>>({
        loading: true,
        error: null,
        items: [],
        total: 0,
    });
    const [recent, setRecent] = useState<SectionState<Job>>({
        loading: true,
        error: null,
        items: [],
        total: 0,
    });
    const [autolabelLoading, setAutolabelLoading] = useState(true);
    const [autolabelError, setAutolabelError] = useState<string | null>(null);

    const latestFramesMap = useMemo(() => readLatestFrameStorage(), []);

    const fetchAssignedJobs = useCallback(async () => {
        if (!user?.username) {
            setAssigned({
                loading: false,
                error: null,
                items: [],
                total: 0,
            });
            return;
        }

        setAssigned((prev) => ({ ...prev, loading: true, error: null }));
        try {
            const filter = JSON.stringify({
                and: [{ '==': [{ var: 'assignee' }, user.username] }],
            });
            const jobs = await core.jobs.get({
                page: 1,
                pageSize: 10,
                sort: '-updated_date',
                filter,
            });
            if (isMounted()) {
                setAssigned({
                    loading: false,
                    error: null,
                    items: Array.from(jobs),
                    total: jobs.count,
                });
            }
        } catch (error: unknown) {
            if (isMounted()) {
                setAssigned((prev) => ({
                    ...prev,
                    loading: false,
                    error: getErrorMessage(error),
                }));
            }
        }
    }, [user?.username, isMounted]);

    const fetchRecentJobs = useCallback(async () => {
        setRecent((prev) => ({ ...prev, loading: true, error: null }));
        try {
            const jobs = await core.jobs.get({
                page: 1,
                pageSize: 8,
                sort: '-updated_date',
            });
            if (isMounted()) {
                const recentOrder = Array.from(latestFramesMap.keys());
                const sorted = Array.from(jobs).sort((a, b) => {
                    const idxA = recentOrder.indexOf(a.id);
                    const idxB = recentOrder.indexOf(b.id);
                    if (idxA !== -1 && idxB !== -1) return idxA - idxB;
                    if (idxA !== -1) return -1;
                    if (idxB !== -1) return 1;
                    return 0;
                });
                setRecent({
                    loading: false,
                    error: null,
                    items: sorted,
                    total: jobs.count,
                });
            }
        } catch (error: unknown) {
            if (isMounted()) {
                setRecent((prev) => ({
                    ...prev,
                    loading: false,
                    error: getErrorMessage(error),
                }));
            }
        }
    }, [latestFramesMap, isMounted]);

    const refreshAutolabel = useCallback(async () => {
        setAutolabelLoading(true);
        setAutolabelError(null);
        try {
            await dispatch(getInferenceStatusAsync());
        } catch (error: unknown) {
            if (isMounted()) {
                setAutolabelError(getErrorMessage(error));
            }
        } finally {
            if (isMounted()) {
                setAutolabelLoading(false);
            }
        }
    }, [dispatch, isMounted]);

    useEffect(() => {
        fetchAssignedJobs();
        fetchRecentJobs();
        refreshAutolabel();
    }, [fetchAssignedJobs, fetchRecentJobs, refreshAutolabel]);

    const modelNameMap = useMemo(() => {
        const map = new Map<string | number, string>();
        [...detectors, ...reid].forEach((model: MLModel) => {
            map.set(model.id, model.name);
        });
        return map;
    }, [detectors, reid]);

    const activeAutolabels = useMemo((): AutolabelEntry[] => (
        Object.entries(inferences)
            .map(([taskKey, inference]) => ({
                taskID: Number(taskKey),
                inference,
                modelName: modelNameMap.get(inference.functionID) || String(inference.functionID),
            }))
            .filter(({ inference }) => [RQStatus.QUEUED, RQStatus.STARTED].includes(inference.status))
    ), [inferences, modelNameMap]);

    const handleCancelAutolabel = useCallback((entry: AutolabelEntry) => {
        Modal.confirm({
            title: `Cancel autolabel on Task #${entry.taskID}?`,
            content: `Running model: ${entry.modelName}`,
            okText: 'Cancel autolabel',
            okButtonProps: { danger: true },
            onOk: () => {
                dispatch(cancelInferenceAsync(entry.taskID));
            },
        });
    }, [dispatch]);

    const workspaceLabel = currentOrganization?.name || currentOrganization?.slug || 'Personal workspace';

    return (
        <div className='cvat-my-work-page'>
            <div className='cvat-my-work-container'>
                <div className='cvat-my-work-header'>
                    <div className='cvat-my-work-header-text'>
                        <Title level={3} className='cvat-my-work-title'>
                            My work
                        </Title>
                        <Text type='secondary'>
                            {`${user?.username || 'User'} · ${workspaceLabel}`}
                        </Text>
                    </div>
                    <Space wrap>
                        <Link to='/tasks/create'>
                            <Button type='primary' icon={<PlusOutlined />}>
                                New task
                            </Button>
                        </Link>
                        <Link to='/projects/create'>
                            <Button icon={<FolderAddOutlined />}>
                                New project
                            </Button>
                        </Link>
                    </Space>
                </div>

                <Row gutter={[16, 16]} className='cvat-my-work-summary'>
                    <Col xs={24} sm={8}>
                        <Card size='small' className='cvat-my-work-stat-card'>
                            <Text type='secondary'>Assigned jobs</Text>
                            <div className='cvat-my-work-stat-value'>
                                {assigned.loading ? '—' : assigned.total}
                            </div>
                        </Card>
                    </Col>
                    <Col xs={24} sm={8}>
                        <Card size='small' className='cvat-my-work-stat-card'>
                            <Text type='secondary'>Recent jobs</Text>
                            <div className='cvat-my-work-stat-value'>
                                {recent.loading ? '—' : recent.items.length}
                            </div>
                        </Card>
                    </Col>
                    <Col xs={24} sm={8}>
                        <Card size='small' className='cvat-my-work-stat-card'>
                            <Text type='secondary'>Running autolabel</Text>
                            <div className='cvat-my-work-stat-value'>
                                {autolabelLoading && !activeAutolabels.length ? '—' : activeAutolabels.length}
                            </div>
                        </Card>
                    </Col>
                </Row>

                <Row gutter={[16, 16]} className='cvat-my-work-grid'>
                    <Col xs={24} lg={14}>
                        <Card
                            title='Assigned to me'
                            className='cvat-my-work-section-card'
                            extra={(
                                <Space size='small'>
                                    <Button
                                        type='text'
                                        size='small'
                                        icon={<ReloadOutlined />}
                                        onClick={fetchAssignedJobs}
                                        aria-label='Refresh assigned jobs'
                                    />
                                    <Link to='/jobs'>View all</Link>
                                </Space>
                            )}
                        >
                            {assigned.loading ? (
                                <Skeleton active paragraph={{ rows: 4 }} />
                            ) : null}
                            {!assigned.loading && assigned.error ? (
                                <Alert
                                    type='error'
                                    showIcon
                                    message='Could not load assigned jobs'
                                    description={assigned.error}
                                    action={(
                                        <Button size='small' onClick={fetchAssignedJobs}>
                                            Retry
                                        </Button>
                                    )}
                                />
                            ) : null}
                            {!assigned.loading && !assigned.error && !assigned.items.length ? (
                                <Empty
                                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                                    description='No jobs assigned to you'
                                />
                            ) : null}
                            {!assigned.loading && !assigned.error && assigned.items.length ? (
                                <div className='cvat-my-work-job-list'>
                                    {assigned.items.map((job) => (
                                        <JobSummaryRow
                                            key={job.id}
                                            job={job}
                                            latestFrame={latestFramesMap.get(job.id)}
                                        />
                                    ))}
                                </div>
                            ) : null}
                        </Card>
                    </Col>

                    <Col xs={24} lg={10}>
                        <Space direction='vertical' size={16} className='cvat-my-work-side-stack'>
                            <Card
                                title='Running autolabel'
                                className='cvat-my-work-section-card'
                                extra={(
                                    <Button
                                        type='text'
                                        size='small'
                                        icon={<ReloadOutlined />}
                                        onClick={refreshAutolabel}
                                        aria-label='Refresh autolabel status'
                                    />
                                )}
                            >
                                {autolabelLoading && !activeAutolabels.length ? (
                                    <Skeleton active paragraph={{ rows: 2 }} />
                                ) : null}
                                {!autolabelLoading && autolabelError ? (
                                    <Alert
                                        type='error'
                                        showIcon
                                        message='Could not load autolabel status'
                                        description={autolabelError}
                                        action={(
                                            <Button size='small' onClick={refreshAutolabel}>
                                                Retry
                                            </Button>
                                        )}
                                    />
                                ) : null}
                                {!autolabelLoading && !autolabelError && !activeAutolabels.length ? (
                                    <Empty
                                        image={Empty.PRESENTED_IMAGE_SIMPLE}
                                        description='No autolabel runs in progress'
                                    />
                                ) : null}
                                {activeAutolabels.length ? (
                                    <div className='cvat-my-work-autolabel-list'>
                                        {activeAutolabels.map((entry) => {
                                            const percent = Math.round(entry.inference.progress || 0);
                                            const statusColor = entry.inference.status === RQStatus.STARTED ?
                                                'processing' : 'default';
                                            return (
                                                <div key={entry.taskID} className='cvat-my-work-autolabel-item'>
                                                    <div className='cvat-my-work-autolabel-top'>
                                                        <Space size='small'>
                                                            <RobotOutlined />
                                                            <Link to={`/tasks/${entry.taskID}`}>
                                                                <Text strong>{`Task #${entry.taskID}`}</Text>
                                                            </Link>
                                                            <Tag color={statusColor}>{entry.inference.status}</Tag>
                                                        </Space>
                                                        <Button
                                                            type='text'
                                                            danger
                                                            size='small'
                                                            icon={<CloseCircleOutlined />}
                                                            onClick={() => handleCancelAutolabel(entry)}
                                                            aria-label={`Cancel autolabel on Task #${entry.taskID}`}
                                                        >
                                                            Cancel
                                                        </Button>
                                                    </div>
                                                    <Text type='secondary' className='cvat-my-work-autolabel-model'>
                                                        {entry.modelName}
                                                    </Text>
                                                    <Progress percent={percent} size='small' />
                                                </div>
                                            );
                                        })}
                                    </div>
                                ) : null}
                            </Card>

                            <Card
                                title='Recent jobs'
                                className='cvat-my-work-section-card'
                                extra={(
                                    <Space size='small'>
                                        <Button
                                            type='text'
                                            size='small'
                                            icon={<ReloadOutlined />}
                                            onClick={fetchRecentJobs}
                                            aria-label='Refresh recent jobs'
                                        />
                                        <Link to='/jobs'>View all</Link>
                                    </Space>
                                )}
                            >
                                {recent.loading ? (
                                    <Skeleton active paragraph={{ rows: 4 }} />
                                ) : null}
                                {!recent.loading && recent.error ? (
                                    <Alert
                                        type='error'
                                        showIcon
                                        message='Could not load recent jobs'
                                        description={recent.error}
                                        action={(
                                            <Button size='small' onClick={fetchRecentJobs}>
                                                Retry
                                            </Button>
                                        )}
                                    />
                                ) : null}
                                {!recent.loading && !recent.error && !recent.items.length ? (
                                    <Empty
                                        image={Empty.PRESENTED_IMAGE_SIMPLE}
                                        description='No recent jobs found'
                                    />
                                ) : null}
                                {!recent.loading && !recent.error && recent.items.length ? (
                                    <div className='cvat-my-work-job-list'>
                                        {recent.items.map((job) => (
                                            <JobSummaryRow
                                                key={job.id}
                                                job={job}
                                                latestFrame={latestFramesMap.get(job.id)}
                                            />
                                        ))}
                                    </div>
                                ) : null}
                            </Card>
                        </Space>
                    </Col>
                </Row>
            </div>
        </div>
    );
}

export default React.memo(MyWorkPageComponent);
