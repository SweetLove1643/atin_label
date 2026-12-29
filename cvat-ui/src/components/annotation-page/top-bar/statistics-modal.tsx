// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useCallback, useEffect, useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Drawer from 'antd/lib/drawer';
import Spin from 'antd/lib/spin';
import Text from 'antd/lib/typography/Text';

import { CombinedState } from 'reducers';
import { Job } from 'cvat-core-wrapper';
import {
    changeAnnotationsFilters, collectStatisticsAsync, fetchAnnotationsAsync,
    searchAnnotationsAsync, showStatistics,
} from 'actions/annotation-actions';
import LazyStatistics from 'components/statistics/lazy-statistics';
import { jobHasUnsavedChanges } from 'utils/annotation';
import { shallowEqual } from 'utils/redux';

const UnsavedStatistics = React.lazy(() => import('components/statistics/unsaved-statistics'));

function StatisticsDrawer(): JSX.Element | null {
    const dispatch = useDispatch();
    const {
        visible, collecting, data, job,
    } = useSelector((state: CombinedState) => ({
        visible: state.annotation.statistics.visible,
        collecting: state.annotation.statistics.collecting,
        data: state.annotation.statistics.data,
        job: state.annotation.job.instance as Job | null | undefined,
    }), shallowEqual);
    const [unsaved, setUnsaved] = useState<boolean | null>(null);

    // Checked when the drawer opens and on request: saving in the background does not switch the view
    const checkUnsaved = useCallback(() => {
        setUnsaved(!!job && jobHasUnsavedChanges(job));
    }, [job]);

    useEffect(() => {
        if (visible) checkUnsaved();
        else setUnsaved(null);
    }, [visible, checkUnsaved]);

    if (!job) return null;

    const onLabelClick = (labelName: string): void => {
        dispatch(showStatistics(false));
        dispatch(changeAnnotationsFilters([{ and: [{ '==': [{ var: 'label' }, labelName] }] }]));
        dispatch(fetchAnnotationsAsync());
        dispatch(searchAnnotationsAsync(job, job.startFrame, job.stopFrame));
    };

    const onRefresh = (): void => {
        dispatch(collectStatisticsAsync(job));
        checkUnsaved();
    };

    let content = <Spin className='cvat-spinner' />;
    if (unsaved === false) {
        content = <LazyStatistics instance={job} onLabelClick={onLabelClick} />;
    } else if (unsaved) {
        content = (
            <>
                <Alert
                    type='info'
                    showIcon
                    className='cvat-job-statistics-unsaved'
                    message='This job has unsaved changes'
                    description={'The numbers below are counted in the browser and include your changes. ' +
                        'The other figures appear after saving.'}
                    action={<Button size='small' onClick={onRefresh}>Refresh</Button>}
                />
                {collecting || !data ? <Spin className='cvat-spinner' /> : (
                    <React.Suspense fallback={<Spin className='cvat-spinner' />}>
                        <UnsavedStatistics job={job} data={data} onLabelClick={onLabelClick} />
                    </React.Suspense>
                )}
            </>
        );
    }

    return (
        <Drawer
            title={`Statistics of job #${job.id}`}
            className='cvat-job-statistics-drawer'
            open={visible}
            width='min(880px, 95vw)'
            destroyOnClose
            onClose={() => dispatch(showStatistics(false))}
        >
            <div>
                <div className='cvat-job-statistics-overview'>
                    <div>
                        <Text type='secondary'>Assignee</Text>
                        <Text>{job.assignee?.username ?? 'Nobody'}</Text>
                    </div>
                    <div>
                        <Text type='secondary'>Start frame</Text>
                        <Text>{job.startFrame}</Text>
                    </div>
                    <div>
                        <Text type='secondary'>Stop frame</Text>
                        <Text>{job.stopFrame}</Text>
                    </div>
                    {!!job.bugTracker && (
                        <div>
                            <Text type='secondary'>Bug tracker</Text>
                            <a href={job.bugTracker} target='_blank' rel='noopener noreferrer'>{job.bugTracker}</a>
                        </div>
                    )}
                </div>
                {content}
            </div>
        </Drawer>
    );
}

export default React.memo(StatisticsDrawer);
