// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useEffect, useRef, useState } from 'react';
import { useDispatch } from 'react-redux';
import Button from 'antd/lib/button';
import Modal from 'antd/lib/modal';
import notification from 'antd/lib/notification';
import Progress from 'antd/lib/progress';
import Text from 'antd/lib/typography/Text';

import { AnnotationActionTypes, fetchAnnotationsAsync, saveAnnotationsAsync } from 'actions/annotation-actions';
import {
    getCore, Job, LambdaRequestProgress, MLModel, RQStatus,
} from 'cvat-core-wrapper';
import { ThunkAction, ThunkDispatch } from 'utils/redux';

const core = getCore();

export interface ReautoRange {
    model: MLModel;
    body: object;
    startFrame: number;
    stopFrame: number;
}

interface Props {
    job: Job;
    range: ReautoRange;
    onFinish(): void;
}

// Shows the labels from the server, when the job is still open
function reloadJobAnnotationsAsync(job: Job): ThunkAction {
    return async (dispatch: ThunkDispatch, getState): Promise<void> => {
        if (getState().annotation.job.instance?.id !== job.id) return;
        await job.annotations.clear({ reload: true });
        await job.actions.clear();
        // the canvas needs an empty list first: the same client ID can get another type
        dispatch({ type: AnnotationActionTypes.UPLOAD_JOB_ANNOTATIONS_SUCCESS });
        setTimeout(() => dispatch(fetchAnnotationsAsync()));
    };
}

function undoRunAsync(job: Job, snapshotID: string): ThunkAction {
    return async (dispatch: ThunkDispatch): Promise<void> => {
        try {
            const snapshots = await core.lambda.snapshots.list({ job: job.id });
            const snapshot = snapshots.find(({ id }) => id === snapshotID);
            const changed = snapshot?.annotations_changed || await job.annotations.hasUnsavedChanges();
            const confirmed = !changed || await new Promise<boolean>((resolve) => {
                Modal.confirm({
                    title: 'Undo this run?',
                    content: 'The labels were changed after the run. These changes will be lost too.',
                    okText: 'Undo the run',
                    okButtonProps: { danger: true },
                    onOk: () => resolve(true),
                    onCancel: () => resolve(false),
                });
            });
            if (!confirmed) return;

            await core.lambda.snapshots.restore(snapshotID, { job: job.id });
            await dispatch(reloadJobAnnotationsAsync(job));
            notification.success({ message: 'The labels are back to the state before the run' });
        } catch (error: unknown) {
            notification.error({
                message: 'Could not undo the run',
                description: error instanceof Error ? error.message : String(error),
            });
        }
    };
}

// A stopped run still writes the images that it has finished. The snapshot tells when it is over.
async function waitForSnapshot(job: Job, knownIDs: string[]): Promise<string | null> {
    for (let attempt = 0; attempt < 40; attempt++) {
        const snapshot = (await core.lambda.snapshots.list({ job: job.id }))
            .find(({ id, reason }) => !knownIDs.includes(id) && reason !== 'pre_restore');
        if (snapshot?.run_finished_at) return snapshot.id;
        if (!snapshot && attempt >= 6) return null; // stopped before it started
        await new Promise((resolve) => { setTimeout(resolve, 500); });
    }
    return null;
}

interface RunResult {
    status: RQStatus | null; // null when the user stopped the run
    error?: string;
    details?: LambdaRequestProgress;
}

// The server changes the labels of the job, so nothing can be edited here until the run ends
function ReautoRangeRun({ job, range, onFinish }: Props): JSX.Element {
    const dispatch = useDispatch<ThunkDispatch>();
    const [requestID, setRequestID] = useState<string | null>(null);
    const [cancelling, setCancelling] = useState(false);
    const [done, setDone] = useState(0);
    const resolveRun = useRef<(result: RunResult) => void>(() => {});
    const total = range.stopFrame - range.startFrame + 1;

    const run = async (): Promise<void> => {
        await dispatch(saveAnnotationsAsync());
        if (await job.annotations.hasUnsavedChanges()) {
            throw new Error('The labels could not be saved, so the model was not started');
        }

        const knownIDs = (await core.lambda.snapshots.list({ job: job.id })).map(({ id }) => id);
        const request = await core.lambda.run(job.taskId, range.model, {
            ...range.body,
            job: job.id,
            start_frame: range.startFrame,
            stop_frame: range.stopFrame,
        });

        const result = await new Promise<RunResult>((resolve) => {
            resolveRun.current = resolve;
            setRequestID(request.id);
            core.lambda.listen(request.id, (status, _progress, error, details) => {
                if ([RQStatus.QUEUED, RQStatus.STARTED].includes(status)) {
                    setDone(details?.processedFrames ?? 0);
                } else {
                    resolve({ status, error, details });
                }
            });
        });

        const snapshotID = await waitForSnapshot(job, knownIDs);
        await dispatch(reloadJobAnnotationsAsync(job));

        const key = `reauto-range-${request.id}`;
        const failed = result.details?.failedFramesCount ?
            `${result.details.failedFramesCount} images failed and keep their old labels` : undefined;
        const common = {
            key,
            className: 'cvat-reauto-range-notification',
            btn: snapshotID ? (
                <Button
                    className='cvat-reauto-range-undo-button'
                    size='small'
                    onClick={() => {
                        notification.destroy(key);
                        dispatch(undoRunAsync(job, snapshotID));
                    }}
                >
                    Undo this run
                </Button>
            ) : undefined,
        };
        if (result.status === RQStatus.FINISHED) {
            notification.success({
                ...common,
                message: `Images ${range.startFrame}–${range.stopFrame} are labeled`,
                description: failed,
                duration: 15,
            });
        } else {
            notification.warning({
                ...common,
                message: 'Auto-labeling stopped before the end',
                description: failed ?? result.error?.trim().split('\n').pop(),
                duration: null,
            });
        }
    };

    useEffect(() => {
        run().catch((error: unknown) => {
            notification.error({
                message: 'Could not run auto-labeling',
                description: error instanceof Error ? error.message : String(error),
                duration: null,
            });
        }).finally(onFinish);
    }, []);

    return (
        <Modal
            className='cvat-reauto-range-modal'
            title={`Auto-labeling images ${range.startFrame}–${range.stopFrame}`}
            open
            closable={false}
            maskClosable={false}
            keyboard={false}
            footer={(
                <Button
                    className='cvat-reauto-range-cancel-button'
                    disabled={!requestID}
                    loading={cancelling}
                    onClick={() => {
                        setCancelling(true);
                        core.lambda.cancel(requestID as string)
                            .then(() => resolveRun.current({ status: null }))
                            .catch(() => setCancelling(false));
                    }}
                >
                    Stop
                </Button>
            )}
        >
            <Progress percent={Math.floor((done / total) * 100)} />
            <Text type='secondary'>{requestID ? `${done} of ${total} images` : 'Saving and starting…'}</Text>
        </Modal>
    );
}

export default React.memo(ReautoRangeRun);
