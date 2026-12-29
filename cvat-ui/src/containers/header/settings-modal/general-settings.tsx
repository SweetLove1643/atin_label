// Copyright (C) 2020-2022 Intel Corporation
//
// SPDX-License-Identifier: MIT

import { connect } from 'react-redux';

import GeneralSettingsComponent from 'components/header/settings-modal/general-settings';
import {
    switchAutoSave,
    changeAutoSaveInterval,
    changeLowConfidenceThreshold,
    switchShowingObjectsTextAlways,
    switchTextFontSize,
    switchControlPointsSize,
    switchResetZoom,
    switchSmoothImage,
} from 'actions/settings-actions';
import { CombinedState } from 'reducers';

interface StateToProps {
    autoSave: boolean;
    autoSaveInterval: number;
    lowConfidenceThreshold: number;
    showObjectsTextAlways: boolean;
    textFontSize: number;
    controlPointsSize: number;
    resetZoom: boolean;
    smoothImage: boolean;
}

interface DispatchToProps {
    onSwitchAutoSave(enabled: boolean): void;
    onChangeAutoSaveInterval(interval: number): void;
    onChangeLowConfidenceThreshold(threshold: number): void;
    onSwitchShowingObjectsTextAlways(enabled: boolean): void;
    onChangeTextFontSize(fontSize: number): void;
    onChangeControlPointsSize(pointsSize: number): void;
    onSwitchResetZoom(enabled: boolean): void;
    onSwitchSmoothImage(enabled: boolean): void;
}

function mapStateToProps(state: CombinedState): StateToProps {
    const { settings: { workspace, player } } = state;

    return {
        autoSave: workspace.autoSave,
        autoSaveInterval: workspace.autoSaveInterval,
        lowConfidenceThreshold: workspace.lowConfidenceThreshold,
        showObjectsTextAlways: workspace.showObjectsTextAlways,
        textFontSize: workspace.textFontSize,
        controlPointsSize: workspace.controlPointsSize,
        resetZoom: player.resetZoom,
        smoothImage: player.smoothImage,
    };
}

function mapDispatchToProps(dispatch: any): DispatchToProps {
    return {
        onSwitchAutoSave(enabled: boolean): void {
            dispatch(switchAutoSave(enabled));
        },
        onChangeAutoSaveInterval(interval: number): void {
            dispatch(changeAutoSaveInterval(interval));
        },
        onChangeLowConfidenceThreshold(threshold: number): void {
            dispatch(changeLowConfidenceThreshold(threshold));
        },
        onSwitchShowingObjectsTextAlways(enabled: boolean): void {
            dispatch(switchShowingObjectsTextAlways(enabled));
        },
        onChangeTextFontSize(fontSize: number): void {
            dispatch(switchTextFontSize(fontSize));
        },
        onChangeControlPointsSize(pointsSize: number): void {
            dispatch(switchControlPointsSize(pointsSize));
        },
        onSwitchResetZoom(enabled: boolean): void {
            dispatch(switchResetZoom(enabled));
        },
        onSwitchSmoothImage(enabled: boolean): void {
            dispatch(switchSmoothImage(enabled));
        },
    };
}

export default connect(mapStateToProps, mapDispatchToProps)(GeneralSettingsComponent);
