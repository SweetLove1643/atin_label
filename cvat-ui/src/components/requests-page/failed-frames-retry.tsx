// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useEffect, useState } from 'react';
import { useDispatch } from 'react-redux';
import Button from 'antd/lib/button';
import Text from 'antd/lib/typography/Text';
import notification from 'antd/lib/notification';

import { retryAutolabelRequestAsync } from 'actions/requests-async-actions';
import { getCore, Request } from 'cvat-core-wrapper';
import { useIsMounted } from 'utils/hooks';

const core = getCore();

interface Props {
    request: Request;
}

// Requests do not tell the number of failed frames, it is read once when a run is over
function FailedFramesRetry(props: Readonly<Props>): JSX.Element | null {
    const { request } = props;
    const dispatch = useDispatch();
    const isMounted = useIsMounted();
    const [failedCount, setFailedCount] = useState<number>(0);
    const [fetching, setFetching] = useState<boolean>(false);

    useEffect(() => {
        let actual = true;
        setFailedCount(0);
        core.lambda.status(request.id).then((functionRequest) => {
            if (actual) {
                setFailedCount(functionRequest.failed_frames_count ?? 0);
            }
        }).catch(() => {
            // Expired, or the user may not change the annotations any more: nothing to offer
        });
        return () => {
            actual = false;
        };
    }, [request.id, request.finishedDate]);

    if (!failedCount) {
        return null;
    }

    return (
        <div className='cvat-request-failed-frames'>
            <Text type='danger'>{`${failedCount} failed ${failedCount === 1 ? 'frame' : 'frames'}`}</Text>
            <Button
                className='cvat-request-retry-failed-frames-button'
                type='link'
                size='small'
                loading={fetching}
                onClick={async (event) => {
                    event.stopPropagation();
                    setFetching(true);
                    try {
                        await dispatch(retryAutolabelRequestAsync(request));
                    } catch (error: unknown) {
                        notification.error({
                            message: 'Could not retry the failed frames',
                            description: error instanceof Error ? error.message : String(error),
                        });
                    } finally {
                        if (isMounted()) {
                            setFetching(false);
                        }
                    }
                }}
            >
                Retry
            </Button>
        </div>
    );
}

export default React.memo(FailedFramesRetry);
