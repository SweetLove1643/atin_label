// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, { useCallback, useEffect, useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import dayjs from 'dayjs';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Modal from 'antd/lib/modal';
import Table from 'antd/lib/table';
import Tag from 'antd/lib/tag';
import Text from 'antd/lib/typography/Text';
import notification from 'antd/lib/notification';

import { modelsActions } from 'actions/models-actions';
import { AutolabelSnapshotTarget, getCore, SerializedAutolabelSnapshot } from 'cvat-core-wrapper';
import { AutolabelTarget, CombinedState } from 'reducers';

const core = getCore();

function getSnapshotTarget(target: AutolabelTarget): AutolabelSnapshotTarget {
    return target.jobID === null ? { task: target.taskID } : { job: target.jobID };
}

function describeCounts(counts: SerializedAutolabelSnapshot['counts']): string {
    return `${counts.shapes} shapes, ${counts.tracks} tracks, ${counts.tags} tags`;
}

function AutolabelRunsModal(): JSX.Element | null {
    const dispatch = useDispatch();
    const target = useSelector((state: CombinedState) => state.models.autolabelRunsTarget);
    const [snapshots, setSnapshots] = useState<SerializedAutolabelSnapshot[]>([]);
    const [fetching, setFetching] = useState<boolean>(false);
    const [error, setError] = useState<string | null>(null);
    const [reloadCounter, setReloadCounter] = useState<number>(0);

    useEffect(() => {
        let actual = true;
        setError(null);
        if (target) {
            setFetching(true);
            core.lambda.snapshots.list(getSnapshotTarget(target)).then((result) => {
                if (actual) {
                    setSnapshots(result);
                }
            }).catch((err: unknown) => {
                if (actual) {
                    setError(err instanceof Error ? err.message : String(err));
                }
            }).finally(() => {
                if (actual) {
                    setFetching(false);
                }
            });
        }
        return () => {
            actual = false;
        };
    }, [target, reloadCounter]);

    useEffect(() => {
        setSnapshots([]);
    }, [target]);

    const onClose = useCallback(() => {
        dispatch(modelsActions.closeAutolabelRuns());
    }, []);

    if (!target) {
        return null;
    }

    const targetName = target.jobID === null ? `task #${target.taskID}` : `job #${target.jobID}`;

    const onRestore = (snapshot: SerializedAutolabelSnapshot): void => {
        Modal.confirm({
            className: 'cvat-modal-confirm-undo-autolabel',
            title: `Return the annotations of ${targetName} to the state before this run?`,
            content: (
                <>
                    {snapshot.annotations_changed && (
                        <Alert
                            className='cvat-undo-autolabel-changed-warning'
                            type='warning'
                            showIcon
                            message={'The annotations have changed since this run. ' +
                                'Manual changes and the results of later runs will be lost too.'}
                        />
                    )}
                    <p>{`After this there will be ${describeCounts(snapshot.counts)}.`}</p>
                    <p>
                        The current annotations are saved first and appear in this list. Anyone who has
                        this data open in the editor must reload the page before saving.
                    </p>
                </>
            ),
            okText: 'Undo the run',
            okButtonProps: { danger: true },
            onOk: async () => {
                try {
                    await core.lambda.snapshots.restore(snapshot.id, getSnapshotTarget(target));
                    notification.success({ message: `The annotations of ${targetName} have been restored` });
                } catch (err: unknown) {
                    notification.error({
                        message: 'Could not restore the annotations',
                        description: err instanceof Error ? err.message : String(err),
                    });
                }
                setReloadCounter((prev) => prev + 1);
            },
        });
    };

    return (
        <Modal
            className='cvat-autolabel-runs-modal'
            open
            destroyOnClose
            width={800}
            title={`Undo automatic annotation: ${targetName}`}
            onCancel={onClose}
            footer={<Button onClick={onClose}>Close</Button>}
        >
            {error && <Alert type='error' showIcon message={error} />}
            <Table
                size='small'
                rowKey='id'
                rowClassName='cvat-autolabel-runs-row'
                loading={fetching}
                pagination={false}
                dataSource={snapshots}
                locale={{
                    emptyText: target.jobID === null ?
                        'No runs on the whole task. Runs on a single job are in the menu of the job.' :
                        'No runs on this job. Runs on the whole task are in the menu of the task.',
                }}
                columns={[{
                    title: 'Run',
                    key: 'run',
                    render: (_: unknown, snapshot: SerializedAutolabelSnapshot) => (
                        <>
                            <Text>
                                {snapshot.reason === 'pre_restore' ?
                                    'Saved before a restore' : (snapshot.function_id ?? 'Unknown model')}
                            </Text>
                            <br />
                            <Text type='secondary'>
                                {snapshot.created_at ? dayjs(snapshot.created_at).format('MMM Do YY, H:mm:ss') : ''}
                            </Text>
                        </>
                    ),
                }, {
                    title: 'Annotations before it',
                    key: 'counts',
                    render: (_: unknown, snapshot: SerializedAutolabelSnapshot) => describeCounts(snapshot.counts),
                }, {
                    title: '',
                    key: 'changed',
                    render: (_: unknown, snapshot: SerializedAutolabelSnapshot) => (
                        snapshot.annotations_changed ? <Tag color='warning'>Changed since</Tag> : null
                    ),
                }, {
                    title: '',
                    key: 'actions',
                    render: (_: unknown, snapshot: SerializedAutolabelSnapshot) => (
                        <Button
                            className='cvat-autolabel-runs-restore-button'
                            size='small'
                            disabled={fetching}
                            onClick={() => onRestore(snapshot)}
                        >
                            {snapshot.reason === 'pre_restore' ? 'Restore' : 'Undo'}
                        </Button>
                    ),
                }]}
            />
        </Modal>
    );
}

export default React.memo(AutolabelRunsModal);
