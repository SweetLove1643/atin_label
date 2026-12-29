// Copyright (C) 2020-2022 Intel Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { Row, Col } from 'antd/lib/grid';
import Checkbox, { CheckboxChangeEvent } from 'antd/lib/checkbox';
import InputNumber from 'antd/lib/input-number';
import Text from 'antd/lib/typography/Text';

import { clamp } from 'utils/math';
import { usePlugins } from 'utils/hooks';

interface Props {
    autoSave: boolean;
    autoSaveInterval: number;
    lowConfidenceThreshold: number;
    showObjectsTextAlways: boolean;
    textFontSize: number;
    controlPointsSize: number;
    resetZoom: boolean;
    smoothImage: boolean;
    onSwitchAutoSave(enabled: boolean): void;
    onChangeAutoSaveInterval(interval: number): void;
    onChangeLowConfidenceThreshold(threshold: number): void;
    onSwitchShowingObjectsTextAlways(enabled: boolean): void;
    onChangeTextFontSize(fontSize: number): void;
    onChangeControlPointsSize(pointsSize: number): void;
    onSwitchResetZoom(enabled: boolean): void;
    onSwitchSmoothImage(enabled: boolean): void;
}

function GeneralSettingsComponent(props: Props): JSX.Element {
    const {
        autoSave,
        autoSaveInterval,
        lowConfidenceThreshold,
        showObjectsTextAlways,
        textFontSize,
        controlPointsSize,
        resetZoom,
        smoothImage,
        onSwitchAutoSave,
        onChangeAutoSaveInterval,
        onChangeLowConfidenceThreshold,
        onSwitchShowingObjectsTextAlways,
        onChangeTextFontSize,
        onChangeControlPointsSize,
        onSwitchResetZoom,
        onSwitchSmoothImage,
    } = props;

    const plugins = usePlugins((state) => state.plugins.components.settings.player, props);
    const minAutoSaveInterval = 1;
    const maxAutoSaveInterval = 60;
    const minControlPointsSize = 2;
    const maxControlPointsSize = 10;

    return (
        <div className='cvat-general-settings'>
            <Row className='cvat-player-setting'>
                <Col span={24}>
                    <Checkbox
                        className='cvat-text-color cvat-workspace-settings-auto-save'
                        checked={autoSave}
                        onChange={(event: CheckboxChangeEvent): void => {
                            onSwitchAutoSave(event.target.checked);
                        }}
                    >
                        Enable auto save
                    </Checkbox>
                </Col>
                <Col className='cvat-workspace-settings-auto-save-interval'>
                    <Text type='secondary'> Auto save every </Text>
                    <InputNumber
                        size='small'
                        min={minAutoSaveInterval}
                        max={maxAutoSaveInterval}
                        step={1}
                        value={Math.round(autoSaveInterval / (60 * 1000))}
                        onChange={(value: number | undefined | string): void => {
                            if (typeof value !== 'undefined') {
                                onChangeAutoSaveInterval(
                                    Math.floor(clamp(+value, minAutoSaveInterval, maxAutoSaveInterval)) * 60 * 1000,
                                );
                            }
                        }}
                    />
                    <Text type='secondary'> minutes </Text>
                </Col>
            </Row>
            <Row className='cvat-player-setting cvat-workspace-settings-low-confidence-threshold'>
                <Col>
                    <Text className='cvat-text-color'> Low confidence threshold </Text>
                    <InputNumber
                        min={0}
                        max={1}
                        step={0.05}
                        value={lowConfidenceThreshold}
                        onChange={(value: number | null): void => {
                            if (typeof value === 'number') {
                                onChangeLowConfidenceThreshold(clamp(value, 0, 1));
                            }
                        }}
                    />
                </Col>
                <Col span={24}>
                    <Text type='secondary'>
                        Objects with a score below this value are counted and navigated as low confidence
                    </Text>
                </Col>
            </Row>
            <Row className='cvat-workspace-settings-show-text-always cvat-player-setting'>
                <Col span={24}>
                    <Checkbox
                        className='cvat-text-color'
                        checked={showObjectsTextAlways}
                        onChange={(event: CheckboxChangeEvent): void => {
                            onSwitchShowingObjectsTextAlways(event.target.checked);
                        }}
                    >
                        Always show object details
                    </Checkbox>
                </Col>
                <Col span={24}>
                    <Text type='secondary'>
                        Show text for an object on the canvas not only when the object is activated
                    </Text>
                </Col>
            </Row>
            <Row className='cvat-workspace-settings-text-settings cvat-player-setting'>
                <Col>
                    <Text className='cvat-text-color'> Font size of a text </Text>
                    <InputNumber
                        className='cvat-workspace-settings-text-size'
                        onChange={(value: number | null): void => {
                            if (typeof value === 'number') {
                                onChangeTextFontSize(value);
                            }
                        }}
                        min={8}
                        max={20}
                        value={textFontSize}
                    />
                </Col>
            </Row>
            <Row className='cvat-workspace-settings-control-points-size cvat-player-setting'>
                <Col>
                    <Text className='cvat-text-color'> Control points size </Text>
                    <InputNumber
                        min={minControlPointsSize}
                        max={maxControlPointsSize}
                        value={controlPointsSize}
                        onChange={(value: number | undefined | string): void => {
                            if (typeof value !== 'undefined') {
                                onChangeControlPointsSize(
                                    Math.floor(clamp(+value, minControlPointsSize, maxControlPointsSize)),
                                );
                            }
                        }}
                    />
                </Col>
            </Row>
            <Row className='cvat-player-settings-reset-zoom cvat-player-setting'>
                <Col span={24}>
                    <Checkbox
                        className='cvat-text-color'
                        checked={resetZoom}
                        onChange={(event: CheckboxChangeEvent): void => {
                            onSwitchResetZoom(event.target.checked);
                        }}
                    >
                        Reset zoom
                    </Checkbox>
                </Col>
                <Col span={24}>
                    <Text type='secondary'>Fit image after changing frame</Text>
                </Col>
            </Row>
            <Row className='cvat-player-settings-smooth-image cvat-player-setting'>
                <Col span={24}>
                    <Checkbox
                        className='cvat-text-color'
                        checked={smoothImage}
                        onChange={(event: CheckboxChangeEvent): void => {
                            onSwitchSmoothImage(event.target.checked);
                        }}
                    >
                        Smooth image
                    </Checkbox>
                </Col>
                <Col span={24}>
                    <Text type='secondary'>Smooth image when zoom-in it</Text>
                </Col>
            </Row>
            {plugins
                .sort((item1, item2) => item1.weight - item2.weight)
                .map(({ component: Component }, index: number) => <Component key={index} targetProps={props} />)}
        </div>
    );
}

export default React.memo(GeneralSettingsComponent);
