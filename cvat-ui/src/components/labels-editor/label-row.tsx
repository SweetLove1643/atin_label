// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useState } from 'react';
import {
    DeleteOutlined, DownOutlined, RightOutlined,
} from '@ant-design/icons';
import Button from 'antd/lib/button';
import Input from 'antd/lib/input';
import Select from 'antd/lib/select';

import ColorPicker from 'components/annotation-page/standard-workspace/objects-side-bar/color-picker';
import CVATTooltip from 'components/common/cvat-tooltip';
import { LabelType, SerializedAttribute } from 'cvat-core-wrapper';
import AttributesEditor, { AttributesEditorHandle } from './attributes-editor';
import {
    formatLabelType, LabelOptColor, STANDARD_LABEL_TYPES,
} from './common';

interface LabelRowProps {
    label: LabelOptColor;
    draftName: string;
    nameError?: string;
    expanded: boolean;
    showLabelType: boolean;
    submitting: boolean;
    attributeEditorRef?: React.Ref<AttributesEditorHandle>;
    onChangeColor: (labelId: number, color: string) => void;
    onChangeDraftName: (labelId: number, value: string) => void;
    onCommitName: (labelId: number) => void;
    onCancelName: (labelId: number) => void;
    onChangeType: (labelId: number, nextType: LabelType) => void;
    onToggleAttributes: (labelId: number) => void;
    onSaveAttributes: (labelId: number, attributes: SerializedAttribute[]) => Promise<void> | void;
    onCancelAttributes: (labelId: number) => void;
    onDelete: (label: LabelOptColor) => void;
}

function LabelRow(props: LabelRowProps): JSX.Element {
    const {
        label,
        draftName,
        nameError,
        expanded,
        showLabelType,
        submitting,
        attributeEditorRef,
        onChangeColor,
        onChangeDraftName,
        onCommitName,
        onCancelName,
        onChangeType,
        onToggleAttributes,
        onSaveAttributes,
        onCancelAttributes,
        onDelete,
    } = props;

    // Once opened, the editor stays mounted: collapsing the row must not drop unsaved edits.
    const [opened, setOpened] = useState(expanded);
    if (expanded && !opened) {
        setOpened(true);
    }

    const labelId = label.id as number;
    const currentType = label.type || LabelType.ANY;
    const isSkeleton = currentType === LabelType.SKELETON;
    const typeLocked = isSkeleton || !!label.has_parent || submitting;

    let typeOptions: LabelType[];
    if (isSkeleton) {
        typeOptions = [LabelType.SKELETON];
    } else if (STANDARD_LABEL_TYPES.includes(currentType)) {
        typeOptions = STANDARD_LABEL_TYPES;
    } else {
        typeOptions = [currentType, ...STANDARD_LABEL_TYPES];
    }

    return (
        <div
            className={`cvat-labels-editor-item${expanded ? ' cvat-labels-editor-item-expanded' : ''}`}
            data-cvat-label-id={labelId}
        >
            <div className='cvat-labels-editor-row'>
                <div className='cvat-labels-editor-cell-color'>
                    <ColorPicker
                        key={label.color || 'none'}
                        value={label.color}
                        resetVisible={false}
                        placement='bottomLeft'
                        onChange={(color: string) => {
                            if (color) {
                                onChangeColor(labelId, color);
                            }
                        }}
                    >
                        <CVATTooltip title='Change color'>
                            <button
                                type='button'
                                className='cvat-labels-editor-color-swatch'
                                aria-label={`Change color for ${label.name}`}
                                disabled={submitting}
                                style={label.color ? { backgroundColor: label.color } : undefined}
                            />
                        </CVATTooltip>
                    </ColorPicker>
                </div>

                <div className='cvat-labels-editor-cell-name'>
                    <Input
                        size='small'
                        className='cvat-label-name-input'
                        aria-label={`Label name for ${label.name}`}
                        value={draftName}
                        status={nameError ? 'error' : undefined}
                        onChange={(event) => onChangeDraftName(labelId, event.target.value)}
                        onBlur={() => onCommitName(labelId)}
                        onKeyDown={(event) => {
                            if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
                                event.preventDefault();
                                onCommitName(labelId);
                            } else if (event.key === 'Escape') {
                                event.preventDefault();
                                onCancelName(labelId);
                            }
                        }}
                        autoComplete='off'
                    />
                </div>

                {showLabelType && (
                    <div className='cvat-labels-editor-cell-type'>
                        <Select
                            size='small'
                            className='cvat-label-type-input'
                            aria-label={`Shape type for ${label.name}`}
                            value={currentType}
                            disabled={typeLocked}
                            showSearch={false}
                            popupMatchSelectWidth={false}
                            onChange={(nextType: LabelType) => onChangeType(labelId, nextType)}
                        >
                            {typeOptions.map((typeOption) => (
                                <Select.Option
                                    key={typeOption}
                                    value={typeOption}
                                    className={`cvat-label-type-option-${typeOption}`}
                                >
                                    {formatLabelType(typeOption)}
                                </Select.Option>
                            ))}
                        </Select>
                    </div>
                )}

                <div className='cvat-labels-editor-cell-attributes'>
                    <Button
                        size='small'
                        type='text'
                        className='cvat-labels-editor-attributes-toggle'
                        aria-expanded={expanded}
                        aria-label={`Attributes for ${label.name}`}
                        onClick={() => onToggleAttributes(labelId)}
                    >
                        <span>
                            {label.attributes.length > 0 ?
                                `Attributes (${label.attributes.length})` :
                                'Attributes'}
                        </span>
                        {expanded ? <DownOutlined /> : <RightOutlined />}
                    </Button>
                </div>

                <div className='cvat-labels-editor-cell-action'>
                    <CVATTooltip title='Delete label'>
                        <Button
                            size='small'
                            type='text'
                            danger
                            className='cvat-labels-editor-delete-button'
                            aria-label={`Delete ${label.name}`}
                            icon={<DeleteOutlined />}
                            disabled={submitting}
                            onClick={() => onDelete(label)}
                        />
                    </CVATTooltip>
                </div>
            </div>

            {nameError && (
                <div className='cvat-labels-editor-inline-error' role='alert'>
                    {nameError}
                </div>
            )}

            {opened && (
                <div className='cvat-labels-editor-attributes-panel' hidden={!expanded}>
                    <AttributesEditor
                        ref={attributeEditorRef}
                        label={label}
                        submitting={submitting}
                        onSave={onSaveAttributes}
                        onCancel={() => onCancelAttributes(labelId)}
                    />
                </div>
            )}
        </div>
    );
}

export default React.memo(LabelRow);
