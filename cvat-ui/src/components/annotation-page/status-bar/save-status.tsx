// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, {
    useCallback, useEffect, useRef, useState,
} from 'react';
import { useSelector } from 'react-redux';
import {
    CheckCircleOutlined, CloseCircleOutlined, EditOutlined, LoadingOutlined,
} from '@ant-design/icons';

import { CombinedState } from 'reducers';
import { shallowEqual } from 'utils/redux';
import { jobHasUnsavedChanges } from 'utils/annotation';

const CHECK_DELAY = 500;

function SaveStatus(): JSX.Element {
    const {
        job, meta, states, undoLength, redoLength, frame, uploading, failed,
    } = useSelector((state: CombinedState) => ({
        job: state.annotation.job.instance,
        meta: state.annotation.job.meta,
        states: state.annotation.annotations.states,
        undoLength: state.annotation.annotations.history.undo.length,
        redoLength: state.annotation.annotations.history.redo.length,
        frame: state.annotation.player.frame.number,
        uploading: state.annotation.annotations.saving.uploading,
        failed: state.annotation.annotations.saving.failed,
    }), shallowEqual);

    const [unsaved, setUnsaved] = useState(false);
    const timer = useRef<number | undefined>(undefined);
    const checked = useRef({ frame, undoLength, redoLength });

    // the check serializes all annotations of the job, so do it once after a series of changes
    const scheduleCheck = useCallback(() => {
        window.clearTimeout(timer.current);
        timer.current = window.setTimeout(() => {
            if (job) {
                setUnsaved(jobHasUnsavedChanges(job));
            }
        }, CHECK_DELAY);
    }, [job]);

    useEffect(() => {
        const previous = checked.current;
        checked.current = { frame, undoLength, redoLength };
        const onlyFrameChanged = previous.frame !== frame &&
            previous.undoLength === undoLength && previous.redoLength === redoLength;
        if (!onlyFrameChanged) {
            scheduleCheck();
        }
    }, [states, frame, undoLength, redoLength]);

    useEffect(() => {
        if (!uploading) {
            // show the actual state at once, without "Saved" for changes made while saving
            window.clearTimeout(timer.current);
            if (job) {
                setUnsaved(jobHasUnsavedChanges(job));
            }
        }
    }, [job, meta, uploading]);

    useEffect(() => () => window.clearTimeout(timer.current), []);

    let [status, text, icon] = ['saved', 'Saved', <CheckCircleOutlined key='icon' />];
    if (uploading) {
        [status, text, icon] = ['saving', 'Saving', <LoadingOutlined key='icon' />];
    } else if (failed) {
        [status, text, icon] = ['failed', 'Save failed', <CloseCircleOutlined key='icon' />];
    } else if (unsaved) {
        [status, text, icon] = ['unsaved', 'Unsaved changes', <EditOutlined key='icon' />];
    }

    return (
        <span className={`cvat-save-status cvat-save-status-${status}`} role='status'>
            {icon}
            {text}
        </span>
    );
}

export default React.memo(SaveStatus);
