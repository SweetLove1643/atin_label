// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { Suspense } from 'react';
import Spin from 'antd/lib/spin';

import type { Job, Project, Task } from 'cvat-core-wrapper';

const ServerStatistics = React.lazy(() => import('./server-statistics'));

interface Props {
    instance: Project | Task | Job;
    onLabelClick?: (labelName: string) => void;
}

export default function LazyStatistics(props: Readonly<Props>): JSX.Element {
    return (
        <Suspense fallback={<Spin className='cvat-spinner' />}>
            <ServerStatistics {...props} />
        </Suspense>
    );
}
