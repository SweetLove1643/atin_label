// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, {
    useCallback, useEffect, useMemo, useRef, useState,
} from 'react';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Col from 'antd/lib/grid/col';
import Row from 'antd/lib/grid/row';
import Input from 'antd/lib/input';
import InputNumber from 'antd/lib/input-number';
import Modal from 'antd/lib/modal';
import Progress from 'antd/lib/progress';
import Radio from 'antd/lib/radio';
import Select from 'antd/lib/select';
import Space from 'antd/lib/space';
import Spin from 'antd/lib/spin';
import Steps from 'antd/lib/steps';
import Switch from 'antd/lib/switch';
import Tag from 'antd/lib/tag';
import Typography from 'antd/lib/typography';
import Upload from 'antd/lib/upload';
import message from 'antd/lib/message';
import {
    CheckCircleOutlined,
    InboxOutlined,
    LoadingOutlined,
    ReloadOutlined,
} from '@ant-design/icons';
import { useDispatch } from 'react-redux';

import { refreshHubStateAsync } from 'actions/models-actions';
import {
    getCore,
    HubInspectResponse,
    HubModelRecord,
    HubRegisterModelPayload,
    HubSystemInfo,
    HubUploadResponse,
    ServerError,
} from 'cvat-core-wrapper';
import { ThunkDispatch } from 'utils/redux';
import {
    formatBytes,
    formatImgsz,
    KNOWN_WEIGHT_EXTENSIONS,
    labelsRecordToText,
    parseImgszInput,
    parseLabelsInput,
    previewStandardModelName,
    validateSafeModelNameClient,
    validateUploadFilenameClient,
} from './hub-utils';

const core = getCore();
const { Text } = Typography;

interface AddModelModalProps {
    open: boolean;
    systemInfo: HubSystemInfo | null;
    onClose: () => void;
    onCreated?: (model: HubModelRecord, openTest: boolean) => void;
}

export default function AddModelModal(props: Readonly<AddModelModalProps>): JSX.Element {
    const {
        open, systemInfo, onClose, onCreated,
    } = props;
    const dispatch = useDispatch<ThunkDispatch>();

    const [step, setStep] = useState(0);
    const [selectedFile, setSelectedFile] = useState<File | null>(null);
    const [uploading, setUploading] = useState(false);
    const [uploadPercent, setUploadPercent] = useState(0);
    const [uploadedBytes, setUploadedBytes] = useState(0);
    const [uploadError, setUploadError] = useState<string | null>(null);
    const [uploadResult, setUploadResult] = useState<HubUploadResponse | null>(null);

    const [inspecting, setInspecting] = useState(false);
    const [inspectError, setInspectError] = useState<string | null>(null);
    const [inspectLostUpload, setInspectLostUpload] = useState(false);
    const [inspectResult, setInspectResult] = useState<HubInspectResponse | null>(null);
    const [inspectFramework, setInspectFramework] = useState('auto');
    const [inspectTask, setInspectTask] = useState('auto');

    const [namingMode, setNamingMode] = useState<'standard' | 'custom'>('standard');
    const [projectToken, setProjectToken] = useState('');
    const [archToken, setArchToken] = useState('');
    const [purposeToken, setPurposeToken] = useState('');
    const [customName, setCustomName] = useState('');
    const [displayName, setDisplayName] = useState('');
    const [description, setDescription] = useState('');
    const [framework, setFramework] = useState('auto');
    const [task, setTask] = useState('auto');
    const [conf, setConf] = useState<number>(0.25);
    const [iou, setIou] = useState<number>(0.45);
    const [imgszText, setImgszText] = useState('640');
    const [device, setDevice] = useState('');
    const [enabled, setEnabled] = useState(true);
    const [labelsText, setLabelsText] = useState('');
    const [skipInspect, setSkipInspect] = useState(false);
    const [saving, setSaving] = useState(false);
    const [saveError, setSaveError] = useState<string | null>(null);

    const uploadAbortRef = useRef<AbortController | null>(null);
    const inspectAbortRef = useRef<AbortController | null>(null);
    const stagedUploadIdRef = useRef<string | null>(null);

    const cleanupStagedUpload = useCallback((uploadId: string | null) => {
        if (uploadId) {
            core.lambda.hub.deleteUpload(uploadId).catch(() => {
                // Best-effort cleanup; staging TTL cleans up leftovers.
            });
        }
    }, []);

    const resetState = useCallback(() => {
        uploadAbortRef.current?.abort();
        inspectAbortRef.current?.abort();
        uploadAbortRef.current = null;
        inspectAbortRef.current = null;
        stagedUploadIdRef.current = null;

        setStep(0);
        setSelectedFile(null);
        setUploading(false);
        setUploadPercent(0);
        setUploadedBytes(0);
        setUploadError(null);
        setUploadResult(null);

        setInspecting(false);
        setInspectError(null);
        setInspectLostUpload(false);
        setInspectResult(null);
        setInspectFramework('auto');
        setInspectTask('auto');

        setNamingMode('standard');
        setProjectToken('');
        setArchToken('');
        setPurposeToken('');
        setCustomName('');
        setDisplayName('');
        setDescription('');
        setFramework('auto');
        setTask('auto');
        setConf(0.25);
        setIou(0.45);
        setImgszText('640');
        setDevice('');
        setEnabled(true);
        setLabelsText('');
        setSkipInspect(false);
        setSaving(false);
        setSaveError(null);
    }, []);

    useEffect(() => {
        if (open) {
            resetState();
        } else {
            uploadAbortRef.current?.abort();
            inspectAbortRef.current?.abort();
        }
    }, [open, resetState]);

    const handleCancelClose = useCallback(() => {
        uploadAbortRef.current?.abort();
        inspectAbortRef.current?.abort();
        const pendingId = stagedUploadIdRef.current;
        stagedUploadIdRef.current = null;
        cleanupStagedUpload(pendingId);
        onClose();
    }, [cleanupStagedUpload, onClose]);

    const applyInspectionToForm = useCallback((inspected: HubInspectResponse) => {
        setFramework(inspected.framework || 'auto');
        setTask(inspected.task || 'auto');
        setImgszText(formatImgsz(inspected.imgsz ?? 640).replace('×', 'x'));
        setLabelsText(labelsRecordToText(inspected.labels));
        setSkipInspect(false);
    }, []);

    const runInspect = useCallback(async (
        uploadId: string,
        reqFramework: string,
        reqTask: string,
    ) => {
        inspectAbortRef.current?.abort();
        const controller = new AbortController();
        inspectAbortRef.current = controller;

        setInspecting(true);
        setInspectError(null);
        setInspectLostUpload(false);

        try {
            const inspected = await core.lambda.hub.inspectUpload(
                uploadId,
                { framework: reqFramework, task: reqTask },
                controller.signal,
            );
            if (controller.signal.aborted) {
                return;
            }
            setInspectResult(inspected);
            applyInspectionToForm(inspected);
        } catch (err) {
            if (controller.signal.aborted) {
                return;
            }
            const errMsg = err instanceof Error ? err.message : String(err);
            setInspectError(errMsg);
            const code = err instanceof ServerError ? err.code : 0;
            if ([404, 422, 504].includes(code)) {
                stagedUploadIdRef.current = null;
                setUploadResult(null);
                setInspectLostUpload(true);
            }
        } finally {
            if (inspectAbortRef.current === controller) {
                inspectAbortRef.current = null;
                setInspecting(false);
            }
        }
    }, [applyInspectionToForm]);

    const startUpload = useCallback(async (file: File) => {
        const filenameErr = validateUploadFilenameClient(file.name);
        if (filenameErr) {
            setUploadError(filenameErr);
            return;
        }
        if (file.size <= 0) {
            setUploadError('Uploaded weight file is empty (0 bytes).');
            return;
        }
        const maxMb = systemInfo?.limits?.max_upload_mb;
        if (typeof maxMb === 'number' && maxMb > 0 && file.size > maxMb * 1024 * 1024) {
            setUploadError(`File size (${formatBytes(file.size)}) exceeds the ${maxMb} MB limit.`);
            return;
        }

        if (stagedUploadIdRef.current) {
            cleanupStagedUpload(stagedUploadIdRef.current);
            stagedUploadIdRef.current = null;
        }

        uploadAbortRef.current?.abort();
        const controller = new AbortController();
        uploadAbortRef.current = controller;

        setSelectedFile(file);
        setUploading(true);
        setUploadPercent(0);
        setUploadedBytes(0);
        setUploadError(null);
        setUploadResult(null);
        setInspectResult(null);

        try {
            const result = await core.lambda.hub.uploadWeights(file, {
                signal: controller.signal,
                onProgress: (percent, loaded) => {
                    setUploadPercent(percent);
                    setUploadedBytes(loaded);
                },
            });
            if (controller.signal.aborted) {
                cleanupStagedUpload(result.upload_id);
                return;
            }
            stagedUploadIdRef.current = result.upload_id;
            setUploadResult(result);
            setUploadPercent(100);
            setUploadedBytes(file.size);
            setStep(1);
            await runInspect(result.upload_id, inspectFramework, inspectTask);
        } catch (err) {
            if (controller.signal.aborted) {
                setUploadError('Upload cancelled.');
            } else {
                setUploadError(err instanceof Error ? err.message : String(err));
            }
        } finally {
            if (uploadAbortRef.current === controller) {
                uploadAbortRef.current = null;
                setUploading(false);
            }
        }
    }, [cleanupStagedUpload, inspectFramework, inspectTask, runInspect, systemInfo?.limits?.max_upload_mb]);

    const namePreview = useMemo(
        () => previewStandardModelName(projectToken, archToken, purposeToken),
        [projectToken, archToken, purposeToken],
    );

    const customNameError = useMemo(
        () => (namingMode === 'custom' ? validateSafeModelNameClient(customName) : null),
        [namingMode, customName],
    );

    const handleSave = async (openTestAfter: boolean): Promise<void> => {
        if (!uploadResult) {
            setSaveError('Upload session is missing. Please go back and upload the weight file again.');
            return;
        }
        setSaveError(null);

        if (namingMode === 'standard' && !namePreview.valid) {
            setSaveError(namePreview.error || 'Invalid standard model name fields.');
            return;
        }
        if (namingMode === 'custom' && customNameError) {
            setSaveError(customNameError);
            return;
        }

        let parsedImgsz: number | [number, number] | undefined;
        let parsedLabels: Record<string, string>;
        try {
            parsedImgsz = parseImgszInput(imgszText);
            parsedLabels = parseLabelsInput(labelsText);
        } catch (err) {
            setSaveError(err instanceof Error ? err.message : String(err));
            return;
        }

        const payload: HubRegisterModelPayload = {
            upload_id: uploadResult.upload_id,
            ...(namingMode === 'standard' ? {
                project: projectToken.trim(),
                arch: archToken.trim(),
                purpose: purposeToken.trim(),
            } : {
                name: customName.trim(),
                allow_custom_name: true,
            }),
            ...(displayName.trim() ? { display_name: displayName.trim() } : {}),
            ...(description.trim() ? { description: description.trim() } : {}),
            framework,
            task,
            ...(Object.keys(parsedLabels).length > 0 ? { labels: parsedLabels } : {}),
            conf,
            iou,
            ...(parsedImgsz !== undefined ? { imgsz: parsedImgsz } : {}),
            ...(device.trim() ? { device: device.trim() } : {}),
            enabled,
            skip_inspect: skipInspect,
        };

        setSaving(true);
        try {
            const created = await core.lambda.hub.registerModel(payload);
            stagedUploadIdRef.current = null;
            await dispatch(refreshHubStateAsync(true));
            message.success(`Registered model "${created.name}"`);
            onCreated?.(created, openTestAfter);
            onClose();
        } catch (err) {
            setSaveError(err instanceof Error ? err.message : String(err));
        } finally {
            setSaving(false);
        }
    };

    const inspectLabels = Object.entries(inspectResult?.labels || {});

    let uploadProgressStatus: 'exception' | 'active' | 'success' = 'success';
    if (uploadError) {
        uploadProgressStatus = 'exception';
    } else if (uploading) {
        uploadProgressStatus = 'active';
    }

    return (
        <Modal
            open={open}
            title='Add model'
            width={760}
            onCancel={handleCancelClose}
            footer={null}
            destroyOnClose
            maskClosable={!uploading && !inspecting && !saving}
        >
            <Steps
                current={step}
                size='small'
                className='cvat-hub-wizard-steps'
                items={[
                    { title: 'Upload' },
                    { title: 'Inspect' },
                    { title: 'Save' },
                ]}
            />

            {step === 0 && (
                <div className='cvat-hub-wizard-section'>
                    <Alert
                        type='info'
                        showIcon
                        message='Trusted weights only'
                        description={(
                            <span>
                                {`Supported extensions: ${KNOWN_WEIGHT_EXTENSIONS.join(', ')}.`}
                                {systemInfo?.limits?.max_upload_mb ?
                                    ` Max size: ${systemInfo.limits.max_upload_mb} MB.` :
                                    ''}
                            </span>
                        )}
                    />

                    <Upload.Dragger
                        multiple={false}
                        showUploadList={false}
                        disabled={uploading}
                        accept={KNOWN_WEIGHT_EXTENSIONS.join(',')}
                        beforeUpload={(file) => {
                            startUpload(file);
                            return false;
                        }}
                    >
                        <p className='ant-upload-drag-icon'>
                            <InboxOutlined />
                        </p>
                        <p className='ant-upload-text'>
                            Click or drag weight file to upload
                        </p>
                        <p className='ant-upload-hint'>
                            Streamed directly to Model Hub staging and verified via SHA-256
                        </p>
                    </Upload.Dragger>

                    {selectedFile && (
                        <div className='cvat-hub-upload-progress-box'>
                            <div className='cvat-hub-upload-progress-header'>
                                <Text strong>{selectedFile.name}</Text>
                                <Text type='secondary'>
                                    {`${formatBytes(uploadedBytes)} / ${formatBytes(selectedFile.size)}`}
                                </Text>
                            </div>
                            <Progress
                                percent={uploadPercent}
                                status={uploadProgressStatus}
                            />
                        </div>
                    )}

                    {uploadError && (
                        <Alert
                            type='error'
                            showIcon
                            message='Upload failed'
                            description={uploadError}
                            action={selectedFile ? (
                                <Button size='small' onClick={() => startUpload(selectedFile)}>
                                    Retry
                                </Button>
                            ) : undefined}
                        />
                    )}

                    <div className='cvat-hub-wizard-footer'>
                        <Button
                            onClick={() => {
                                if (uploading) {
                                    uploadAbortRef.current?.abort();
                                } else {
                                    handleCancelClose();
                                }
                            }}
                        >
                            {uploading ? 'Cancel upload' : 'Close'}
                        </Button>
                    </div>
                </div>
            )}

            {step === 1 && (
                <div className='cvat-hub-wizard-section'>
                    <Row gutter={12} align='bottom'>
                        <Col span={9}>
                            <div className='cvat-hub-form-field'>
                                <Text strong>Framework</Text>
                                <Select
                                    value={inspectFramework}
                                    disabled={inspecting || inspectLostUpload}
                                    onChange={setInspectFramework}
                                    options={[
                                        { value: 'auto', label: 'Auto-detect' },
                                        { value: 'ultralytics', label: 'Ultralytics' },
                                        { value: 'onnx', label: 'ONNX' },
                                        { value: 'pytorch', label: 'PyTorch' },
                                    ]}
                                />
                            </div>
                        </Col>
                        <Col span={9}>
                            <div className='cvat-hub-form-field'>
                                <Text strong>Task</Text>
                                <Select
                                    value={inspectTask}
                                    disabled={inspecting || inspectLostUpload}
                                    onChange={setInspectTask}
                                    options={[
                                        { value: 'auto', label: 'Auto-detect' },
                                        { value: 'detection', label: 'Detection' },
                                        { value: 'segmentation', label: 'Segmentation' },
                                        { value: 'pose', label: 'Pose' },
                                        { value: 'classification', label: 'Classification' },
                                    ]}
                                />
                            </div>
                        </Col>
                        <Col span={6}>
                            <Button
                                icon={<ReloadOutlined />}
                                block
                                loading={inspecting}
                                disabled={!uploadResult || inspectLostUpload}
                                onClick={() => {
                                    if (uploadResult) {
                                        runInspect(uploadResult.upload_id, inspectFramework, inspectTask);
                                    }
                                }}
                            >
                                Re-inspect
                            </Button>
                        </Col>
                    </Row>

                    {inspecting && (
                        <div className='cvat-hub-centered-state'>
                            <Spin indicator={<LoadingOutlined spin />} />
                            <Text type='secondary'>Inspecting weights in isolated subprocess...</Text>
                        </div>
                    )}

                    {!inspecting && inspectError && (
                        <Alert
                            type='error'
                            showIcon
                            message='Inspection failed'
                            description={inspectError}
                        />
                    )}

                    {!inspecting && inspectResult && (
                        <div className='cvat-hub-inspect-summary'>
                            <Alert
                                type='success'
                                showIcon
                                icon={<CheckCircleOutlined />}
                                message='Weights verified'
                                description={(
                                    <Space size='small' wrap>
                                        <Tag>{`Framework: ${inspectResult.framework}`}</Tag>
                                        <Tag>{`Task: ${inspectResult.task || 'unknown'}`}</Tag>
                                        <Tag>{`Img: ${formatImgsz(inspectResult.imgsz)}`}</Tag>
                                        <Tag>{`Labels: ${inspectLabels.length}`}</Tag>
                                        <Text type='secondary'>{formatBytes(inspectResult.size_bytes)}</Text>
                                    </Space>
                                )}
                            />

                            {inspectResult.warnings?.length > 0 && (
                                <Alert
                                    type='warning'
                                    showIcon
                                    message='Inspection warnings'
                                    description={inspectResult.warnings.join('; ')}
                                />
                            )}

                            <div className='cvat-hub-form-field'>
                                <Text strong>{`Detected labels (${inspectLabels.length})`}</Text>
                                <div className='cvat-hub-labels-tag-box'>
                                    {inspectLabels.length > 0 ? inspectLabels.map(([id, label]) => (
                                        <Tag key={id}>{`${id}: ${label}`}</Tag>
                                    )) : (
                                        <Text type='secondary'>No embedded labels detected; specify manually in next step.</Text>
                                    )}
                                </div>
                            </div>
                        </div>
                    )}

                    <div className='cvat-hub-wizard-footer'>
                        <Space>
                            <Button
                                onClick={() => {
                                    inspectAbortRef.current?.abort();
                                    const pendingId = stagedUploadIdRef.current;
                                    stagedUploadIdRef.current = null;
                                    cleanupStagedUpload(pendingId);
                                    setUploadResult(null);
                                    setInspectError(null);
                                    setInspectLostUpload(false);
                                    setStep(0);
                                }}
                            >
                                Back to upload
                            </Button>
                            <Button onClick={handleCancelClose}>Cancel</Button>
                        </Space>
                        <Space>
                            {!inspecting && inspectError && !inspectLostUpload && uploadResult && (
                                <Button
                                    onClick={() => {
                                        setSkipInspect(true);
                                        if (inspectFramework !== 'auto') {
                                            setFramework(inspectFramework);
                                        }
                                        if (inspectTask !== 'auto') {
                                            setTask(inspectTask);
                                        }
                                        setStep(2);
                                    }}
                                >
                                    Continue with manual metadata
                                </Button>
                            )}
                            <Button
                                type='primary'
                                disabled={inspecting || !inspectResult}
                                onClick={() => setStep(2)}
                            >
                                Continue to Save
                            </Button>
                        </Space>
                    </div>
                </div>
            )}

            {step === 2 && (
                <div className='cvat-hub-wizard-section'>
                    {saveError && (
                        <Alert
                            type='error'
                            showIcon
                            message='Could not register model'
                            description={saveError}
                        />
                    )}

                    <div className='cvat-hub-form-grid'>
                        <div className='cvat-hub-form-field'>
                            <Text strong>Model ID naming</Text>
                            <Radio.Group
                                value={namingMode}
                                onChange={(e) => setNamingMode(e.target.value)}
                            >
                                <Radio value='standard'>Standard naming</Radio>
                                <Radio value='custom'>Custom name</Radio>
                            </Radio.Group>
                        </div>

                        {namingMode === 'standard' ? (
                            <>
                                <Row gutter={12}>
                                    <Col span={8}>
                                        <div className='cvat-hub-form-field'>
                                            <Text strong>Project</Text>
                                            <Input
                                                value={projectToken}
                                                onChange={(e) => setProjectToken(e.target.value)}
                                                placeholder='e.g. atin'
                                            />
                                        </div>
                                    </Col>
                                    <Col span={8}>
                                        <div className='cvat-hub-form-field'>
                                            <Text strong>Architecture</Text>
                                            <Input
                                                value={archToken}
                                                onChange={(e) => setArchToken(e.target.value)}
                                                placeholder='e.g. yolo26'
                                            />
                                        </div>
                                    </Col>
                                    <Col span={8}>
                                        <div className='cvat-hub-form-field'>
                                            <Text strong>Purpose</Text>
                                            <Input
                                                value={purposeToken}
                                                onChange={(e) => setPurposeToken(e.target.value)}
                                                placeholder='e.g. person_detection'
                                            />
                                        </div>
                                    </Col>
                                </Row>
                                <div className='cvat-hub-name-preview'>
                                    <Text type='secondary'>Generated ID: </Text>
                                    <Tag color={namePreview.valid ? 'blue' : 'default'}>{namePreview.name}</Tag>
                                    {namePreview.error && (projectToken || archToken || purposeToken) && (
                                        <Text type='danger'>{namePreview.error}</Text>
                                    )}
                                </div>
                            </>
                        ) : (
                            <div className='cvat-hub-form-field'>
                                <Text strong>Model ID</Text>
                                <Input
                                    value={customName}
                                    onChange={(e) => setCustomName(e.target.value)}
                                    placeholder='e.g. yolov8_person_v1'
                                />
                                {customName && customNameError && (
                                    <Text type='danger'>{customNameError}</Text>
                                )}
                            </div>
                        )}

                        <Row gutter={12}>
                            <Col span={12}>
                                <div className='cvat-hub-form-field'>
                                    <Text strong>Display name</Text>
                                    <Input
                                        value={displayName}
                                        onChange={(e) => setDisplayName(e.target.value)}
                                        placeholder='Optional human-friendly name'
                                    />
                                </div>
                            </Col>
                            <Col span={6}>
                                <div className='cvat-hub-form-field'>
                                    <Text strong>Framework</Text>
                                    <Select
                                        value={framework}
                                        onChange={setFramework}
                                        options={[
                                            { value: 'auto', label: 'Auto' },
                                            { value: 'ultralytics', label: 'Ultralytics' },
                                            { value: 'onnx', label: 'ONNX' },
                                            { value: 'pytorch', label: 'PyTorch' },
                                        ]}
                                    />
                                </div>
                            </Col>
                            <Col span={6}>
                                <div className='cvat-hub-form-field'>
                                    <Text strong>Task</Text>
                                    <Select
                                        value={task}
                                        onChange={setTask}
                                        options={[
                                            { value: 'auto', label: 'Auto' },
                                            { value: 'detection', label: 'Detection' },
                                            { value: 'segmentation', label: 'Segmentation' },
                                            { value: 'pose', label: 'Pose' },
                                            { value: 'classification', label: 'Classification' },
                                        ]}
                                    />
                                </div>
                            </Col>
                        </Row>

                        <div className='cvat-hub-form-field'>
                            <Text strong>Description</Text>
                            <Input.TextArea
                                rows={2}
                                value={description}
                                onChange={(e) => setDescription(e.target.value)}
                                placeholder='Optional notes about training dataset or expected input'
                            />
                        </div>

                        <Row gutter={12}>
                            <Col span={6}>
                                <div className='cvat-hub-form-field'>
                                    <Text strong>Default conf</Text>
                                    <InputNumber
                                        min={0}
                                        max={1}
                                        step={0.05}
                                        value={conf}
                                        onChange={(val) => setConf(typeof val === 'number' ? val : 0.25)}
                                        style={{ width: '100%' }}
                                    />
                                </div>
                            </Col>
                            <Col span={6}>
                                <div className='cvat-hub-form-field'>
                                    <Text strong>Default IoU</Text>
                                    <InputNumber
                                        min={0}
                                        max={1}
                                        step={0.05}
                                        value={iou}
                                        onChange={(val) => setIou(typeof val === 'number' ? val : 0.45)}
                                        style={{ width: '100%' }}
                                    />
                                </div>
                            </Col>
                            <Col span={6}>
                                <div className='cvat-hub-form-field'>
                                    <Text strong>Image size</Text>
                                    <Input
                                        value={imgszText}
                                        onChange={(e) => setImgszText(e.target.value)}
                                        placeholder='640 or 736x1280'
                                    />
                                </div>
                            </Col>
                            <Col span={6}>
                                <div className='cvat-hub-form-field'>
                                    <Text strong>Device</Text>
                                    <Input
                                        value={device}
                                        onChange={(e) => setDevice(e.target.value)}
                                        placeholder='auto'
                                    />
                                </div>
                            </Col>
                        </Row>

                        <div className='cvat-hub-form-switch-row'>
                            <Switch checked={enabled} onChange={setEnabled} />
                            <Text strong>Enable immediately in AI Tools</Text>
                        </div>

                        <div className='cvat-hub-form-field'>
                            <Text strong>Labels (id: name per line, comma-separated, or JSON)</Text>
                            <Input.TextArea
                                rows={4}
                                value={labelsText}
                                onChange={(e) => setLabelsText(e.target.value)}
                                placeholder={'0: person\n1: car'}
                            />
                        </div>
                    </div>

                    <div className='cvat-hub-wizard-footer'>
                        <Space>
                            <Button disabled={saving} onClick={() => setStep(1)}>
                                Back
                            </Button>
                            <Button disabled={saving} onClick={handleCancelClose}>
                                Cancel
                            </Button>
                        </Space>
                        <Space>
                            <Button
                                loading={saving}
                                onClick={() => handleSave(false)}
                            >
                                Save
                            </Button>
                            <Button
                                type='primary'
                                loading={saving}
                                onClick={() => handleSave(true)}
                            >
                                Save &amp; Test
                            </Button>
                        </Space>
                    </div>
                </div>
            )}
        </Modal>
    );
}
