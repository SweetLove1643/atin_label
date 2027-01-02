// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useEffect } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { Row } from 'antd/lib/grid';
import Button from 'antd/lib/button';
import Modal from 'antd/lib/modal';
import Spin from 'antd/lib/spin';
import Text from 'antd/lib/typography/Text';

import { getAboutAsync } from 'actions/about-actions';
import branding from 'branding';
import { CombinedState } from 'reducers';
import { usePlugins } from 'utils/hooks';

interface AboutModalProps {
    open: boolean;
    onClose: () => void;
    pluginTargetProps: Record<string, unknown>;
}

function AboutModal({ open, onClose, pluginTargetProps }: Readonly<AboutModalProps>): JSX.Element {
    const dispatch = useDispatch();
    const about = useSelector((state: CombinedState) => state.about);
    const aboutPlugins = usePlugins(
        (state: CombinedState) => state.plugins.components.about.links.items,
        pluginTargetProps,
    );

    useEffect(() => {
        if (open && !about.initialized && !about.fetching) {
            dispatch(getAboutAsync());
        }
    }, [open, about.initialized, about.fetching, dispatch]);

    const aboutLinks = aboutPlugins
        .map(({ component: Component, weight }, index: number) => (
            [<Component key={index} targetProps={pluginTargetProps} />, weight] as [JSX.Element, number]
        ));

    return (
        <Modal
            title={branding.name}
            open={open}
            onCancel={onClose}
            width={720}
            footer={(
                <Button type='primary' onClick={onClose} style={{ width: '100px' }}>
                    OK
                </Button>
            )}
        >
            <div>
                <p>{branding.description}</p>
                <p>
                    <Text strong>Server version: </Text>
                    {about.fetching || !about.initialized ? (
                        <Spin size='small' />
                    ) : (
                        <Text type='secondary'>{about.server?.version || 'Unavailable'}</Text>
                    )}
                </p>
                <p>
                    <Text strong>UI version: </Text>
                    <Text type='secondary'>{about.packageVersion.ui}</Text>
                </p>
                <p>
                    <Text strong>License: </Text>
                    <Text type='secondary'>{branding.license}</Text>
                </p>
                <p>
                    <Text strong>Source code: </Text>
                    <a
                        className='cvat-about-source-code-link'
                        href={branding.sourceURL}
                        target='_blank'
                        rel='noopener noreferrer'
                    >
                        {branding.sourceURL}
                    </a>
                </p>
                <p>
                    <Text strong>{branding.basedOn}</Text>
                    <br />
                    {branding.copyrightHolders.map((holder) => (
                        <React.Fragment key={holder}>
                            <Text type='secondary'>{holder}</Text>
                            <br />
                        </React.Fragment>
                    ))}
                </p>
                <Row justify='space-around'>
                    {aboutLinks.sort((item1, item2) => item1[1] - item2[1]).map((item) => item[0])}
                </Row>
            </div>
        </Modal>
    );
}

export default React.memo(AboutModal);
