// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useEffect, useRef, useState } from 'react';
import { useDispatch } from 'react-redux';
import Button from 'antd/lib/button';
import Progress from 'antd/lib/progress';
import Space from 'antd/lib/space';
import Table from 'antd/lib/table';
import Text from 'antd/lib/typography/Text';
import notification from 'antd/lib/notification';

import { cancelInferenceByIDAsync, trackInferenceAsync } from 'actions/models-actions';
import { getCore, RQStatus, SerializedFunctionRequest } from 'cvat-core-wrapper';
import { AutolabelTarget } from 'reducers';

const core = getCore();

export interface BatchRun {
    key: string;
    target: AutolabelTarget;
    request: SerializedFunctionRequest | null;
    error: string | null;
}

interface RunState {
    status: RQStatus;
    progress: number;
    processedFrames: number;
    totalFrames: number | null;
    failedFramesCount: number;
    message: string;
}

function getInitialState(request: SerializedFunctionRequest): RunState {
    return {
        status: request.status,
        progress: request.progress ?? 0,
        processedFrames: request.processed_frames ?? 0,
        totalFrames: request.total_frames ?? null,
        failedFramesCount: request.failed_frames_count ?? 0,
        message: '',
    };
}

const statusNames: Partial<Record<RQStatus, string>> = {
    [RQStatus.QUEUED]: 'Queued',
    [RQStatus.STARTED]: 'In progress',
    [RQStatus.FINISHED]: 'Finished',
    [RQStatus.FAILED]: 'Failed',
    [RQStatus.CANCELED]: 'Canceled',
};

const isActive = (state?: RunState): boolean => (
    !!state && [RQStatus.QUEUED, RQStatus.STARTED].includes(state.status)
);

interface Props {
    runs: BatchRun[];
}

function BatchRunsTable(props: Readonly<Props>): JSX.Element {
    const { runs } = props;
    const dispatch = useDispatch();
    const mounted = useRef(true);
    const [states, setStates] = useState<Record<string, RunState>>(() => Object.fromEntries(
        runs.filter((run) => run.request).map((run) => (
            [run.key, getInitialState(run.request as SerializedFunctionRequest)]
        )),
    ));
    const [pending, setPending] = useState<Record<string, boolean>>({});

    const listen = (key: string, requestID: string): void => {
        core.lambda.listen(requestID, (status, progress, message, details) => {
            if (!mounted.current) {
                return;
            }
            setStates((prev) => ({
                ...prev,
                [key]: {
                    status,
                    progress,
                    processedFrames: details?.processedFrames ?? 0,
                    totalFrames: details?.totalFrames ?? null,
                    failedFramesCount: details?.failedFramesCount ?? 0,
                    message: message ?? '',
                },
            }));
        });
    };

    useEffect(() => {
        mounted.current = true;
        runs.forEach((run) => {
            if (run.request) {
                listen(run.key, run.request.id);
            }
        });
        return () => {
            mounted.current = false;
        };
    }, []);

    const withPending = async (key: string, title: string, callback: () => Promise<void>): Promise<void> => {
        setPending((prev) => ({ ...prev, [key]: true }));
        try {
            await callback();
        } catch (error: unknown) {
            notification.error({
                message: title,
                description: error instanceof Error ? error.message : String(error),
            });
        } finally {
            if (mounted.current) {
                setPending((prev) => ({ ...prev, [key]: false }));
            }
        }
    };

    const onCancel = (run: BatchRun, requestID: string): void => {
        withPending(run.key, 'Could not cancel the run', async () => {
            await dispatch(cancelInferenceByIDAsync(requestID, run.target.taskID));
            setStates((prev) => ({ ...prev, [run.key]: { ...prev[run.key], status: RQStatus.CANCELED } }));
        });
    };

    const onRetry = (run: BatchRun, requestID: string): void => {
        withPending(run.key, 'Could not retry the failed frames', async () => {
            const request = await core.lambda.retry(requestID);
            setStates((prev) => ({ ...prev, [run.key]: getInitialState(request) }));
            dispatch(trackInferenceAsync(request));
            listen(run.key, request.id);
        });
    };

    const totalProgress = runs.reduce((acc, run) => {
        const state = states[run.key];
        return acc + (!state || !isActive(state) ? 100 : state.progress);
    }, 0) / Math.max(runs.length, 1);
    const activeCount = runs.filter((run) => isActive(states[run.key])).length;
    const errorsCount = runs.filter((run) => run.error).length;

    return (
        <div className='cvat-batch-runs'>
            <Text className='cvat-batch-runs-summary'>
                {`${runs.length - errorsCount} of ${runs.length} queued, ${activeCount} not finished`}
            </Text>
            <Progress percent={Math.floor(totalProgress)} />
            <Table
                size='small'
                pagination={false}
                rowKey='key'
                rowClassName='cvat-batch-runs-row'
                dataSource={runs}
                columns={[{
                    title: 'Item',
                    key: 'target',
                    render: (_: unknown, { target }: BatchRun) => (
                        target.jobID === null ? `Task #${target.taskID}` : `Job #${target.jobID}`
                    ),
                }, {
                    title: 'Status',
                    key: 'status',
                    render: (_: unknown, run: BatchRun) => {
                        const state = states[run.key];
                        if (!state) {
                            return <Text type='danger'>{`Not queued: ${run.error}`}</Text>;
                        }
                        const failed = [RQStatus.FAILED, RQStatus.UNKNOWN].includes(state.status);
                        return (
                            <>
                                <Text type={failed ? 'danger' : undefined}>
                                    {statusNames[state.status] ?? 'Unknown'}
                                </Text>
                                {failed && !!state.message && (
                                    <Text
                                        className='cvat-batch-runs-message'
                                        type='secondary'
                                        ellipsis={{ tooltip: state.message.slice(-1000) }}
                                    >
                                        {state.message.trim().split('\n').pop()}
                                    </Text>
                                )}
                            </>
                        );
                    },
                }, {
                    title: 'Frames',
                    key: 'frames',
                    render: (_: unknown, run: BatchRun) => {
                        const state = states[run.key];
                        if (!state) {
                            return null;
                        }
                        return (
                            <>
                                <Text>{`${state.processedFrames}/${state.totalFrames ?? '?'}`}</Text>
                                {state.failedFramesCount > 0 && (
                                    <Text type='danger'>{` (${state.failedFramesCount} failed)`}</Text>
                                )}
                            </>
                        );
                    },
                }, {
                    title: '',
                    key: 'actions',
                    render: (_: unknown, run: BatchRun) => {
                        const state = states[run.key];
                        if (!state || !run.request) {
                            return null;
                        }
                        const { id } = run.request;
                        const canRetry = [RQStatus.FINISHED, RQStatus.FAILED].includes(state.status) &&
                            state.failedFramesCount > 0;
                        return (
                            <Space>
                                {isActive(state) && (
                                    <Button
                                        className='cvat-batch-runs-cancel-button'
                                        size='small'
                                        loading={pending[run.key]}
                                        onClick={() => onCancel(run, id)}
                                    >
                                        Cancel
                                    </Button>
                                )}
                                {canRetry && (
                                    <Button
                                        className='cvat-batch-runs-retry-button'
                                        size='small'
                                        loading={pending[run.key]}
                                        onClick={() => onRetry(run, id)}
                                    >
                                        Retry failed frames
                                    </Button>
                                )}
                            </Space>
                        );
                    },
                }]}
            />
            <Text type='secondary'>
                The runs continue when this window is closed. Follow them on the Requests page.
            </Text>
        </div>
    );
}

export default React.memo(BatchRunsTable);
