// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { Suspense } from 'react';
import Button from 'antd/lib/button';
import Result from 'antd/lib/result';

import CVATLoadingSpinner from 'components/common/loading-spinner';
import { ChunkLoadError } from 'utils/load-chunk';

interface Props {
    // when the key changes, the boundary tries to render children again
    resetKey?: string;
    children: React.ReactNode;
}

interface State {
    error: Error | null;
}

export default class LazyBoundary extends React.PureComponent<Props, State> {
    public constructor(props: Props) {
        super(props);
        this.state = { error: null };
    }

    static getDerivedStateFromError(error: Error): State {
        return { error };
    }

    public componentDidUpdate(prevProps: Props): void {
        const { resetKey } = this.props;
        const { error } = this.state;
        if (error && prevProps.resetKey !== resetKey) {
            // eslint-disable-next-line react/no-did-update-set-state
            this.setState({ error: null });
        }
    }

    public render(): React.ReactNode {
        const { children } = this.props;
        const { error } = this.state;

        if (error instanceof ChunkLoadError) {
            return (
                <Result
                    className='cvat-chunk-load-error'
                    status='warning'
                    title='Could not load this page'
                    subTitle='The application may have been updated, or the network is unavailable. Reload the page to continue.'
                    extra={(
                        <Button type='primary' onClick={() => window.location.reload()}>
                            Reload the page
                        </Button>
                    )}
                />
            );
        }

        if (error) {
            // not our case, let the parent boundary handle it
            throw error;
        }

        return (
            <Suspense fallback={<CVATLoadingSpinner size='large' />}>
                {children}
            </Suspense>
        );
    }
}
