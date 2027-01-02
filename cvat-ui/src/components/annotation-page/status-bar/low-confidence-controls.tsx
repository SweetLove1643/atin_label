// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useRef } from 'react';
import { useDispatch, useSelector, useStore } from 'react-redux';
import { CheckOutlined, DeleteOutlined, StepForwardOutlined } from '@ant-design/icons';
import Button from 'antd/lib/button';
import message from 'antd/lib/message';

import {
    activateObject, removeObject, removeObjectAsync, searchReviewFrameAsync, updateAnnotationsAsync,
} from 'actions/annotation-actions';
import { registerComponentShortcuts } from 'actions/shortcuts-actions';
import CVATTooltip from 'components/common/cvat-tooltip';
import { ObjectState } from 'cvat-core-wrapper';
import { CombinedState, NavigationType } from 'reducers';
import { isAbleToChangeFrame } from 'utils/annotation';
import { subKeyMap } from 'utils/component-subkeymap';
import { ShortcutScope } from 'utils/enums';
import { isLowConfidence } from 'utils/low-confidence';
import GlobalHotKeys from 'utils/mousetrap-react';
import { shallowEqual, ThunkDispatch } from 'utils/redux';

const componentShortcuts = {
    NEXT_LOW_CONFIDENCE_OBJECT: {
        name: 'Next low-confidence object',
        description: 'Activate the next object with a score below the threshold, on this or on one of the next frames',
        sequences: ['w'],
        scope: ShortcutScope.ANNOTATION_PAGE,
    },
    KEEP_LOW_CONFIDENCE_OBJECT: {
        name: 'Keep low-confidence object',
        description: 'Accept the active low-confidence object and go to the next one',
        sequences: ['y'],
        scope: ShortcutScope.ANNOTATION_PAGE,
    },
    DELETE_LOW_CONFIDENCE_OBJECT: {
        name: 'Delete low-confidence object',
        description: 'Delete the active low-confidence object and go to the next one',
        sequences: ['u'],
        scope: ShortcutScope.ANNOTATION_PAGE,
    },
};

registerComponentShortcuts(componentShortcuts);

function LowConfidenceControls(): JSX.Element {
    const dispatch = useDispatch<ThunkDispatch>();
    const store = useStore<CombinedState>();
    const busy = useRef(false);
    const { keyMap, normalizedKeyMap } = useSelector((state: CombinedState) => ({
        keyMap: state.shortcuts.keyMap,
        normalizedKeyMap: state.shortcuts.normalizedKeyMap,
    }), shallowEqual);

    const getCandidates = (): ObjectState[] => {
        const { annotation: { annotations }, settings } = store.getState();
        return annotations.states.filter((state: ObjectState) => (
            !state.hidden &&
            isLowConfidence(state, settings.workspace.lowConfidenceThreshold)
        ));
    };

    const getActive = (): ObjectState | null => {
        const { activatedStateID } = store.getState().annotation.annotations;
        return getCandidates().find((state) => state.clientID === activatedStateID) ?? null;
    };

    // position is an index in the list of low-confidence objects of the current frame
    const activateFrom = async (position: number): Promise<void> => {
        const candidate = getCandidates()[position];
        if (candidate) {
            dispatch(activateObject(candidate.clientID as number, null, null));
            return;
        }

        const { job: { instance: job }, player: { frame: { number: frame } } } = store.getState().annotation;
        if (!job || !isAbleToChangeFrame()) {
            return;
        }

        const found = frame < job.stopFrame &&
            await dispatch(searchReviewFrameAsync(NavigationType.LOW_CONFIDENCE, frame + 1, job.stopFrame));
        if (!found) {
            message.info('No more low-confidence objects');
            return;
        }

        const [first] = getCandidates();
        if (first && store.getState().annotation.player.frame.number !== frame) {
            dispatch(activateObject(first.clientID as number, null, null));
        }
    };

    const run = (action: () => Promise<void>) => async (event?: KeyboardEvent): Promise<void> => {
        event?.preventDefault();
        // a held key must not start the action again before the previous one is finished
        if (busy.current || store.getState().annotation.player.frame.fetching) {
            return;
        }

        busy.current = true;
        try {
            await action();
        } finally {
            busy.current = false;
        }
    };

    const next = run(async () => {
        const active = getActive();
        await activateFrom(active ? getCandidates().findIndex((state) => state.clientID === active.clientID) + 1 : 0);
    });

    const keep = run(async () => {
        const active = getActive();
        if (!active) {
            message.info('Activate a low-confidence object first');
            return;
        }

        if (active.lock) {
            message.info('Unlock the object first');
            return;
        }

        const position = getCandidates().findIndex((state) => state.clientID === active.clientID);
        // Any change makes the source semi-auto, so the decision is saved with the object,
        // can be undone and the object is not replaced when auto annotation runs again
        active.zOrder = active.zOrder; // eslint-disable-line no-self-assign
        await dispatch(updateAnnotationsAsync([active]));
        await activateFrom(position);
    });

    const remove = run(async () => {
        const active = getActive();
        if (!active) {
            message.info('Activate a low-confidence object first');
            return;
        }

        if (active.lock) {
            // opens the usual confirmation for locked objects
            dispatch(removeObject(active, false));
            return;
        }

        const position = getCandidates().findIndex((state) => state.clientID === active.clientID);
        await dispatch(removeObjectAsync(active, false));
        await activateFrom(position);
    });

    const handlers: Partial<Record<keyof typeof componentShortcuts, (event?: KeyboardEvent) => void>> = {
        NEXT_LOW_CONFIDENCE_OBJECT: next,
        KEEP_LOW_CONFIDENCE_OBJECT: keep,
        DELETE_LOW_CONFIDENCE_OBJECT: remove,
    };

    return (
        <span className='cvat-low-confidence-controls'>
            <GlobalHotKeys keyMap={subKeyMap(componentShortcuts, keyMap)} handlers={handlers} />
            <CVATTooltip title={`Next low-confidence object ${normalizedKeyMap.NEXT_LOW_CONFIDENCE_OBJECT}`}>
                <Button
                    className='cvat-low-confidence-next-button'
                    aria-label='Next low-confidence object'
                    type='text'
                    size='small'
                    icon={<StepForwardOutlined />}
                    onClick={() => next()}
                />
            </CVATTooltip>
            <CVATTooltip title={`Keep and go to the next one ${normalizedKeyMap.KEEP_LOW_CONFIDENCE_OBJECT}`}>
                <Button
                    className='cvat-low-confidence-keep-button'
                    aria-label='Keep low-confidence object'
                    type='text'
                    size='small'
                    icon={<CheckOutlined />}
                    onClick={() => keep()}
                />
            </CVATTooltip>
            <CVATTooltip title={`Delete and go to the next one ${normalizedKeyMap.DELETE_LOW_CONFIDENCE_OBJECT}`}>
                <Button
                    className='cvat-low-confidence-delete-button'
                    aria-label='Delete low-confidence object'
                    type='text'
                    size='small'
                    icon={<DeleteOutlined />}
                    onClick={() => remove()}
                />
            </CVATTooltip>
        </span>
    );
}

export default React.memo(LowConfidenceControls);
