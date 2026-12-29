// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useState } from 'react';
import Button from 'antd/lib/button';
import Input from 'antd/lib/input';
import Select from 'antd/lib/select';
import Text from 'antd/lib/typography/Text';

import { Label, LabelType, MLModel } from 'cvat-core-wrapper';
import { MAX_TEXT_PROMPT_LENGTH, MAX_TEXT_PROMPTS, parseTextPrompts } from 'cvat-core/src/reauto-merge';
import LabelSelector from 'components/label-selector/label-selector';

interface Props {
    models: MLModel[];
    labels: Label[];
    disabled: boolean;
    onRun(model: MLModel, prompts: string[], label: Label): void;
}

function TextPromptRunner(props: Readonly<Props>): JSX.Element | null {
    const {
        models, labels, disabled, onRun,
    } = props;
    // Results of a text prompt are boxes or masks, they cannot become skeletons or tags.
    const targetLabels = labels.filter((label) => ![LabelType.SKELETON, LabelType.TAG].includes(label.type));
    const [modelID, setModelID] = useState<string | number | null>(null);
    const [labelID, setLabelID] = useState<number | null>(null);
    const [text, setText] = useState('');

    const model = models.find((item) => item.id === modelID) ?? models[0];
    const label = targetLabels.find((item) => item.id === labelID) ?? targetLabels[0];
    const { prompts, error } = parseTextPrompts(text);

    if (!model || !label) return null;

    const canRun = !disabled && prompts.length > 0 && !error;
    const run = (): void => {
        if (canRun) onRun(model, prompts, label);
    };

    return (
        <div className='cvat-text-prompt-runner'>
            <Text strong>Find by text</Text>
            {models.length > 1 && (
                <Select
                    className='cvat-text-prompt-model-select'
                    value={model.id}
                    options={models.map((item) => ({ value: item.id, label: item.name }))}
                    onChange={(value) => setModelID(value)}
                />
            )}
            <Input
                className='cvat-text-prompt-input'
                value={text}
                status={error ? 'error' : undefined}
                placeholder='person with helmet, forklift'
                onChange={(event) => setText(event.target.value)}
                onPressEnter={run}
            />
            <Text type={error ? 'danger' : 'secondary'}>
                {error ?? `Separate prompts with commas. At most ${MAX_TEXT_PROMPTS} prompts ` +
                    `of ${MAX_TEXT_PROMPT_LENGTH} characters.`}
            </Text>
            <Text>Label for the results</Text>
            <LabelSelector
                className='cvat-text-prompt-label-select'
                labels={targetLabels}
                value={label}
                onChange={(value) => setLabelID(value.id as number)}
            />
            <Button className='cvat-text-prompt-run-button' type='primary' disabled={!canRun} onClick={run}>
                Find
            </Button>
        </div>
    );
}

export default React.memo(TextPromptRunner);
