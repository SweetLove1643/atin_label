// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useEffect, useMemo, useState } from 'react';
import ReactDOM from 'react-dom';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Modal from 'antd/lib/modal';
import Select from 'antd/lib/select';
import Slider from 'antd/lib/slider';
import Text from 'antd/lib/typography/Text';

import { Canvas } from 'cvat-canvas-wrapper';
import { Label, ObjectState, ShapeType } from 'cvat-core-wrapper';
import {
    getBoundingBox, mergeReautoResults, ReautoMode, ReautoObject, ReautoRegion, ReautoResult,
} from 'cvat-core/src/reauto-merge';

export interface ReautoPreviewData {
    frame: number;
    results: ObjectState[];
    existing: ObjectState[];
    region: ReautoRegion | null;
    minThreshold: number;
}

export interface ReautoOptions {
    mode: ReautoMode;
    threshold: number;
    labelIDs: number[];
}

interface Props {
    canvasInstance: Canvas;
    frameWidth: number;
    frameHeight: number;
    labels: Label[];
    preview: ReautoPreviewData;
    options: ReautoOptions;
    accepting: boolean;
    onChangeOptions(options: Partial<ReautoOptions>): void;
    onAccept(): void;
    onDiscard(): void;
}

export function toReautoObject(state: ObjectState): ReautoObject {
    return {
        objectType: state.objectType,
        shapeType: state.shapeType,
        labelID: state.label.id as number,
        source: state.source,
        points: state.points,
        rotation: state.rotation,
        score: state.score,
        lock: state.lock,
        elements: state.elements,
    };
}

export function mergeReautoStates(
    existing: ObjectState[], results: ObjectState[], options: ReautoOptions, region: ReautoRegion | null,
): ReautoResult {
    return mergeReautoResults(existing.map(toReautoObject), results.map(toReautoObject), { ...options, region });
}

const modeOptions: { value: ReautoMode; label: string }[] = [
    { value: 'replace_auto', label: 'Replace untouched auto labels' },
    { value: 'add_missing', label: 'Only add missing objects' },
    { value: 'replace_all', label: 'Replace all labels' },
];

export function ReautoModeSelect(
    props: { value: ReautoMode; onChange(mode: ReautoMode): void },
): JSX.Element {
    const { value, onChange } = props;
    return (
        <Select
            className='cvat-reauto-mode-select'
            style={{ width: '100%' }}
            value={value}
            options={modeOptions}
            onChange={onChange}
        />
    );
}

function maskToDataURL(points: number[], color: string): string {
    const [left, top, right, bottom] = points.slice(-4);
    const canvas = document.createElement('canvas');
    canvas.width = right - left + 1;
    canvas.height = bottom - top + 1;
    const context = canvas.getContext('2d');
    if (!context) return '';
    context.fillStyle = color;
    let position = 0;
    for (let i = 0; i < points.length - 4; i++) {
        let count = points[i];
        // odd items of the RLE are runs of the mask pixels
        while (i % 2 && count > 0) {
            const x = position % canvas.width;
            const length = Math.min(count, canvas.width - x);
            context.fillRect(x, Math.floor(position / canvas.width), length, 1);
            position += length;
            count -= length;
        }
        position += count;
    }
    return canvas.toDataURL();
}

function MaskImage({ points, color }: { points: number[]; color: string }): JSX.Element {
    const url = useMemo(() => maskToDataURL(points, color), [points, color]);
    const [left, top, right, bottom] = points.slice(-4);
    return (
        <image
            href={url}
            x={left}
            y={top}
            width={right - left + 1}
            height={bottom - top + 1}
            opacity={0.4}
        />
    );
}

function pointPairs(points: number[]): [number, number][] {
    const pairs: [number, number][] = [];
    for (let i = 0; i + 1 < points.length; i += 2) {
        pairs.push([points[i], points[i + 1]]);
    }
    return pairs;
}

export function PreviewShape({ state, scale }: { state: ObjectState; scale: number }): JSX.Element | null {
    const { shapeType } = state;
    const points = state.points ?? [];
    const color = state.label.color ?? 'currentColor';
    const style = {
        stroke: color,
        fill: color,
        fillOpacity: 0.1,
        strokeWidth: 2 / scale,
        strokeDasharray: `${8 / scale} ${4 / scale}`,
    };
    const radius = 4 / scale;
    const box = getBoundingBox(toReautoObject(state));
    if (!box) return null;

    const rectangle = (
        <rect {...style} x={box[0]} y={box[1]} width={box[2] - box[0]} height={box[3] - box[1]} />
    );
    let shape: JSX.Element = rectangle;
    if (shapeType === ShapeType.RECTANGLE) {
        const [xtl, ytl, xbr, ybr] = points;
        shape = (
            <rect
                {...style}
                x={xtl}
                y={ytl}
                width={xbr - xtl}
                height={ybr - ytl}
                transform={`rotate(${state.rotation ?? 0} ${(xtl + xbr) / 2} ${(ytl + ybr) / 2})`}
            />
        );
    } else if (shapeType === ShapeType.ELLIPSE) {
        const [cx, cy, rightX, topY] = points;
        shape = (
            <ellipse
                {...style}
                cx={cx}
                cy={cy}
                rx={Math.abs(rightX - cx)}
                ry={Math.abs(cy - topY)}
                transform={`rotate(${state.rotation ?? 0} ${cx} ${cy})`}
            />
        );
    } else if (shapeType === ShapeType.POLYGON) {
        shape = <polygon {...style} points={points.join(' ')} />;
    } else if (shapeType === ShapeType.POLYLINE) {
        shape = <polyline {...style} fill='none' fillOpacity={0} points={points.join(' ')} />;
    } else if (shapeType === ShapeType.POINTS) {
        shape = (
            <>
                {pointPairs(points).map(([x, y], idx) => (
                    <circle {...style} key={idx} cx={x} cy={y} r={radius} />
                ))}
            </>
        );
    } else if (shapeType === ShapeType.MASK) {
        shape = (
            <>
                <MaskImage points={points} color={color} />
                <rect
                    {...style}
                    fillOpacity={0}
                    x={box[0]}
                    y={box[1]}
                    width={box[2] - box[0]}
                    height={box[3] - box[1]}
                />
            </>
        );
    } else if (shapeType === ShapeType.SKELETON) {
        shape = (
            <>
                {rectangle}
                {state.elements.filter((element) => !element.outside).map((element, idx) => (
                    <circle
                        key={idx}
                        cx={element.points?.[0]}
                        cy={element.points?.[1]}
                        r={radius}
                        fill={element.label.color ?? color}
                    />
                ))}
            </>
        );
    }

    return (
        <g className='cvat-reauto-preview-shape'>
            {shape}
            <text x={box[0]} y={box[1] - 4 / scale} fontSize={12 / scale}>
                {`${state.label.name} ${(state.score ?? 1).toFixed(2)}`}
            </text>
        </g>
    );
}

function ReautoPreview(props: Readonly<Props>): JSX.Element {
    const {
        canvasInstance, frameWidth, frameHeight, labels, preview, options, accepting,
        onChangeOptions, onAccept, onDiscard,
    } = props;
    const { results, existing, region } = preview;
    const [scale, setScale] = useState(canvasInstance.geometry.scale || 1);

    useEffect(() => {
        const updateScale = (): void => setScale(canvasInstance.geometry.scale || 1);
        const events = ['canvas.zoom', 'canvas.fit', 'canvas.reshape'];
        events.forEach((name) => canvasInstance.html().addEventListener(name, updateScale));
        return () => events.forEach((name) => canvasInstance.html().removeEventListener(name, updateScale));
    }, [canvasInstance]);

    const merged = useMemo(
        () => mergeReautoStates(existing, results, options, region),
        [existing, results, options, region],
    );

    const board = window.document.getElementById('cvat_canvas_attachment_board');
    const container = window.document.getElementsByClassName('cvat-canvas-container')[0];
    const { offset } = canvasInstance.geometry;
    const nothingToDo = !merged.add.length && !merged.remove.length;

    const accept = (): void => {
        if (options.mode !== 'replace_all') {
            onAccept();
            return;
        }
        Modal.confirm({
            className: 'cvat-modal-confirm-reauto-replace-all',
            title: 'Replace all labels of this image?',
            content: `${merged.remove.length} objects are removed, including the ones drawn or corrected by people. ` +
                `${merged.add.length} new objects are added. You can undo this.`,
            okText: 'Replace all',
            okButtonProps: { danger: true },
            onOk: onAccept,
        });
    };

    return (
        <>
            {board && ReactDOM.createPortal(
                <svg
                    className='cvat-reauto-preview-overlay'
                    width={frameWidth + offset * 2}
                    height={frameHeight + offset * 2}
                    viewBox={`${-offset} ${-offset} ${frameWidth + offset * 2} ${frameHeight + offset * 2}`}
                >
                    {merged.remove.map((index) => {
                        const box = getBoundingBox(toReautoObject(existing[index]));
                        return box && (
                            <rect
                                key={`remove-${existing[index].clientID}`}
                                className='cvat-reauto-preview-removed'
                                x={box[0]}
                                y={box[1]}
                                width={box[2] - box[0]}
                                height={box[3] - box[1]}
                                strokeWidth={2 / scale}
                                strokeDasharray={`${2 / scale} ${3 / scale}`}
                            />
                        );
                    })}
                    {merged.add.map((index) => (
                        <PreviewShape key={`add-${index}`} state={results[index]} scale={scale} />
                    ))}
                </svg>,
                board,
            )}
            {container && ReactDOM.createPortal(
                <div className='cvat-reauto-preview-panel'>
                    <Text strong>Auto-labeling preview</Text>
                    <Text type='secondary' className='cvat-reauto-preview-summary'>
                        {`${merged.add.length} to add, ${merged.remove.length} to remove`}
                        {merged.duplicates ? `, ${merged.duplicates} already in the image` : ''}
                    </Text>
                    <Text>{`Minimum confidence: ${options.threshold.toFixed(2)}`}</Text>
                    <Slider
                        className='cvat-reauto-threshold-slider'
                        min={preview.minThreshold}
                        max={1}
                        step={0.01}
                        value={options.threshold}
                        tooltip={{ open: false }}
                        onChange={(threshold: number) => onChangeOptions({ threshold })}
                    />
                    <ReautoModeSelect value={options.mode} onChange={(mode) => onChangeOptions({ mode })} />
                    <Select
                        className='cvat-reauto-labels-select'
                        mode='multiple'
                        allowClear
                        style={{ width: '100%' }}
                        placeholder='All labels'
                        maxTagCount='responsive'
                        optionFilterProp='label'
                        value={options.labelIDs}
                        options={labels.map((label) => ({ value: label.id as number, label: label.name }))}
                        onChange={(labelIDs: number[]) => onChangeOptions({ labelIDs })}
                    />
                    {merged.trackCount > 0 && (
                        <Alert
                            className='cvat-reauto-tracks-notice'
                            type='info'
                            showIcon
                            message={`This image has ${merged.trackCount} tracks. Tracks are not changed.`}
                        />
                    )}
                    {merged.lockedCount > 0 && (
                        <Alert
                            type='info'
                            showIcon
                            message={`${merged.lockedCount} locked objects are kept.`}
                        />
                    )}
                    <div className='cvat-reauto-preview-actions'>
                        <Button className='cvat-reauto-discard-button' disabled={accepting} onClick={onDiscard}>
                            Discard
                        </Button>
                        <Button
                            className='cvat-reauto-accept-button'
                            type='primary'
                            loading={accepting}
                            disabled={nothingToDo}
                            onClick={accept}
                        >
                            Accept
                        </Button>
                    </div>
                </div>,
                container,
            )}
        </>
    );
}

export default React.memo(ReautoPreview);
