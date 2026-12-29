// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useEffect, useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { PlusCircleOutlined } from '@ant-design/icons';
import Button from 'antd/lib/button';
import Empty from 'antd/lib/empty';
import Select from 'antd/lib/select';
import Spin from 'antd/lib/spin';
import Text from 'antd/lib/typography/Text';

import { getModelsAsync } from 'actions/models-actions';
import { LabelType, MLModel } from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';
import { LabelOptColor } from './common';

interface Props {
    labelNames: string[];
    submitting?: boolean;
    onCreate: (label: LabelOptColor) => void;
    onCancel: () => void;
}

function compareProps(prevProps: Props, nextProps: Props): boolean {
    return (
        prevProps.onCreate === nextProps.onCreate &&
        prevProps.onCancel === nextProps.onCancel &&
        prevProps.submitting === nextProps.submitting &&
        prevProps.labelNames.length === nextProps.labelNames.length &&
        prevProps.labelNames.every((value: string, index: number) => nextProps.labelNames[index] === value)
    );
}

function PickFromModelComponent(props: Props): JSX.Element {
    const {
        onCreate, onCancel, labelNames, submitting = false,
    } = props;
    const dispatch = useDispatch();
    const [selectedModel, setSelectedModel] = useState<MLModel | null>(null);
    const models = useSelector((state: CombinedState) => state.models.detectors) || [];
    const modelsInitialized = useSelector((state: CombinedState) => state.models.initialized);
    const modelsFetching = useSelector((state: CombinedState) => state.models.fetching);
    const labels = selectedModel?.labels || [];

    useEffect(() => {
        if (!modelsInitialized && !modelsFetching) {
            dispatch(getModelsAsync());
        }
    }, [modelsInitialized, modelsFetching, dispatch]);

    if (!modelsInitialized || modelsFetching) {
        return (
            <div className='cvat-label-constructor-pick-from-model'>
                <Spin />
            </div>
        );
    }

    return (
        <div className='cvat-label-constructor-pick-from-model'>
            {models.length ? (
                <>
                    <div>
                        <Text>Select a model to pick labels:</Text>
                    </div>
                    <div className='cvat-label-constructor-pick-from-model-toolbar'>
                        <Select
                            placeholder='Select a model'
                            aria-label='Select a model'
                            value={selectedModel?.id}
                            onSelect={(id: string): void => {
                                setSelectedModel(models.find((_model) => _model.id === id) || null);
                            }}
                        >
                            {models.map((_model) => (
                                <Select.Option value={_model.id} key={_model.id}>{_model.name}</Select.Option>
                            ))}
                        </Select>
                        <Button
                            className='cvat-label-constructor-done-pick-labels-button'
                            type='primary'
                            onClick={onCancel}
                        >
                            Done
                        </Button>
                    </div>
                </>
            ) : (
                <Empty
                    description={(
                        <>
                            <Text>No deployed models found</Text>
                            <Button type='primary' onClick={onCancel}>Close</Button>
                        </>
                    )}
                />
            )}

            <div className='cvat-label-constructor-pick-from-model-list'>
                {!!selectedModel && !labels.length && (
                    <Empty description='Labels not found in the specified model' />
                )}
                {labels.map((label) => (
                    <Button
                        key={label.name}
                        disabled={labelNames.includes(label.name) || submitting}
                        onClick={() => {
                            if (!labelNames.includes(label.name)) {
                                const generatedLabel: LabelOptColor = {
                                    name: label.name,
                                    type: label.type,
                                    attributes: label.attributes.map((attr) => ({
                                        ...attr,
                                        mutable: false,
                                        default_value: attr.values[0],
                                    })),
                                };

                                if (generatedLabel.type === LabelType.SKELETON && label.sublabels && label.svg) {
                                    generatedLabel.sublabels = label.sublabels.map((sublabel) => ({
                                        name: sublabel.name,
                                        type: sublabel.type,
                                        attributes: sublabel.attributes.map((attr) => ({
                                            ...attr,
                                            mutable: false,
                                            default_value: attr.values[0],
                                        })),
                                    }));
                                    generatedLabel.svg = label.svg;
                                }

                                onCreate(generatedLabel);
                            }
                        }}
                    >
                        {label.name}
                        <PlusCircleOutlined />
                    </Button>
                ))}
            </div>
        </div>
    );
}

export default React.memo(PickFromModelComponent, compareProps);
