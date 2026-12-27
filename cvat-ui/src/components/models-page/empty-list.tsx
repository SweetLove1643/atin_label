// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import Button from 'antd/lib/button';
import Text from 'antd/lib/typography/Text';
import { Row, Col } from 'antd/lib/grid';
import Empty from 'antd/lib/empty';
import { PlusOutlined } from '@ant-design/icons';

interface Props {
    notFound?: boolean;
    isAdmin?: boolean;
    hubAvailable?: boolean;
    onAddModel?: () => void;
}

export default function EmptyListComponent(props: Readonly<Props>): JSX.Element {
    const {
        notFound = false,
        isAdmin = false,
        hubAvailable = true,
        onAddModel,
    } = props;

    return (
        <div className='cvat-empty-models-list'>
            <Empty
                image={notFound ? Empty.PRESENTED_IMAGE_SIMPLE : Empty.PRESENTED_IMAGE_DEFAULT}
                description={(
                    notFound ? <Text strong>No models match your filters</Text> : (
                        <div>
                            <Row justify='center' align='middle'>
                                <Col>
                                    <Text strong>No models registered yet</Text>
                                </Col>
                            </Row>
                            <Row justify='center' align='middle'>
                                <Col>
                                    <Text type='secondary'>
                                        {isAdmin ?
                                            'Upload model weights (.pt, .onnx, .pth) to start auto-labeling.' :
                                            'Ask an administrator to upload and register a model.'}
                                    </Text>
                                </Col>
                            </Row>
                        </div>
                    )
                )}
            >
                {!notFound && isAdmin && onAddModel && (
                    <Button
                        type='primary'
                        icon={<PlusOutlined />}
                        disabled={!hubAvailable}
                        onClick={onAddModel}
                    >
                        Add model
                    </Button>
                )}
            </Empty>
        </div>
    );
}
