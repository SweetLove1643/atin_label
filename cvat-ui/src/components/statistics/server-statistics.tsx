// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, {
    useCallback, useEffect, useRef, useState,
} from 'react';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Spin from 'antd/lib/spin';
import { ReloadOutlined } from '@ant-design/icons';

import { Job, Project, Task } from 'cvat-core-wrapper';
import dayjs from 'utils/dayjs-wrapper';
import StatisticsView, { ServerStatistics } from './statistics-view';

interface Props {
    instance: Project | Task | Job;
    onLabelClick?: (labelName: string) => void;
}

export default function ServerStatisticsComponent({ instance, onLabelClick }: Readonly<Props>): JSX.Element {
    const [statistics, setStatistics] = useState<ServerStatistics | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [fetching, setFetching] = useState(true);
    const lastRequest = useRef(0);

    const load = useCallback((): void => {
        lastRequest.current += 1;
        const request = lastRequest.current;
        setFetching(true);
        setError(null);
        instance.statistics().then((result: ServerStatistics) => {
            if (request === lastRequest.current) setStatistics(result);
        }).catch((reason: unknown) => {
            if (request === lastRequest.current) {
                setError(reason instanceof Error ? reason.message : String(reason));
            }
        }).finally(() => {
            if (request === lastRequest.current) setFetching(false);
        });
    }, [instance.id]);

    useEffect(() => {
        setStatistics(null);
        load();
        return () => {
            // Ignore the answer to a request of a closed page
            lastRequest.current += 1;
        };
    }, [load]);

    return (
        <div className='cvat-statistics'>
            {error && (
                <Alert
                    type='error'
                    showIcon
                    className='cvat-statistics-error'
                    message='Could not load the statistics'
                    description={error}
                    action={<Button size='small' onClick={load}>Try again</Button>}
                />
            )}
            {!statistics && fetching && (
                <div className='cvat-statistics-loading'><Spin size='large' /></div>
            )}
            {statistics && (
                <>
                    <div className='cvat-statistics-toolbar'>
                        <span className='cvat-statistics-secondary'>
                            A track counts as one object.
                            {statistics.scope !== 'job' &&
                                ' Ground truth jobs and consensus replicas are left out.'}
                            {` Calculated at ${dayjs(statistics.computed_at).format('YYYY-MM-DD HH:mm:ss')}.`}
                        </span>
                        <Button
                            size='small'
                            className='cvat-statistics-refresh'
                            icon={<ReloadOutlined />}
                            loading={fetching}
                            onClick={load}
                        >
                            Refresh
                        </Button>
                    </div>
                    <StatisticsView statistics={statistics} onLabelClick={onLabelClick} />
                </>
            )}
        </div>
    );
}
