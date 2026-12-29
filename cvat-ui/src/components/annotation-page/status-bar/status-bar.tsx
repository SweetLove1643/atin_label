// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, { useEffect, useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import Select from 'antd/lib/select';

import { setNavigationType } from 'actions/annotation-actions';
import CVATTooltip from 'components/common/cvat-tooltip';
import { Canvas } from 'cvat-canvas-wrapper';
import { ObjectState, Source } from 'cvat-core-wrapper';
import { CombinedState, NavigationType, Workspace } from 'reducers';
import { isLowConfidence } from 'utils/low-confidence';
import { shallowEqual } from 'utils/redux';
import LowConfidenceControls from './low-confidence-controls';
import SaveStatus from './save-status';

const FRAME_FILTERS = [
    { value: NavigationType.REGULAR, label: 'All frames' },
    { value: NavigationType.EMPTY, label: 'No labels' },
    { value: NavigationType.LOW_CONFIDENCE, label: 'Low confidence' },
    { value: NavigationType.ISSUES, label: 'Has issues' },
    { value: NavigationType.FILTERED, label: 'Matches filters' },
    { value: NavigationType.CHAPTER, label: 'Chapters' },
];

const ZOOM_EVENTS = ['canvas.zoom', 'canvas.fit', 'canvas.setup', 'canvas.reshape'];

function Zoom(): JSX.Element | null {
    const canvas = useSelector((state: CombinedState) => state.annotation.canvas.instance);
    const [scale, setScale] = useState<number | null>(null);

    useEffect(() => {
        if (!(canvas instanceof Canvas)) {
            setScale(null);
            return undefined;
        }

        const element = canvas.html();
        const update = (): void => setScale(canvas.geometry.scale);
        update();
        ZOOM_EVENTS.forEach((event) => element.addEventListener(event, update));
        return () => ZOOM_EVENTS.forEach((event) => element.removeEventListener(event, update));
    }, [canvas]);

    return scale ? (
        <span className='cvat-status-bar-zoom'>{`Zoom ${Math.round(scale * 100)}%`}</span>
    ) : null;
}

function StatusBar(): JSX.Element {
    const dispatch = useDispatch();
    const {
        frame, startFrame, stopFrame, states, keptStatesID, threshold, navigationType, workspace,
    } = useSelector((state: CombinedState) => ({
        frame: state.annotation.player.frame.number,
        startFrame: state.annotation.job.instance?.startFrame ?? 0,
        stopFrame: state.annotation.job.instance?.stopFrame ?? 0,
        states: state.annotation.annotations.states as ObjectState[],
        keptStatesID: state.annotation.annotations.keptStatesID,
        threshold: state.settings.workspace.lowConfidenceThreshold,
        navigationType: state.annotation.player.navigationType,
        workspace: state.annotation.workspace,
    }), shallowEqual);

    const objects = states.filter((state) => !state.isGroundTruth);
    const autoCount = objects.filter((state) => state.source === Source.AUTO).length;
    const lowCount = objects.filter((state) => isLowConfidence(state, threshold, keptStatesID)).length;

    return (
        <div className='cvat-annotation-status-bar'>
            <SaveStatus />
            <span className='cvat-status-bar-frame'>
                {`Frame ${frame - startFrame + 1} of ${stopFrame - startFrame + 1}`}
            </span>
            <span className='cvat-status-bar-objects'>{`Objects: ${objects.length}`}</span>
            <span className='cvat-status-bar-auto'>{`Auto: ${autoCount}`}</span>
            <CVATTooltip title='The threshold can be changed in the workspace settings'>
                <span className={`cvat-status-bar-low-confidence ${lowCount ? 'cvat-status-bar-warning' : ''}`}>
                    {`Low confidence (< ${threshold}): ${lowCount}`}
                </span>
            </CVATTooltip>
            {[Workspace.STANDARD, Workspace.STANDARD3D, Workspace.REVIEW].includes(workspace) && (
                <LowConfidenceControls />
            )}
            <span className='cvat-status-bar-spacer' />
            <Zoom />
            {/* single shape workspace controls the navigation itself */}
            {workspace !== Workspace.SINGLE_SHAPE && (
                <CVATTooltip title='Frames visited by the next and previous frame buttons' placement='topRight'>
                    <Select
                        className='cvat-status-bar-frame-filter'
                        aria-label='Frame filter'
                        size='small'
                        popupMatchSelectWidth={false}
                        value={navigationType}
                        options={FRAME_FILTERS}
                        onChange={(value: NavigationType) => {
                            dispatch(setNavigationType(value));
                            // return the keyboard to the shortcuts
                            (window.document.activeElement as HTMLElement | null)?.blur();
                        }}
                    />
                </CVATTooltip>
            )}
        </div>
    );
}

export default React.memo(StatusBar);
