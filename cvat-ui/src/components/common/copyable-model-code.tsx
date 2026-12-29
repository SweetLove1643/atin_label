// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import Text from 'antd/lib/typography/Text';

interface Props {
    code: string;
}

function CopyableModelCode({ code }: Readonly<Props>): JSX.Element {
    return (
        // a click on the code or its button must not open the model card
        // eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions
        <span className='cvat-model-code' onClick={(event) => event.stopPropagation()}>
            <Text code copyable={{ text: code, tooltips: ['Copy model code', 'Copied'] }}>{code}</Text>
        </span>
    );
}

export default React.memo(CopyableModelCode);
