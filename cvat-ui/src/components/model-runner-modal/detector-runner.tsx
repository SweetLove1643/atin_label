// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, {
    useCallback, useEffect, useMemo, useState,
} from 'react';
import { Row, Col } from 'antd/lib/grid';
import Select from 'antd/lib/select';
import Text from 'antd/lib/typography/Text';
import InputNumber from 'antd/lib/input-number';
import Button from 'antd/lib/button';
import Switch from 'antd/lib/switch';
import notification from 'antd/lib/notification';
import { QuestionCircleOutlined } from '@ant-design/icons';

import CVATTooltip from 'components/common/cvat-tooltip';
import { clamp } from 'utils/math';
import {
    MLModel,
    ModelKind,
    DimensionType,
    Label,
    LabelType,
    SerializedAutolabelPreset,
} from 'cvat-core-wrapper';
import { type Canvas } from 'cvat-canvas-wrapper';

import LabelsMapperComponent, {
    LabelInterface,
    FullMapping,
    ServerMapping,
} from './labels-mapper';
import ProjectPresetsBar from './project-presets-bar';
import RegionOfInterestInputComponent from './region-of-interest-input';
import ModelSelectorDropdownContent from './model-selector-dropdown-content';

export type RegionOfInterest = NonNullable<AnnotateTaskRequestBody['roi']> | null;

export type DetectorInitialSettings = Pick<
    SerializedAutolabelPreset, 'function_id' | 'threshold' | 'mapping' | 'conv_mask_to_poly'
>;

interface Props {
    withCleanup: boolean;
    models: MLModel[];
    labels: Label[];
    dimension: DimensionType;
    projectId?: number | null;
    frameWidth?: number;
    frameHeight?: number;
    canvasInstance?: Canvas;
    initialSettings?: DetectorInitialSettings | null; // read once, when the component is created
    onRegionOfInterestChange?: (regionOfInterest: RegionOfInterest) => void;
    // Several tasks at once: no region of interest and no button, the settings go to "onSettingsChange"
    embedded?: boolean;
    onSettingsChange?: (settings: RunnerSettings | null) => void;
    runInference?(model: MLModel, body: object): void;
}

export interface RunnerSettings {
    model: MLModel;
    body: object;
}

export interface AnnotateTaskRequestBody {
    type: 'annotate_task';
    mapping: ServerMapping;
    cleanup: boolean;
    conv_mask_to_poly: boolean;
    threshold?: number;
    only_unannotated?: boolean;
    roi?: [number, number, number, number];
}

function convertMappingToServer(mapping: FullMapping): ServerMapping {
    return mapping.reduce<ServerMapping>((acc, [modelLabel, taskLabel, attributesMapping, subMapping]) => (
        {
            ...acc,
            [modelLabel.name]: {
                name: taskLabel.name,
                attributes: attributesMapping.reduce<Record<string, string>>((attrAcc, val) => {
                    if (val[0]?.name && val[1]?.name) {
                        // eslint-disable-next-line no-param-reassign
                        attrAcc[val[0].name] = val[1].name;
                    }
                    return attrAcc;
                }, {}),
                ...(subMapping.length ? { sublabels: convertMappingToServer(subMapping) } : {}),
            },
        }
    ), {});
}

function DetectorRunner(props: Props): JSX.Element {
    const {
        models, withCleanup, labels, dimension, projectId, runInference,
        frameWidth, frameHeight, canvasInstance, onRegionOfInterestChange, initialSettings, embedded, onSettingsChange,
    } = props;

    // Without a known model the default preset of the project is applied by ProjectPresetsBar.
    const [remembered] = useState(() => (
        initialSettings && models.some((_model) => _model.id === initialSettings.function_id) ? initialSettings : null
    ));

    const [modelID, setModelID] = useState<string | null>(remembered?.function_id ?? null);
    const [threshold, setThreshold] = useState<number>(0.5);
    const [distance, setDistance] = useState<number>(50);
    const [cleanup, setCleanup] = useState<boolean>(false);
    const [onlyUnannotated, setOnlyUnannotated] = useState<boolean>(false);
    const [mapping, setMapping] = useState<FullMapping>([]);
    const [convertMasksToPolygons, setConvertMasksToPolygons] = useState<boolean>(
        remembered?.conv_mask_to_poly ?? false,
    );
    const [detectorThreshold, setDetectorThreshold] = useState<number | null>(
        remembered?.threshold ?? null,
    );
    const [appliedPresetMapping, setAppliedPresetMapping] = useState<ServerMapping | null>(
        remembered?.mapping ?? null,
    );
    const [mappingResetNonce, setMappingResetNonce] = useState<number>(0);
    const [regionOfInterest, setRegionOfInterest] = useState<RegionOfInterest>(null);

    const model = models.find((_model): boolean => _model.id === modelID);
    const isDetector = model?.kind === ModelKind.DETECTOR;
    const isReId = model?.kind === ModelKind.REID;
    const showROI = !embedded && isDetector && dimension === DimensionType.DIMENSION_2D;
    const convertMasks2PolygonVisible = isDetector &&
        [LabelType.ANY, LabelType.MASK].includes(model.returnType);

    const buttonEnabled = model && (isReId || (isDetector && mapping.length));

    const taskLabels = useMemo<LabelInterface[]>(() => labels.map((label) => ({
        name: label.name,
        type: label.type,
        color: label.color,
        attributes: label.attributes.map((attr) => ({
            name: attr.name,
            input_type: attr.inputType,
            values: [...attr.values],
        })),
        sublabels: (label.structure?.sublabels || []).map((sublabel) => ({
            name: sublabel.name,
            type: sublabel.type,
            color: sublabel.color,
            attributes: sublabel.attributes.map((attr) => ({
                name: attr.name,
                input_type: attr.inputType,
                values: [...attr.values],
            })),
        })),
    })), [labels]);

    const modelLabels = useMemo<LabelInterface[]>(() => (model ? model.labels : []), [model]);

    useEffect(() => {
        if (model && !model.labels.length && model.kind !== ModelKind.REID) {
            notification.warning({ message: 'This model does not have specified labels' });
        }
    }, [model]);

    useEffect(() => {
        if (!showROI) {
            setRegionOfInterest(null);
        }
    }, [showROI]);

    useEffect(() => {
        if (onRegionOfInterestChange) {
            onRegionOfInterestChange(regionOfInterest);
        }
    }, [regionOfInterest]);

    const serverMapping = useMemo(() => convertMappingToServer(mapping), [mapping]);

    const handleApplyPreset = useCallback((preset: SerializedAutolabelPreset) => {
        setModelID(preset.function_id);
        setDetectorThreshold(preset.threshold);
        setConvertMasksToPolygons(Boolean(preset.conv_mask_to_poly));
        if (withCleanup) {
            setCleanup(Boolean(preset.cleanup));
            if (preset.cleanup) {
                setOnlyUnannotated(false);
            }
        }
        setAppliedPresetMapping(preset.mapping || null);
        setMappingResetNonce((prev) => prev + 1);
    }, [withCleanup]);

    const settings = useMemo<RunnerSettings | null>(() => {
        if (!model || !buttonEnabled) {
            return null;
        }

        if (model.kind === ModelKind.DETECTOR) {
            const body: AnnotateTaskRequestBody = {
                type: 'annotate_task',
                mapping: serverMapping,
                cleanup,
                conv_mask_to_poly: convertMasksToPolygons,
                ...(detectorThreshold !== null ? { threshold: detectorThreshold } : {}),
                ...(withCleanup && onlyUnannotated ? { only_unannotated: true } : {}),
                ...(regionOfInterest ? { roi: regionOfInterest } : {}),
            };
            return { model, body };
        }

        return { model, body: { threshold, max_distance: distance } };
    }, [
        model, buttonEnabled, serverMapping, cleanup, convertMasksToPolygons, detectorThreshold,
        withCleanup, onlyUnannotated, regionOfInterest, threshold, distance,
    ]);

    useEffect(() => {
        onSettingsChange?.(settings);
    }, [settings]);

    return (
        <div className='cvat-run-model-content'>
            {typeof projectId === 'number' && projectId > 0 && (
                <ProjectPresetsBar
                    projectId={projectId}
                    models={models}
                    currentModelId={modelID}
                    currentThreshold={detectorThreshold}
                    currentMapping={serverMapping}
                    currentConvMaskToPoly={convertMasksToPolygons}
                    currentCleanup={cleanup}
                    onApplyPreset={handleApplyPreset}
                />
            )}
            <Row justify='start'>
                <Col>
                    <Text className='cvat-text-color'>Model</Text>
                </Col>
            </Row>
            <Row align='middle'>
                <Col span={24}>
                    <Select
                        dropdownRender={(menu) => <ModelSelectorDropdownContent>{menu}</ModelSelectorDropdownContent>}
                        placeholder={dimension === DimensionType.DIMENSION_2D ? 'Select a model' : 'No models available'}
                        disabled={dimension !== DimensionType.DIMENSION_2D}
                        value={modelID ?? undefined}
                        style={{ width: '100%' }}
                        onChange={(_modelID: string): void => {
                            setModelID(_modelID);
                            setAppliedPresetMapping(null);
                            setMappingResetNonce((prev) => prev + 1);
                        }}
                    >
                        {models.map(
                            (_model: MLModel): JSX.Element => (
                                <Select.Option value={_model.id} key={_model.id}>
                                    {_model.name}
                                </Select.Option>
                            ),
                        )}
                    </Select>
                </Col>
            </Row>
            {isDetector && (
                <div>
                    <div className='cvat-detector-runner-mapping-header'>
                        <Text>Setup mapping between labels and attributes</Text>
                        <CVATTooltip title='Each class, or attribute that model may predict, may be mapped to a label or attribute of the current specification'>
                            <QuestionCircleOutlined className='cvat-info-circle-icon' />
                        </CVATTooltip>
                    </div>
                    <LabelsMapperComponent
                        key={`${modelID || 'none'}:${mappingResetNonce}`}
                        onUpdateMapping={(_mapping: FullMapping) => setMapping(_mapping)}
                        modelLabels={modelLabels}
                        taskLabels={taskLabels}
                        initialMapping={appliedPresetMapping}
                    />
                </div>
            )}
            {isDetector && (
                <div className='cvat-detector-runner-threshold-wrapper'>
                    <div>
                        <Text>Threshold</Text>
                        <CVATTooltip title='Minimum confidence threshold for detections. Leave empty to use the default value specified in the model settings'>
                            <QuestionCircleOutlined className='cvat-info-circle-icon' />
                        </CVATTooltip>
                    </div>
                    <Row align='middle' justify='start'>
                        <Col>
                            <InputNumber
                                min={0.01}
                                step={0.01}
                                max={1}
                                value={detectorThreshold}
                                onChange={(value: number | null) => {
                                    setDetectorThreshold(value);
                                }}
                            />
                        </Col>
                    </Row>
                </div>
            )}
            {showROI && (
                <RegionOfInterestInputComponent
                    frameWidth={frameWidth}
                    frameHeight={frameHeight}
                    canvasInstance={canvasInstance}
                    onSubmit={setRegionOfInterest}
                />
            )}
            {convertMasks2PolygonVisible && (
                <div className='cvat-detector-runner-convert-masks-to-polygons-wrapper'>
                    <Switch
                        checked={convertMasksToPolygons}
                        onChange={(checked: boolean) => {
                            setConvertMasksToPolygons(checked);
                        }}
                    />
                    <Text>Convert masks to polygons</Text>
                </div>
            )}
            {isDetector && withCleanup && (
                <div className='cvat-detector-runner-clean-previous-annotations-wrapper'>
                    <Switch
                        checked={cleanup}
                        onChange={(checked: boolean): void => {
                            setCleanup(checked);
                            if (checked) {
                                setOnlyUnannotated(false);
                            }
                        }}
                    />
                    <Text>Clean previous annotations</Text>
                </div>
            )}
            {isDetector && withCleanup && (
                <div className='cvat-detector-runner-only-unannotated-wrapper'>
                    <Switch
                        checked={onlyUnannotated}
                        onChange={(checked: boolean): void => {
                            setOnlyUnannotated(checked);
                            if (checked) {
                                setCleanup(false);
                            }
                        }}
                    />
                    <Text>Only frames without annotations</Text>
                </div>
            )}
            {isReId ? (
                <div>
                    <Row align='middle' justify='start'>
                        <Col>
                            <Text>Threshold</Text>
                        </Col>
                        <Col offset={1}>
                            <CVATTooltip title='Minimum similarity value for shapes that can be merged'>
                                <InputNumber
                                    min={0.01}
                                    step={0.01}
                                    max={1}
                                    value={threshold}
                                    onChange={(value: number | undefined | string | null) => {
                                        if (typeof value !== 'undefined' && value !== null) {
                                            setThreshold(clamp(+value, 0.01, 1));
                                        }
                                    }}
                                />
                            </CVATTooltip>
                        </Col>
                    </Row>
                    <Row align='middle' justify='start'>
                        <Col>
                            <Text>Maximum distance</Text>
                        </Col>
                        <Col offset={1}>
                            <CVATTooltip title='Maximum distance between shapes that can be merged'>
                                <InputNumber
                                    placeholder='Threshold'
                                    min={1}
                                    value={distance}
                                    onChange={(value: number | undefined | string | null) => {
                                        if (typeof value !== 'undefined' && value !== null) {
                                            setDistance(+value);
                                        }
                                    }}
                                />
                            </CVATTooltip>
                        </Col>
                    </Row>
                </div>
            ) : null}
            {!embedded && (
                <Row align='middle' justify='end'>
                    <Col>
                        <Button
                            className='cvat-inference-run-button'
                            disabled={!settings}
                            type='primary'
                            onClick={() => {
                                if (settings) {
                                    runInference?.(settings.model, settings.body);
                                }
                            }}
                        >
                            Annotate
                        </Button>
                    </Col>
                </Row>
            )}
        </div>
    );
}

export default React.memo(DetectorRunner);
