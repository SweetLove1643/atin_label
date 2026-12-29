// Copyright (C) 2021-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import ReactDOM from 'react-dom';

import ObjectItemElementComponent from 'components/annotation-page/standard-workspace/objects-side-bar/object-item-element';
import ObjectItemContainer from 'containers/annotation-page/standard-workspace/objects-side-bar/object-item';
import SelectionContextMenu from './selection-context-menu';

interface Props {
    contextMenuParentID: number | null;
    contextMenuClientID: number | null;
    selection: boolean;
    objectStates: any[];
    visible: boolean;
    left: number;
    top: number;
}

export default function CanvasContextMenu(props: Props): JSX.Element | null {
    const {
        contextMenuClientID,
        selection,
        contextMenuParentID,
        objectStates,
        visible,
        left,
        top,
    } = props;

    if (!visible) {
        return null;
    }

    if (selection) {
        return ReactDOM.createPortal(
            <div
                className='cvat-canvas-context-menu cvat-canvas-selection-context-menu'
                style={{ top, left }}
            >
                <SelectionContextMenu />
            </div>,
            window.document.body,
        );
    }

    if (contextMenuClientID === null) {
        return null;
    }

    if (Number.isInteger(contextMenuParentID)) {
        return ReactDOM.createPortal(
            <div className='cvat-canvas-context-menu' style={{ top, left }}>
                <ObjectItemElementComponent
                    key={contextMenuClientID}
                    clientID={contextMenuClientID}
                    parentID={contextMenuParentID as number}
                />
            </div>,
            window.document.body,
        );
    }

    return ReactDOM.createPortal(
        <div className='cvat-canvas-context-menu' style={{ top, left }}>
            <ObjectItemContainer
                key={contextMenuClientID}
                clientID={contextMenuClientID}
                objectStates={objectStates}
            />
        </div>,
        window.document.body,
    );
}
