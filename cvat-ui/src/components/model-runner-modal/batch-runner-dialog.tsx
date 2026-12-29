// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, {
    useCallback, useEffect, useMemo, useState,
} from 'react';
import { useDispatch, useSelector } from 'react-redux';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Checkbox from 'antd/lib/checkbox';
import Modal from 'antd/lib/modal';
import Text from 'antd/lib/typography/Text';

import { getModelsAsync, modelsActions, trackInferenceAsync } from 'actions/models-actions';
import CVATLoadingSpinner from 'components/common/loading-spinner';
import {
    DimensionType, getCore, Job, Label, Task,
} from 'cvat-core-wrapper';
import { AutolabelTarget, CombinedState } from 'reducers';
import { useIsMounted } from 'utils/hooks';
import { shallowEqual } from 'utils/redux';
import BatchRunsTable, { BatchRun } from './batch-runs-table';
import DetectorRunner, { RunnerSettings } from './detector-runner';

const core = getCore();

interface TargetGroup {
    key: string;
    title: string;
    projectId: number | null;
    dimension: DimensionType;
    labels: Label[];
    targets: AutolabelTarget[];
}

function getTargetKey(target: AutolabelTarget): string {
    return target.jobID === null ? `task-${target.taskID}` : `job-${target.jobID}`;
}

export function getTargetName(target: AutolabelTarget): string {
    return target.jobID === null ? `Task #${target.taskID}` : `Job #${target.jobID}`;
}

function getErrorText(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

// Targets without a project may share the settings only if all their labels are the same
function describeLabels(labels: Label[]): string {
    const describe = (label: Label): object => ({
        name: label.name,
        type: label.type,
        attributes: label.attributes
            .map((attr) => ({ name: attr.name, type: attr.inputType, values: attr.values }))
            .sort((a, b) => a.name.localeCompare(b.name)),
        sublabels: (label.structure?.sublabels || []).map(describe),
    });
    return JSON.stringify([...labels].sort((a, b) => a.name.localeCompare(b.name)).map(describe));
}

async function fetchInstance(target: AutolabelTarget): Promise<Task | Job> {
    const [instance] = target.jobID === null ?
        await core.tasks.get({ id: target.taskID }) :
        await core.jobs.get({ jobID: target.jobID });
    if (!instance) {
        throw new Error(`${getTargetName(target)} is not available`);
    }
    return instance;
}

function groupTargets(items: { target: AutolabelTarget; instance: Task | Job }[]): TargetGroup[] {
    const groups: Record<string, TargetGroup> = {};
    for (const { target, instance } of items) {
        const { projectId, labels } = instance;
        const dimension = instance.dimension as DimensionType;
        const owner = projectId ? `project-${projectId}` : describeLabels(labels);
        const key = `${dimension}:${owner}`;
        groups[key] = groups[key] || {
            key,
            title: projectId ? `Project #${projectId}` : 'Without a project',
            projectId: projectId || null,
            dimension,
            labels,
            targets: [],
        };
        groups[key].targets.push(target);
    }
    return Object.values(groups);
}

function BatchRunnerDialog(): JSX.Element | null {
    const dispatch = useDispatch();
    const isMounted = useIsMounted();
    const {
        targets, detectors, reid, modelsInitialized, modelsFetching,
    } = useSelector((state: CombinedState) => ({
        targets: state.models.batchRunnerTargets,
        detectors: state.models.detectors,
        reid: state.models.reid,
        modelsInitialized: state.models.initialized,
        modelsFetching: state.models.fetching,
    }), shallowEqual);

    const visible = targets.length > 0;
    const models = useMemo(() => [...reid, ...detectors], [reid, detectors]);
    const [groups, setGroups] = useState<TargetGroup[] | null>(null);
    const [unavailable, setUnavailable] = useState<BatchRun[]>([]);
    const [settings, setSettings] = useState<Record<string, RunnerSettings | null>>({});
    const [skipped, setSkipped] = useState<Record<string, boolean>>({});
    const [runs, setRuns] = useState<BatchRun[] | null>(null);
    const [submitting, setSubmitting] = useState<boolean>(false);

    useEffect(() => {
        if (visible && !modelsInitialized && !modelsFetching) {
            dispatch(getModelsAsync());
        }
    }, [visible, modelsInitialized, modelsFetching]);

    useEffect(() => {
        let actual = true;
        setGroups(null);
        setUnavailable([]);
        setSettings({});
        setSkipped({});
        setRuns(null);
        setSubmitting(false);
        if (visible) {
            Promise.allSettled(targets.map(fetchInstance)).then((results) => {
                if (!actual) {
                    return;
                }
                const loaded: { target: AutolabelTarget; instance: Task | Job }[] = [];
                const failed: BatchRun[] = [];
                results.forEach((result, idx) => {
                    const target = targets[idx];
                    if (result.status === 'fulfilled') {
                        loaded.push({ target, instance: result.value });
                    } else {
                        failed.push({
                            key: getTargetKey(target), target, request: null, error: getErrorText(result.reason),
                        });
                    }
                });
                setGroups(groupTargets(loaded));
                setUnavailable(failed);
            });
        }
        return () => {
            actual = false;
        };
    }, [targets]);

    const onClose = useCallback(() => {
        dispatch(modelsActions.closeBatchRunner());
    }, []);

    const activeGroups = (groups || []).filter((group) => !skipped[group.key]);
    const activeTargetsCount = activeGroups.reduce((acc, group) => acc + group.targets.length, 0);
    const withoutSettings = activeGroups.filter((group) => !settings[group.key]).length;
    const canRun = activeTargetsCount > 0 && !withoutSettings && !submitting;

    const onRun = async (): Promise<void> => {
        setSubmitting(true);
        const result: BatchRun[] = [...unavailable];
        for (const group of activeGroups) {
            const { model, body } = settings[group.key] as RunnerSettings;
            for (const target of group.targets) {
                const key = getTargetKey(target);
                try {
                    // One by one: the queue keeps the order, and a failure does not stop the others
                    // eslint-disable-next-line no-await-in-loop
                    const request = await core.lambda.run(
                        target.taskID, model, { ...body, ...(target.jobID !== null ? { job: target.jobID } : {}) },
                    );
                    dispatch(trackInferenceAsync(request));
                    result.push({
                        key, target, request, error: null,
                    });
                } catch (error: unknown) {
                    result.push({
                        key, target, request: null, error: getErrorText(error),
                    });
                }
            }
        }
        if (isMounted()) {
            setRuns(result);
            setSubmitting(false);
        }
    };

    if (!visible) {
        return null;
    }

    let content = <CVATLoadingSpinner />;
    if (runs) {
        content = <BatchRunsTable runs={runs} />;
    } else if (groups && modelsInitialized && !modelsFetching) {
        content = (
            <>
                {unavailable.map((run) => (
                    <Alert
                        key={run.key}
                        type='error'
                        showIcon
                        message={`${getTargetName(run.target)} will not be annotated: ${run.error}`}
                    />
                ))}
                {groups.length > 1 && (
                    <Alert
                        type='info'
                        showIcon
                        message={'The selected items have different labels. ' +
                            'Choose a model and check the label mapping for every group.'}
                    />
                )}
                {groups.map((group) => (
                    <div className='cvat-batch-runner-group' key={group.key}>
                        <div className='cvat-batch-runner-group-header'>
                            <div>
                                <Text strong>{group.title}</Text>
                                <br />
                                <Text type='secondary'>{group.targets.map(getTargetName).join(', ')}</Text>
                            </div>
                            {groups.length > 1 && (
                                <Checkbox
                                    checked={!skipped[group.key]}
                                    onChange={(event) => {
                                        const { checked } = event.target;
                                        setSkipped((prev) => ({ ...prev, [group.key]: !checked }));
                                    }}
                                >
                                    Annotate
                                </Checkbox>
                            )}
                        </div>
                        <div style={{ display: skipped[group.key] ? 'none' : undefined }}>
                            <DetectorRunner
                                embedded
                                withCleanup
                                models={models}
                                labels={group.labels}
                                dimension={group.dimension}
                                projectId={group.projectId}
                                onSettingsChange={(value) => {
                                    setSettings((prev) => ({ ...prev, [group.key]: value }));
                                }}
                            />
                        </div>
                    </div>
                ))}
            </>
        );
    }

    return (
        <Modal
            className='cvat-batch-runner-dialog'
            destroyOnClose
            open
            width={runs ? 800 : 640}
            title={`Automatic annotation (${targets.length})`}
            maskClosable={false}
            closable={!submitting}
            keyboard={!submitting}
            onCancel={onClose}
            footer={runs ? (
                <Button className='cvat-batch-runner-close-button' onClick={onClose}>Close</Button>
            ) : (
                <>
                    {!!withoutSettings && !!groups && (
                        <Text type='secondary' className='cvat-batch-runner-hint'>
                            {withoutSettings === 1 ?
                                'Choose a model and a label mapping' :
                                `${withoutSettings} groups need a model and a label mapping`}
                        </Text>
                    )}
                    <Button disabled={submitting} onClick={onClose}>Cancel</Button>
                    <Button
                        className='cvat-batch-runner-run-button'
                        type='primary'
                        disabled={!canRun}
                        loading={submitting}
                        onClick={onRun}
                    >
                        {`Annotate (${activeTargetsCount})`}
                    </Button>
                </>
            )}
        >
            {content}
        </Modal>
    );
}

export default React.memo(BatchRunnerDialog);
