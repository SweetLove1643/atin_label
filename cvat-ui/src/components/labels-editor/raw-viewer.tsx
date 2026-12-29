// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { RefObject } from 'react';
import { Row, Col } from 'antd/lib/grid';
import Button from 'antd/lib/button';
import Form, { FormInstance, RuleObject } from 'antd/lib/form';
import { Store } from 'antd/lib/form/interface';
import Input from 'antd/lib/input';
import Modal from 'antd/lib/modal';
import Tag from 'antd/lib/tag';
import Paragraph from 'antd/lib/typography/Paragraph';

import CVATTooltip from 'components/common/cvat-tooltip';
import { SerializedLabel, SerializedAttribute } from 'cvat-core-wrapper';
import { validateParsedLabel, idGenerator, LabelOptColor } from './common';

function replaceTrailingCommas(value: string): string {
    return value.replace(/,{1}[\s]*}/g, '}');
}

function transformSkeletonSVG(value: string): string {
    // converts all data-label-id="<id>" to corresponding data-label-name="<name>" for skeletons SVG code
    // the function guarantees successful result only if all labels configuration is passed
    // or if the whole configuration for one label is passed (with sublabels, etc)

    let data = value.trim();
    data = data.startsWith('[') ? data : `[${data}]`;

    const idNameMapping: Record<string, string> = {};
    try {
        const parsed = JSON.parse(replaceTrailingCommas(data));
        for (const label of parsed) {
            for (const sublabel of (label.sublabels || [])) {
                idNameMapping[sublabel.id] = sublabel.name;
            }
        }
    } catch (_error: any) {
        // unsuccessful parsing, return value as is
        return value;
    }

    const matches = data.matchAll(/data-label-id=\\"([\d]+)\\"/g);
    for (const match of matches) {
        if (idNameMapping[match[1]]) {
            data = data.replace(
                match[0], `data-label-name=\\"${idNameMapping[match[1]]}\\"`,
            );
        }
    }

    return data;
}

function validateLabels(_: RuleObject, value: string): Promise<void> {
    try {
        const parsed = JSON.parse(replaceTrailingCommas(value));
        if (!Array.isArray(parsed)) {
            return Promise.reject(new Error('Field is expected to be a JSON array'));
        }

        for (const label of parsed) {
            try {
                validateParsedLabel(label);
            } catch (error) {
                return Promise.reject(error);
            }
        }

        const labelNames = parsed.map((label: SerializedLabel) => label.name.trim());
        if (new Set(labelNames).size !== labelNames.length) {
            return Promise.reject(new Error('Label name must be unique'));
        }
    } catch (error) {
        return Promise.reject(error);
    }

    return Promise.resolve();
}

interface Props {
    labels: LabelOptColor[];
    onSubmit: (labels: LabelOptColor[]) => void | Promise<void>;
    onCancel?: () => void;
    submitting: boolean;
}

interface AttributeWithLabelPath {
    attribute: SerializedAttribute;
    labelPath: string;
}

function convertLabel(label: LabelOptColor): LabelOptColor {
    return {
        ...label,
        id: (label.id as number) < 0 ? undefined : label.id,
        attributes: label.attributes.map(
            (attribute: any): SerializedAttribute => ({
                ...attribute,
                id: attribute.id < 0 ? undefined : attribute.id,
            }),
        ),
        sublabels: label.sublabels?.map(convertLabel),
    };
}

function convertLabels(labels: LabelOptColor[]): LabelOptColor[] {
    return labels.map(
        (label: LabelOptColor): LabelOptColor => convertLabel(label),
    );
}

function collectAttributeIDs(labels: SerializedLabel[]): number[] {
    return labels.flatMap((label: SerializedLabel): number[] => [
        ...label.attributes
            .map((attr: SerializedAttribute): number | undefined => attr.id)
            .filter((id: number | undefined): id is number => typeof id !== 'undefined' && id >= 0),
        ...collectAttributeIDs(label.sublabels || []),
    ]);
}

function collectAttributes(labels: SerializedLabel[], parentPath = ''): AttributeWithLabelPath[] {
    return labels.flatMap((label: SerializedLabel): AttributeWithLabelPath[] => {
        const labelPath = parentPath ? `${parentPath} / ${label.name}` : label.name;

        return [
            ...label.attributes.map((attribute: SerializedAttribute): AttributeWithLabelPath => ({
                attribute,
                labelPath,
            })),
            ...collectAttributes(label.sublabels || [], labelPath),
        ];
    });
}

export default class RawViewer extends React.PureComponent<Props> {
    private formRef: RefObject<FormInstance>;

    public constructor(props: Props) {
        super(props);
        this.formRef = React.createRef<FormInstance>();
    }

    public componentDidUpdate(prevProps: Props): void {
        const { labels } = this.props;
        if (JSON.stringify(prevProps.labels) !== JSON.stringify(labels) && this.formRef.current) {
            const convertedLabels = convertLabels(labels);
            const textLabels = JSON.stringify(convertedLabels, null, 2);
            this.formRef.current.setFieldsValue({ labels: textLabels });
        }
    }

    private handleSubmit = (values: Store): void => {
        const { onSubmit, labels } = this.props;
        const parsed = JSON.parse(
            replaceTrailingCommas(values.labels),
        ) as SerializedLabel[];

        const labelIds: number[] = [];
        for (const label of parsed) {
            label.id = label.id || idGenerator();
            if (label.id >= 0) {
                labelIds.push(label.id);
            }
            for (const { attribute: attr } of collectAttributes([label])) {
                attr.id = attr.id || idGenerator();
            }
        }

        const deletedLabels = labels
            .filter((_label: LabelOptColor) => {
                const labelId = _label.id as number;
                return labelId >= 0 && !labelIds.includes(labelId);
            });

        const parsedAttrIds = collectAttributeIDs(parsed);
        const deletedAttributes = collectAttributes(labels)
            .filter(({ attribute }: AttributeWithLabelPath) => {
                const attrId = attribute.id as number;
                return attrId >= 0 && !parsedAttrIds.includes(attrId);
            });

        if (deletedLabels.length || deletedAttributes.length) {
            Modal.confirm({
                title: 'You are going to remove existing labels/attributes',
                className: 'cvat-modal-confirm-remove-existing-labels',
                content: (
                    <>
                        {deletedLabels.length ? (
                            <Paragraph>
                                Following labels are going to be removed:
                                <div className='cvat-modal-confirm-content-remove-existing-labels'>
                                    {deletedLabels
                                        .map((_label: LabelOptColor): JSX.Element => (
                                            <Tag key={_label.id as number} color={_label.color}>{_label.name}</Tag>
                                        ))}
                                </div>
                            </Paragraph>
                        ) : null}
                        {deletedAttributes.length ? (
                            <Paragraph>
                                Following attributes are going to be removed:
                                <div className='cvat-modal-confirm-content-remove-existing-attributes'>
                                    {deletedAttributes.map(({ attribute, labelPath }: AttributeWithLabelPath) => (
                                        <Tag key={attribute.id as number}>{`${labelPath}: ${attribute.name}`}</Tag>
                                    ))}
                                </div>
                            </Paragraph>
                        ) : null}
                        <Paragraph type='danger'>All related annotations will be destroyed. Continue?</Paragraph>
                    </>
                ),
                okText: 'Delete existing data',
                okButtonProps: {
                    danger: true,
                },
                onOk: () => Promise.resolve(onSubmit(parsed)).catch(() => {}),
                closable: true,
            });
        } else {
            Promise.resolve(onSubmit(parsed)).catch(() => {});
        }
    };

    public render(): JSX.Element {
        const { labels, submitting, onCancel } = this.props;
        const convertedLabels = convertLabels(labels);
        const textLabels = JSON.stringify(convertedLabels, null, 2);
        return (
            <Form layout='vertical' onFinish={this.handleSubmit} ref={this.formRef}>
                <Form.Item name='labels' initialValue={textLabels} rules={[{ validator: validateLabels }]}>
                    <Input.TextArea
                        onPaste={(e: React.ClipboardEvent<HTMLTextAreaElement>) => {
                            const data = transformSkeletonSVG(e.clipboardData.getData('text'));
                            const element = e.currentTarget;
                            if (element && this.formRef.current) {
                                const { selectionStart, selectionEnd } = element;
                                // remove all "id": <number>,
                                let replaced = data.replace(/[\s]*"id":[\s]?[-{0-9}]+[,]?/g, '');
                                if (replaced !== data) {
                                    // remove all carriage characters (textarea value does not contain them)
                                    replaced = replaced.replace(/\r/g, '');
                                    const value = this.formRef.current.getFieldValue('labels');
                                    const updatedValue = value
                                        .substr(0, selectionStart) + replaced + value.substr(selectionEnd);
                                    this.formRef.current.setFieldsValue({ labels: updatedValue });
                                    this.formRef.current.validateFields(['labels']).catch(() => {});
                                    setTimeout(() => {
                                        element.setSelectionRange(selectionEnd, selectionEnd);
                                    });
                                    e.preventDefault();
                                }
                            }
                        }}
                        rows={12}
                        className='cvat-raw-labels-viewer'
                    />
                </Form.Item>
                <Form.Item shouldUpdate noStyle>
                    {({ getFieldError, getFieldValue }) => {
                        const hasChanges = getFieldValue('labels') !== textLabels;
                        const hasErrors = getFieldError('labels').length > 0;

                        return (
                            <Row justify='end' align='middle' gutter={8}>
                                <Col>
                                    <CVATTooltip title={onCancel ? 'Discard changes and close' : 'Reset all changes'}>
                                        <Button
                                            className='cvat-reset-raw-labels-conf-button'
                                            type='default'
                                            disabled={!onCancel && !hasChanges}
                                            onClick={(): void => {
                                                if (this.formRef.current) {
                                                    this.formRef.current.resetFields();
                                                }
                                                if (onCancel) {
                                                    onCancel();
                                                }
                                            }}
                                        >
                                            Cancel
                                        </Button>
                                    </CVATTooltip>
                                </Col>
                                <Col>
                                    <CVATTooltip title='Save labels'>
                                        <Button
                                            className='cvat-submit-raw-labels-conf-button'
                                            type='primary'
                                            htmlType='submit'
                                            loading={submitting}
                                            disabled={!hasChanges || hasErrors || submitting}
                                        >
                                            Save
                                        </Button>
                                    </CVATTooltip>
                                </Col>
                            </Row>
                        );
                    }}
                </Form.Item>
            </Form>
        );
    }
}
