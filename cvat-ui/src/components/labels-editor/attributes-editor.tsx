// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, {
    useCallback, useEffect, useImperativeHandle, useState,
} from 'react';
import {
    DeleteOutlined, ExclamationCircleOutlined, PlusOutlined,
} from '@ant-design/icons';
import Button from 'antd/lib/button';
import Checkbox from 'antd/lib/checkbox';
import Form, { FormInstance, FormListFieldData } from 'antd/lib/form';
import Input from 'antd/lib/input';
import Modal from 'antd/lib/modal';
import Select from 'antd/lib/select';
import Tag from 'antd/lib/tag';
import Text from 'antd/lib/typography/Text';

import CVATTooltip from 'components/common/cvat-tooltip';
import { SerializedAttribute, getCore } from 'cvat-core-wrapper';
import patterns from 'utils/validation-patterns';
import {
    equalArrayHead, idGenerator, LabelOptColor, validateNumberAttributeValues,
} from './common';

const core = getCore();

export enum AttributeType {
    SELECT = 'SELECT',
    RADIO = 'RADIO',
    CHECKBOX = 'CHECKBOX',
    TEXT = 'TEXT',
    NUMBER = 'NUMBER',
}

interface FormAttributeItem {
    id?: number;
    name: string;
    type: AttributeType;
    values: string | string[];
    mutable: boolean;
    default_value?: string;
}

export interface AttributesEditorHandle {
    isDirty: () => boolean;
    commitIfDirty: () => Promise<{ ok: boolean; attributes?: SerializedAttribute[] }>;
}

interface AttributesEditorProps {
    label: LabelOptColor;
    submitting: boolean;
    onSave: (labelId: number, attributes: SerializedAttribute[]) => Promise<void> | void;
    onCancel: () => void;
}

function toFormAttributes(attributes: SerializedAttribute[]): FormAttributeItem[] {
    return attributes.map((attribute) => {
        const type = attribute.input_type.toUpperCase() as AttributeType;
        let values: string | string[];
        if (type === AttributeType.CHECKBOX) {
            values = attribute.values[0] || 'false';
        } else if (type === AttributeType.NUMBER) {
            values = attribute.values.join(';');
        } else if (type === AttributeType.TEXT) {
            values = attribute.values[0] ?? '';
        } else {
            values = [...attribute.values];
        }

        return {
            id: attribute.id,
            name: attribute.name,
            type,
            values,
            mutable: attribute.mutable,
            default_value: attribute.default_value,
        };
    });
}

function convertFormAttributes(items: FormAttributeItem[]): SerializedAttribute[] {
    return items.map((attribute) => {
        const inputType = attribute.type.toLowerCase() as SerializedAttribute['input_type'];
        const trimmedName = attribute.name.trim();
        let attrValues: string[];
        let defaultValue: string;

        if (attribute.type === AttributeType.CHECKBOX) {
            const val = String(attribute.values || 'false');
            attrValues = [val];
            defaultValue = val;
        } else if (attribute.type === AttributeType.NUMBER) {
            attrValues = String(attribute.values || '')
                .split(';')
                .map((value) => value.trim());
            const existingDefault = typeof attribute.default_value === 'string' ?
                attribute.default_value.trim() : '';
            if (
                existingDefault.length > 0 &&
                core.utils.validateAttributeValue(
                    existingDefault,
                    new core.classes.Attribute({
                        name: trimmedName,
                        mutable: !!attribute.mutable,
                        input_type: 'number',
                        values: attrValues,
                        default_value: existingDefault,
                    }),
                )
            ) {
                defaultValue = existingDefault;
            } else {
                [defaultValue] = attrValues;
            }
        } else if (attribute.type === AttributeType.TEXT) {
            const textValue = typeof attribute.values === 'string' ? attribute.values.trim() : '';
            attrValues = [textValue];
            defaultValue = textValue;
        } else {
            attrValues = (Array.isArray(attribute.values) ? attribute.values : [String(attribute.values || '')])
                .map((value) => value.trim())
                .filter((value) => value.length > 0);
            defaultValue = attribute.default_value && attrValues.includes(attribute.default_value) ?
                attribute.default_value : (attrValues[0] ?? '');
        }

        return {
            id: attribute.id,
            name: trimmedName,
            mutable: !!attribute.mutable,
            input_type: inputType,
            values: attrValues,
            default_value: defaultValue,
        };
    });
}

function confirmDeleteSavedAttribute(attrName: string, onConfirm: () => void): void {
    Modal.confirm({
        className: 'cvat-modal-delete-label-attribute',
        icon: <ExclamationCircleOutlined />,
        title: `Do you want to remove the "${attrName}" attribute?`,
        content: 'This action cannot be undone. Corresponding attribute annotation values will be removed.',
        type: 'warning',
        okButtonProps: { type: 'primary', danger: true },
        onOk: onConfirm,
    });
}

interface AttributeRowProps {
    field: FormListFieldData;
    form: FormInstance<{ attributes: FormAttributeItem[] }>;
    label: LabelOptColor;
    onRemove: (index: number) => void;
    onMarkDirty: () => void;
}

function AttributeRow(props: AttributeRowProps): JSX.Element | null {
    const {
        field, form, label, onRemove, onMarkDirty,
    } = props;
    const attrs: FormAttributeItem[] = form.getFieldValue('attributes') || [];
    const currentAttr = attrs[field.name];
    if (!currentAttr) {
        return null;
    }

    const locked = typeof currentAttr.id === 'number' && currentAttr.id >= 0;
    const originalAttr = locked ?
        label.attributes.find((item) => item.id === currentAttr.id) :
        undefined;
    const originalValues = originalAttr ? originalAttr.values : [];
    const currentType = currentAttr.type || AttributeType.SELECT;

    const validateUniqueName = (_rule: unknown, attrName: string): Promise<void> => {
        const trimmed = (attrName || '').trim();
        if (!trimmed) {
            return Promise.resolve();
        }
        const list: FormAttributeItem[] = form.getFieldValue('attributes') || [];
        const duplicate = list.some(
            (item, idx) => idx !== field.name && (item?.name || '').trim() === trimmed,
        );
        if (duplicate) {
            return Promise.reject(new Error('Attribute name must be unique for the label'));
        }
        return Promise.resolve();
    };

    const validateTagValues = (_rule: unknown, values: string[]): Promise<void> => {
        if (locked && originalValues.length && !equalArrayHead(originalValues, values || [])) {
            return Promise.reject(new Error('You can only append new values'));
        }
        for (const val of values || []) {
            if (!patterns.validateAttributeValue.pattern.test(val)) {
                return Promise.reject(new Error(`Invalid attribute value: "${val}"`));
            }
        }
        return Promise.resolve();
    };

    const handleTypeChange = (value: AttributeType): void => {
        const updated = [...(form.getFieldValue('attributes') || [])] as FormAttributeItem[];
        const item = updated[field.name];
        if (!item) {
            return;
        }

        let nextValues: string | string[] = item.values;
        if (value === AttributeType.CHECKBOX) {
            nextValues = 'false';
        } else if (value === AttributeType.TEXT) {
            nextValues = typeof item.values === 'string' && item.type === AttributeType.TEXT ?
                item.values : '';
        } else if (value === AttributeType.NUMBER) {
            nextValues = typeof item.values === 'string' && item.type === AttributeType.NUMBER ?
                item.values : '';
        } else if (!Array.isArray(item.values) || item.type === AttributeType.CHECKBOX) {
            nextValues = [];
        }

        updated[field.name] = {
            ...item,
            type: value,
            values: nextValues,
            default_value: undefined,
        };
        form.setFieldsValue({ attributes: updated });
        onMarkDirty();
    };

    const handleDeleteClick = (): void => {
        if (typeof currentAttr.id === 'number' && currentAttr.id >= 0) {
            confirmDeleteSavedAttribute(currentAttr.name, () => {
                onRemove(field.name);
                onMarkDirty();
            });
        } else {
            onRemove(field.name);
            onMarkDirty();
        }
    };

    return (
        <div cvat-attribute-id={currentAttr.id} className='cvat-attribute-inputs-wrapper'>
            <Form.Item
                hasFeedback
                name={[field.name, 'name']}
                rules={[
                    { required: true, message: 'Please specify a name' },
                    {
                        pattern: patterns.validateAttributeName.pattern,
                        message: patterns.validateAttributeName.message,
                    },
                    { validator: validateUniqueName },
                ]}
            >
                <Input
                    size='small'
                    className='cvat-attribute-name-input'
                    placeholder='Name'
                    aria-label='Attribute name'
                    autoComplete='off'
                />
            </Form.Item>

            <CVATTooltip title='An HTML element representing the attribute'>
                <Form.Item name={[field.name, 'type']}>
                    <Select
                        size='small'
                        className='cvat-attribute-type-input'
                        aria-label='Attribute input type'
                        disabled={locked}
                        onChange={handleTypeChange}
                    >
                        <Select.Option value={AttributeType.SELECT} className='cvat-attribute-type-input-select'>
                            Select
                        </Select.Option>
                        <Select.Option value={AttributeType.RADIO} className='cvat-attribute-type-input-radio'>
                            Radio
                        </Select.Option>
                        <Select.Option value={AttributeType.CHECKBOX} className='cvat-attribute-type-input-checkbox'>
                            Checkbox
                        </Select.Option>
                        <Select.Option value={AttributeType.TEXT} className='cvat-attribute-type-input-text'>
                            Text
                        </Select.Option>
                        <Select.Option value={AttributeType.NUMBER} className='cvat-attribute-type-input-number'>
                            Number
                        </Select.Option>
                    </Select>
                </Form.Item>
            </CVATTooltip>

            <div className='cvat-attribute-values-cell'>
                {(currentType === AttributeType.SELECT || currentType === AttributeType.RADIO) && (
                    <CVATTooltip title='Press Enter to add a new value'>
                        <Form.Item
                            name={[field.name, 'values']}
                            rules={[
                                { required: true, message: 'Please specify values' },
                                { validator: validateTagValues },
                            ]}
                        >
                            <Select
                                size='small'
                                className='cvat-attribute-values-input'
                                mode='tags'
                                open={false}
                                placeholder='Press Enter to add values'
                                aria-label='Attribute values'
                                tagRender={(tagProps) => {
                                    const list: FormAttributeItem[] = form.getFieldValue('attributes') || [];
                                    const item = list[field.name];
                                    const tagVal = String(tagProps.value);
                                    const isDefault = tagVal === item?.default_value;
                                    const closable = tagProps.closable &&
                                        (!locked || !originalValues.includes(tagVal));
                                    return (
                                        <CVATTooltip
                                            placement='bottom'
                                            title={isDefault ? 'This value is default' : 'Click to set default value'}
                                        >
                                            <Tag
                                                color={isDefault ? 'processing' : undefined}
                                                onMouseDown={(e) => {
                                                    e.preventDefault();
                                                    e.stopPropagation();
                                                }}
                                                onClose={() => {
                                                    if (isDefault && item) {
                                                        const next = [...list];
                                                        next[field.name] = { ...item, default_value: undefined };
                                                        form.setFieldsValue({ attributes: next });
                                                        onMarkDirty();
                                                    }
                                                    tagProps.onClose();
                                                }}
                                                onClick={() => {
                                                    if (item) {
                                                        const next = [...list];
                                                        next[field.name] = { ...item, default_value: tagVal };
                                                        form.setFieldsValue({ attributes: next });
                                                        onMarkDirty();
                                                    }
                                                }}
                                                closable={closable}
                                            >
                                                {tagProps.label}
                                            </Tag>
                                        </CVATTooltip>
                                    );
                                }}
                            />
                        </Form.Item>
                    </CVATTooltip>
                )}

                {currentType === AttributeType.CHECKBOX && (
                    <CVATTooltip title='Specify a default value'>
                        <Form.Item
                            name={[field.name, 'values']}
                            rules={[{ required: true, message: 'Please, specify a default value' }]}
                        >
                            <Select
                                size='small'
                                className='cvat-attribute-values-input'
                                aria-label='Default checkbox value'
                            >
                                <Select.Option value='false'>false</Select.Option>
                                <Select.Option value='true'>true</Select.Option>
                            </Select>
                        </Form.Item>
                    </CVATTooltip>
                )}

                {currentType === AttributeType.NUMBER && (
                    <Form.Item
                        name={[field.name, 'values']}
                        rules={[
                            { required: true, message: 'Please set a range' },
                            {
                                validator: (_rule, strNumbers: string) => {
                                    if (typeof strNumbers !== 'string') {
                                        return Promise.resolve();
                                    }
                                    try {
                                        validateNumberAttributeValues(strNumbers.split(';'));
                                        return Promise.resolve();
                                    } catch (error) {
                                        return Promise.reject(error);
                                    }
                                },
                            },
                        ]}
                    >
                        <Input
                            size='small'
                            className='cvat-attribute-values-input'
                            disabled={locked}
                            placeholder='min;max;step'
                            aria-label='Number range min;max;step'
                        />
                    </Form.Item>
                )}

                {currentType === AttributeType.TEXT && (
                    <Form.Item name={[field.name, 'values']}>
                        <Input.TextArea
                            autoSize={{ minRows: 1, maxRows: 3 }}
                            className='cvat-attribute-values-input'
                            placeholder='Default value'
                            aria-label='Default text value'
                        />
                    </Form.Item>
                )}
            </div>

            <CVATTooltip title='Can this attribute be changed frame to frame?'>
                <Form.Item name={[field.name, 'mutable']} valuePropName='checked'>
                    <Checkbox className='cvat-attribute-mutable-checkbox' disabled={locked}>
                        Mutable
                    </Checkbox>
                </Form.Item>
            </CVATTooltip>

            <CVATTooltip title='Delete the attribute'>
                <Button
                    type='text'
                    danger
                    size='small'
                    className='cvat-delete-attribute-button'
                    aria-label={`Delete attribute ${currentAttr.name || ''}`}
                    icon={<DeleteOutlined />}
                    onClick={handleDeleteClick}
                />
            </CVATTooltip>
        </div>
    );
}

const AttributesEditor = React.forwardRef<AttributesEditorHandle, AttributesEditorProps>((props, ref) => {
    const {
        label, submitting, onSave, onCancel,
    } = props;
    const [form] = Form.useForm<{ attributes: FormAttributeItem[] }>();
    const [dirty, setDirty] = useState(false);

    // Project and task pages pass a new array on every render, so compare the content
    // to not drop unsaved edits.
    const savedSignature = JSON.stringify(label.attributes);
    useEffect(() => {
        form.setFieldsValue({ attributes: toFormAttributes(label.attributes) });
        setDirty(false);
    }, [form, label.id, savedSignature]);

    const markDirty = useCallback((): void => {
        setDirty(true);
    }, []);

    useImperativeHandle(ref, () => ({
        isDirty: (): boolean => dirty,
        commitIfDirty: async (): Promise<{ ok: boolean; attributes?: SerializedAttribute[] }> => {
            if (!dirty) {
                return { ok: true };
            }
            try {
                const values = await form.validateFields();
                const converted = convertFormAttributes(values.attributes || []);
                return { ok: true, attributes: converted };
            } catch {
                return { ok: false };
            }
        },
    }), [dirty, form]);

    const handleFinish = async (values: { attributes?: FormAttributeItem[] }): Promise<void> => {
        const converted = convertFormAttributes(values.attributes || []);
        try {
            await onSave(label.id as number, converted);
            setDirty(false);
        } catch {
            // Error is surfaced by caller notification; keep dirty state intact
        }
    };

    const handleCancel = (): void => {
        form.setFieldsValue({ attributes: toFormAttributes(label.attributes) });
        setDirty(false);
        onCancel();
    };

    return (
        <Form
            form={form}
            initialValues={{ attributes: toFormAttributes(label.attributes) }}
            onFinish={handleFinish}
            onValuesChange={markDirty}
            layout='vertical'
            className='cvat-labels-editor-attributes-form'
        >
            <Form.List name='attributes'>
                {(fields, { add, remove }) => (
                    <>
                        {fields.length === 0 && (
                            <Text type='secondary' className='cvat-labels-editor-no-attributes'>
                                No attributes yet.
                            </Text>
                        )}
                        {fields.map((field) => (
                            <Form.Item noStyle key={field.key} shouldUpdate>
                                {() => (
                                    <AttributeRow
                                        field={field}
                                        form={form}
                                        label={label}
                                        onRemove={remove}
                                        onMarkDirty={markDirty}
                                    />
                                )}
                            </Form.Item>
                        ))}

                        <div className='cvat-labels-editor-attributes-footer'>
                            <Button
                                size='small'
                                className='cvat-new-attribute-button'
                                icon={<PlusOutlined />}
                                onClick={() => {
                                    add({
                                        id: idGenerator(),
                                        type: AttributeType.SELECT,
                                        name: '',
                                        values: [],
                                        mutable: false,
                                    });
                                    setDirty(true);
                                }}
                            >
                                Add attribute
                            </Button>
                            <div className='cvat-labels-editor-attributes-actions'>
                                <Button size='small' onClick={handleCancel}>
                                    Cancel
                                </Button>
                                <Button
                                    size='small'
                                    type='primary'
                                    htmlType='submit'
                                    loading={submitting}
                                    disabled={!dirty || submitting}
                                >
                                    Save
                                </Button>
                            </div>
                        </div>
                    </>
                )}
            </Form.List>
        </Form>
    );
});

export default React.memo(AttributesEditor);
