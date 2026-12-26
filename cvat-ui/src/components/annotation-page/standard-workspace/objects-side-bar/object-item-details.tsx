// Copyright (C) 2021-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { Row, Col } from 'antd/lib/grid';
import Text from 'antd/lib/typography/Text';
import Collapse from 'antd/lib/collapse';
import InputNumber from 'antd/lib/input-number';
import CVATTooltip from 'components/common/cvat-tooltip';

import ItemAttribute from './object-item-attribute';

interface Props {
    readonly: boolean;
    collapsed: boolean;
    attributes: any[];
    values: Record<number, string>;
    mixedAttributeIDs?: Set<number>;
    changeAttribute(attrID: number, value: string): void;
    collapse(): void;
    sizeParams: SizeParams | null;
    changeSize(sizeType: SizeType, value: number): void;
    textContent: string;
    detailsLabel?: string;
}

export enum SizeType {
    LENGTH = 'length',
    WIDTH = 'width',
    HEIGHT = 'height',
}

export interface SizeParams {
    length: number;
    width: number;
    height: number;
}

// Use point-cloud cuboid terminology in the UI while preserving points[6..8] as X/Y/Z scale storage.
const sizeFields: {
    key: keyof SizeParams;
    type: SizeType;
    label: string;
    tooltip: string;
}[] = [
    {
        key: 'length',
        type: SizeType.LENGTH,
        label: 'L',
        tooltip: 'Length along X axis',
    },
    {
        key: 'width',
        type: SizeType.WIDTH,
        label: 'W',
        tooltip: 'Width along Y axis',
    },
    {
        key: 'height',
        type: SizeType.HEIGHT,
        label: 'H',
        tooltip: 'Height along Z axis',
    },
];

export function attrValuesAreEqual(next: Record<number, string>, prev: Record<number, string>): boolean {
    const prevKeys = Object.keys(prev);
    const nextKeys = Object.keys(next);

    return (
        nextKeys.length === prevKeys.length &&
        nextKeys.map((key: string): boolean => prev[+key] === next[+key]).every((value: boolean) => value)
    );
}

function attrAreTheSame(prevProps: Props, nextProps: Props): boolean {
    const prevMixed = prevProps.mixedAttributeIDs || new Set<number>();
    const nextMixed = nextProps.mixedAttributeIDs || new Set<number>();
    return (
        nextProps.readonly === prevProps.readonly &&
        nextProps.collapsed === prevProps.collapsed &&
        nextProps.attributes === prevProps.attributes &&
        nextProps.textContent === prevProps.textContent &&
        nextProps.detailsLabel === prevProps.detailsLabel &&
        nextMixed.size === prevMixed.size &&
        [...nextMixed].every((attributeID: number): boolean => prevMixed.has(attributeID)) &&
        attrValuesAreEqual(nextProps.values, prevProps.values)
    );
}

function ItemAttributesComponent(props: Props): JSX.Element | null {
    const {
        collapsed, attributes, values, readonly, changeAttribute, collapse, mixedAttributeIDs = new Set(),
        sizeParams, changeSize, detailsLabel = 'DETAILS',
    } = props;

    const hasDetails = attributes.length > 0 || sizeParams !== null;
    if (!hasDetails) {
        return null;
    }

    return (
        <Row>
            <Collapse
                className='cvat-objects-sidebar-state-item-collapse'
                activeKey={collapsed ? [] : ['details']}
                onChange={collapse}
                items={[{
                    key: 'details',
                    label: (
                        <Row style={{ width: '100%' }} align='middle' justify='space-between'>
                            <Text style={{ fontSize: 10 }} type='secondary'>{detailsLabel}</Text>
                        </Row>
                    ),
                    children: [
                        sizeParams && (
                            <Row key='size' justify='space-around' className='cvat-objects-sidebar-size-params'>
                                {sizeFields.map((field) => (
                                    <Col key={field.key}>
                                        <CVATTooltip title={field.tooltip}>
                                            <Text type='secondary'>
                                                {`${field.label}:`}
                                            </Text>
                                        </CVATTooltip>
                                        <InputNumber
                                            value={sizeParams[field.key] || ''}
                                            onChange={(value) => {
                                                if (typeof value === 'number') {
                                                    changeSize(field.type, value);
                                                }
                                            }}
                                            disabled={readonly}
                                        />
                                    </Col>
                                ))}
                            </Row>
                        ),
                        ...attributes.map(
                            (attribute: any): JSX.Element => (
                                <Row
                                    key={attribute.id}
                                    align='middle'
                                    justify='start'
                                    className='cvat-object-item-attribute-wrapper'
                                >
                                    <ItemAttribute
                                        readonly={readonly}
                                        attrValue={values[attribute.id]}
                                        attrInputType={attribute.inputType}
                                        attrName={attribute.name}
                                        attrID={attribute.id}
                                        attrValues={attribute.values}
                                        mixed={mixedAttributeIDs.has(attribute.id)}
                                        changeAttribute={changeAttribute}
                                    />
                                </Row>
                            ),
                        )],
                }]}
            />
        </Row>
    );
}

export default React.memo(ItemAttributesComponent, attrAreTheSame);
