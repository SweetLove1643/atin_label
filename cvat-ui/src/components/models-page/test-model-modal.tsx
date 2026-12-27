// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, {
    useCallback, useEffect, useMemo, useRef, useState,
} from 'react';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Col from 'antd/lib/grid/col';
import Empty from 'antd/lib/empty';
import InputNumber from 'antd/lib/input-number';
import Modal from 'antd/lib/modal';
import Radio from 'antd/lib/radio';
import Row from 'antd/lib/grid/row';
import Select from 'antd/lib/select';
import Slider from 'antd/lib/slider';
import Space from 'antd/lib/space';
import Spin from 'antd/lib/spin';
import Table from 'antd/lib/table';
import Tag from 'antd/lib/tag';
import antdTheme from 'antd/lib/theme';
import Typography from 'antd/lib/typography';
import Upload from 'antd/lib/upload';
import {
    ExperimentOutlined,
    InboxOutlined,
    LeftOutlined,
    RightOutlined,
} from '@ant-design/icons';

import {
    DimensionType,
    getCore,
    HubDetection,
    HubModelRecord,
    HubPredictionResult,
    MediaType,
    Task,
} from 'cvat-core-wrapper';
import { useIsMounted } from 'utils/hooks';
import {
    getDetectionColorIndex,
    getDetectionTagColor,
    getHubModelDisplayName,
} from './hub-utils';

const core = getCore();
const { Text } = Typography;

const LOW_FETCH_CONF = 0.01;

interface TestModelModalProps {
    model: HubModelRecord | null;
    open: boolean;
    onClose: () => void;
}

interface DetectionRow extends HubDetection {
    key: number;
}

export default function TestModelModal(props: Readonly<TestModelModalProps>): JSX.Element {
    const { model, open, onClose } = props;
    const isMounted = useIsMounted();
    const { token } = antdTheme.useToken();
    const svgPalette = useMemo(() => [
        token.blue6,
        token.green6,
        token.orange6,
        token.magenta6,
        token.cyan6,
        token.purple6,
        token.gold6,
        token.red6,
    ], [token]);

    const [sourceMode, setSourceMode] = useState<'upload' | 'task'>('upload');
    const [imageUrl, setImageUrl] = useState<string | null>(null);
    const [imageName, setImageName] = useState<string>('');
    const [imageBlob, setImageBlob] = useState<Blob | null>(null);
    const [naturalSize, setNaturalSize] = useState<{ width: number; height: number } | null>(null);

    const [tasksLoading, setTasksLoading] = useState(false);
    const [tasksError, setTasksError] = useState<string | null>(null);
    const [tasks, setTasks] = useState<Task[]>([]);
    const [selectedTaskId, setSelectedTaskId] = useState<number | null>(null);
    const [frameNumber, setFrameNumber] = useState<number>(0);
    const [frameLoading, setFrameLoading] = useState(false);

    const [running, setRunning] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [prediction, setPrediction] = useState<HubPredictionResult | null>(null);
    const [inferenceMs, setInferenceMs] = useState<number | null>(null);
    const [threshold, setThreshold] = useState<number>(0.25);
    const [hoveredRow, setHoveredRow] = useState<number | null>(null);

    const objectUrlRef = useRef<string | null>(null);
    const frameAbortRef = useRef<AbortController | null>(null);
    const predictAbortRef = useRef<AbortController | null>(null);

    const revokeObjectUrl = useCallback(() => {
        if (objectUrlRef.current) {
            URL.revokeObjectURL(objectUrlRef.current);
            objectUrlRef.current = null;
        }
    }, []);

    const setPreviewBlob = useCallback((blob: Blob, filename: string) => {
        revokeObjectUrl();
        const url = URL.createObjectURL(blob);
        objectUrlRef.current = url;
        setImageUrl(url);
        setImageBlob(blob);
        setImageName(filename);
        setNaturalSize(null);
    }, [revokeObjectUrl]);

    const loadTasks = useCallback(async (search?: string) => {
        setTasksLoading(true);
        setTasksError(null);
        try {
            const list = await core.tasks.get({
                page: 1,
                pageSize: 20,
                ...(search?.trim() ? { search: search.trim() } : {}),
            });
            if (!isMounted()) {
                return;
            }
            const eligible = Array.from(list).filter(
                (t) => t.size > 0 && t.mediaType !== MediaType.AUDIO && t.dimension === DimensionType.DIMENSION_2D,
            );
            setTasks(eligible);
        } catch (err) {
            if (isMounted()) {
                setTasksError(err instanceof Error ? err.message : String(err));
            }
        } finally {
            if (isMounted()) {
                setTasksLoading(false);
            }
        }
    }, [isMounted]);

    useEffect(() => {
        if (open && model) {
            const defaultConf = model.defaults?.conf ?? 0.25;
            setThreshold(Math.max(LOW_FETCH_CONF, Math.min(1, defaultConf)));
            setSourceMode('upload');
            setPrediction(null);
            setInferenceMs(null);
            setError(null);
            setSelectedTaskId(null);
            setFrameNumber(0);
            setImageBlob(null);
            setImageName('');
            setImageUrl(null);
            setNaturalSize(null);
            setHoveredRow(null);
            revokeObjectUrl();
        } else {
            frameAbortRef.current?.abort();
            predictAbortRef.current?.abort();
            revokeObjectUrl();
        }
    }, [open, model, revokeObjectUrl]);

    useEffect(() => () => {
        frameAbortRef.current?.abort();
        predictAbortRef.current?.abort();
        revokeObjectUrl();
    }, [revokeObjectUrl]);

    useEffect(() => {
        if (open && sourceMode === 'task' && tasks.length === 0 && !tasksLoading) {
            loadTasks();
        }
    }, [open, sourceMode, tasks.length, tasksLoading, loadTasks]);

    const runPrediction = useCallback(async (blob: Blob, filename: string) => {
        if (!model) {
            return;
        }
        predictAbortRef.current?.abort();
        const controller = new AbortController();
        predictAbortRef.current = controller;

        setRunning(true);
        setError(null);
        setPrediction(null);
        setInferenceMs(null);

        const startedAt = performance.now();
        try {
            const result = await core.lambda.hub.predictFile(
                model.name,
                blob,
                filename,
                {
                    conf: LOW_FETCH_CONF,
                    format: 'standard',
                },
                controller.signal,
            );
            if (!isMounted() || controller.signal.aborted) {
                return;
            }
            setInferenceMs(Math.round(performance.now() - startedAt));
            setPrediction(result);
        } catch (err) {
            if (!isMounted() || controller.signal.aborted) {
                return;
            }
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            if (predictAbortRef.current === controller) {
                predictAbortRef.current = null;
                if (isMounted()) {
                    setRunning(false);
                }
            }
        }
    }, [isMounted, model]);

    const handleLocalImage = useCallback((file: File) => {
        setPreviewBlob(file, file.name);
        runPrediction(file, file.name);
    }, [runPrediction, setPreviewBlob]);

    const loadAndTestTaskFrame = useCallback(async (taskId: number, frame: number) => {
        frameAbortRef.current?.abort();
        const controller = new AbortController();
        frameAbortRef.current = controller;

        setFrameLoading(true);
        setError(null);
        try {
            const blob = await core.lambda.hub.fetchTaskFrame(taskId, frame, 'compressed', controller.signal);
            if (!isMounted() || controller.signal.aborted) {
                return;
            }
            const fname = `task_${taskId}_frame_${frame}.jpg`;
            setPreviewBlob(blob, fname);
            await runPrediction(blob, fname);
        } catch (err) {
            if (!isMounted() || controller.signal.aborted) {
                return;
            }
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            if (frameAbortRef.current === controller) {
                frameAbortRef.current = null;
                if (isMounted()) {
                    setFrameLoading(false);
                }
            }
        }
    }, [isMounted, runPrediction, setPreviewBlob]);

    const selectedTask = useMemo(
        () => tasks.find((t) => t.id === selectedTaskId) || null,
        [tasks, selectedTaskId],
    );
    const maxFrame = selectedTask ? Math.max(0, selectedTask.size - 1) : 0;

    const filteredDetections = useMemo<DetectionRow[]>(() => {
        if (!prediction?.detections) {
            return [];
        }
        return prediction.detections
            .map((det, idx) => ({ ...det, key: idx }))
            .filter((det) => det.confidence >= threshold);
    }, [prediction, threshold]);

    const classCounts = useMemo(() => {
        const counts = new Map<string, number>();
        filteredDetections.forEach((det) => {
            counts.set(det.class_name, (counts.get(det.class_name) || 0) + 1);
        });
        return Array.from(counts.entries());
    }, [filteredDetections]);

    const svgWidth = prediction?.image?.width || naturalSize?.width || 0;
    const svgHeight = prediction?.image?.height || naturalSize?.height || 0;
    const labelFontSize = svgWidth > 0 ? Math.max(11, Math.round(svgWidth / 64)) : 14;
    const strokeWidth = svgWidth > 0 ? Math.max(1.5, svgWidth / 360) : 2;

    return (
        <Modal
            open={open}
            title={model ? `Test model: ${getHubModelDisplayName(model)}` : 'Test model'}
            width={1040}
            onCancel={onClose}
            footer={[
                <Button key='close' onClick={onClose}>
                    Close
                </Button>,
            ]}
            destroyOnClose
        >
            <div className='cvat-hub-test-container'>
                <div className='cvat-hub-test-controls'>
                    <Radio.Group
                        value={sourceMode}
                        optionType='button'
                        buttonStyle='solid'
                        onChange={(e) => setSourceMode(e.target.value)}
                        options={[
                            { value: 'upload', label: 'Upload image' },
                            { value: 'task', label: 'Task frame' },
                        ]}
                    />

                    {imageBlob && (
                        <Button
                            type='primary'
                            icon={<ExperimentOutlined />}
                            loading={running}
                            onClick={() => runPrediction(imageBlob, imageName || 'image.jpg')}
                        >
                            Re-run
                        </Button>
                    )}
                </div>

                {sourceMode === 'upload' ? (
                    <Upload.Dragger
                        multiple={false}
                        showUploadList={false}
                        accept='image/*'
                        beforeUpload={(file) => {
                            handleLocalImage(file);
                            return false;
                        }}
                        className='cvat-hub-test-dragger'
                    >
                        <Space>
                            <InboxOutlined />
                            <span>Drop or click to choose a local test image (JPG, PNG, WebP)</span>
                        </Space>
                    </Upload.Dragger>
                ) : (
                    <div className='cvat-hub-test-task-picker'>
                        <Row gutter={12} align='middle'>
                            <Col xs={24} md={12}>
                                <Select
                                    showSearch
                                    allowClear
                                    filterOption={false}
                                    loading={tasksLoading}
                                    placeholder='Select a 2D task...'
                                    value={selectedTaskId ?? undefined}
                                    onSearch={(val) => loadTasks(val)}
                                    onChange={(taskId: number | undefined) => {
                                        if (taskId === undefined) {
                                            setSelectedTaskId(null);
                                            return;
                                        }
                                        setSelectedTaskId(taskId);
                                        setFrameNumber(0);
                                        loadAndTestTaskFrame(taskId, 0);
                                    }}
                                    notFoundContent={tasksLoading ? <Spin size='small' /> : 'No 2D tasks found'}
                                    style={{ width: '100%' }}
                                    options={tasks.map((t) => ({
                                        value: t.id,
                                        label: `#${t.id} ${t.name} (${t.size} frames)`,
                                    }))}
                                />
                            </Col>
                            <Col xs={24} md={12}>
                                <Space wrap>
                                    <Text>Frame:</Text>
                                    <Button
                                        icon={<LeftOutlined />}
                                        disabled={!selectedTask || frameNumber <= 0 || frameLoading || running}
                                        onClick={() => {
                                            if (!selectedTask) return;
                                            const next = Math.max(0, frameNumber - 1);
                                            setFrameNumber(next);
                                            loadAndTestTaskFrame(selectedTask.id, next);
                                        }}
                                    />
                                    <InputNumber
                                        min={0}
                                        max={maxFrame}
                                        value={frameNumber}
                                        disabled={!selectedTask}
                                        onChange={(val) => setFrameNumber(typeof val === 'number' ? val : 0)}
                                    />
                                    <Button
                                        icon={<RightOutlined />}
                                        disabled={!selectedTask || frameNumber >= maxFrame || frameLoading || running}
                                        onClick={() => {
                                            if (!selectedTask) return;
                                            const next = Math.min(maxFrame, frameNumber + 1);
                                            setFrameNumber(next);
                                            loadAndTestTaskFrame(selectedTask.id, next);
                                        }}
                                    />
                                    <Button
                                        type='primary'
                                        disabled={!selectedTask}
                                        loading={frameLoading || running}
                                        onClick={() => {
                                            if (selectedTask) {
                                                loadAndTestTaskFrame(selectedTask.id, frameNumber);
                                            }
                                        }}
                                    >
                                        Load &amp; Test
                                    </Button>
                                </Space>
                            </Col>
                        </Row>
                        {tasksError && (
                            <Alert
                                type='error'
                                showIcon
                                message='Could not load tasks'
                                description={tasksError}
                                action={<Button size='small' onClick={() => loadTasks()}>Retry</Button>}
                                style={{ marginTop: 8 }}
                            />
                        )}
                    </div>
                )}

                <div className='cvat-hub-test-threshold-bar'>
                    <Text strong>Confidence threshold</Text>
                    <Slider
                        min={LOW_FETCH_CONF}
                        max={1}
                        step={0.01}
                        value={threshold}
                        onChange={(val) => setThreshold(val)}
                        className='cvat-hub-test-threshold-slider'
                    />
                    <InputNumber
                        min={LOW_FETCH_CONF}
                        max={1}
                        step={0.01}
                        value={threshold}
                        onChange={(val) => {
                            if (typeof val === 'number') {
                                setThreshold(Math.max(LOW_FETCH_CONF, Math.min(1, val)));
                            }
                        }}
                    />
                    <Text type='secondary'>
                        Fetched once at conf &ge; 0.01; slider filters locally
                    </Text>
                </div>

                {error && (
                    <Alert
                        type='error'
                        showIcon
                        message='Test inference failed'
                        description={error}
                    />
                )}

                <Row gutter={16} className='cvat-hub-test-body'>
                    <Col xs={24} lg={14}>
                        <div className='cvat-hub-test-preview-pane'>
                            {!imageUrl && !frameLoading && (
                                <Empty
                                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                                    description='Select an image or task frame to test this model'
                                />
                            )}
                            {frameLoading && !imageUrl && (
                                <Spin size='large' />
                            )}
                            {imageUrl && (
                                <div className='cvat-hub-test-canvas-wrapper'>
                                    <img
                                        src={imageUrl}
                                        alt={imageName || 'Test input'}
                                        className='cvat-hub-test-image'
                                        onLoad={(e) => {
                                            const img = e.currentTarget;
                                            if (img.naturalWidth > 0 && img.naturalHeight > 0) {
                                                setNaturalSize({
                                                    width: img.naturalWidth,
                                                    height: img.naturalHeight,
                                                });
                                            }
                                        }}
                                    />
                                    {prediction && svgWidth > 0 && svgHeight > 0 && (
                                        <svg
                                            className='cvat-hub-test-overlay'
                                            viewBox={`0 0 ${svgWidth} ${svgHeight}`}
                                            preserveAspectRatio='none'
                                        >
                                            {filteredDetections.map((det) => {
                                                const colorIdx = getDetectionColorIndex(
                                                    det.class_id,
                                                    det.class_name,
                                                );
                                                const color = svgPalette[colorIdx];
                                                const isHighlighted = hoveredRow === det.key;
                                                const polygons = det.polygons || (det.polygon ? [det.polygon] : []);
                                                const {
                                                    x1, y1, x2, y2,
                                                } = det.bbox;
                                                const confPct = (det.confidence * 100).toFixed(0);
                                                const labelText = `${det.class_name} ${confPct}%`;
                                                const labelWidth = labelText.length * labelFontSize * 0.6 + 8;
                                                const labelHeight = labelFontSize + 6;
                                                const labelY = Math.max(0, y1 - labelHeight);
                                                const polyStroke = isHighlighted ?
                                                    strokeWidth * 1.8 : strokeWidth;
                                                const rectStroke = isHighlighted ?
                                                    strokeWidth * 2 : strokeWidth;

                                                return (
                                                    <g key={det.key}>
                                                        {polygons.map((poly, pIdx) => (
                                                            <polygon
                                                                key={pIdx}
                                                                points={poly.map((pt) => `${pt[0]},${pt[1]}`).join(' ')}
                                                                fill={color}
                                                                fillOpacity={isHighlighted ? 0.35 : 0.18}
                                                                stroke={color}
                                                                strokeWidth={polyStroke}
                                                            />
                                                        ))}
                                                        <rect
                                                            x={x1}
                                                            y={y1}
                                                            width={Math.max(1, x2 - x1)}
                                                            height={Math.max(1, y2 - y1)}
                                                            fill={polygons.length ? 'none' : color}
                                                            fillOpacity={isHighlighted ? 0.2 : 0.06}
                                                            stroke={color}
                                                            strokeWidth={rectStroke}
                                                            strokeDasharray={polygons.length ? '6 4' : undefined}
                                                        />
                                                        <rect
                                                            x={x1}
                                                            y={labelY}
                                                            width={labelWidth}
                                                            height={labelHeight}
                                                            fill={color}
                                                            rx={2}
                                                        />
                                                        <text
                                                            x={x1 + 4}
                                                            y={labelY + labelFontSize}
                                                            fill={token.colorTextLightSolid}
                                                            fontSize={labelFontSize}
                                                            fontWeight='bold'
                                                        >
                                                            {labelText}
                                                        </text>
                                                    </g>
                                                );
                                            })}
                                        </svg>
                                    )}
                                    {(running || frameLoading) && (
                                        <div className='cvat-hub-test-loading-overlay'>
                                            <Spin size='large' />
                                        </div>
                                    )}
                                </div>
                            )}
                        </div>
                    </Col>

                    <Col xs={24} lg={10}>
                        <div className='cvat-hub-test-results-pane'>
                            <div className='cvat-hub-test-metrics'>
                                <Tag color='blue'>
                                    {`Detections: ${filteredDetections.length} / ${prediction?.detection_count ?? 0}`}
                                </Tag>
                                {inferenceMs !== null && (
                                    <Tag color='green'>{`${inferenceMs} ms`}</Tag>
                                )}
                                {svgWidth > 0 && svgHeight > 0 && (
                                    <Tag>{`${svgWidth}×${svgHeight}`}</Tag>
                                )}
                            </div>

                            {classCounts.length > 0 && (
                                <div className='cvat-hub-test-class-counts'>
                                    {classCounts.map(([clsName, count]) => (
                                        <Tag key={clsName}>{`${clsName}: ${count}`}</Tag>
                                    ))}
                                </div>
                            )}

                            <Table<DetectionRow>
                                size='small'
                                rowKey='key'
                                loading={running}
                                pagination={{ pageSize: 8, hideOnSinglePage: true }}
                                dataSource={filteredDetections}
                                locale={{
                                    emptyText: (
                                        <Empty
                                            image={Empty.PRESENTED_IMAGE_SIMPLE}
                                            description={
                                                prediction ?
                                                    'No detections above current threshold' :
                                                    'Run a test to inspect predictions'
                                            }
                                        />
                                    ),
                                }}
                                onRow={(record) => ({
                                    onMouseEnter: () => setHoveredRow(record.key),
                                    onMouseLeave: () => setHoveredRow(null),
                                })}
                                columns={[
                                    {
                                        title: 'Label',
                                        dataIndex: 'class_name',
                                        key: 'class_name',
                                        render: (clsName: string, record: DetectionRow) => (
                                            <Tag color={getDetectionTagColor(record.class_id, clsName)}>
                                                {clsName}
                                            </Tag>
                                        ),
                                    },
                                    {
                                        title: 'Conf',
                                        dataIndex: 'confidence',
                                        key: 'confidence',
                                        sorter: (a, b) => a.confidence - b.confidence,
                                        defaultSortOrder: 'descend',
                                        render: (conf: number) => `${(conf * 100).toFixed(1)}%`,
                                    },
                                    {
                                        title: 'BBox',
                                        key: 'bbox',
                                        render: (_: unknown, record: DetectionRow) => {
                                            const {
                                                x1, y1, x2, y2,
                                            } = record.bbox;
                                            const coords = [
                                                `${Math.round(x1)},${Math.round(y1)}`,
                                                `${Math.round(x2)},${Math.round(y2)}`,
                                            ].join('–');
                                            return <Text type='secondary'>{coords}</Text>;
                                        },
                                    },
                                ]}
                            />
                        </div>
                    </Col>
                </Row>
            </div>
        </Modal>
    );
}
