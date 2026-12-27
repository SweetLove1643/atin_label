// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useEffect, useState } from 'react';
import Alert from 'antd/lib/alert';
import Col from 'antd/lib/grid/col';
import Row from 'antd/lib/grid/row';
import Input from 'antd/lib/input';
import InputNumber from 'antd/lib/input-number';
import Modal from 'antd/lib/modal';
import Switch from 'antd/lib/switch';
import Typography from 'antd/lib/typography';
import message from 'antd/lib/message';
import { useDispatch } from 'react-redux';

import { updateHubModelAsync } from 'actions/models-actions';
import { HubModelRecord, HubUpdateModelPayload } from 'cvat-core-wrapper';
import { ThunkDispatch } from 'utils/redux';
import {
    formatImgsz,
    labelsRecordToText,
    parseImgszInput,
    parseLabelsInput,
} from './hub-utils';

const { Text } = Typography;

interface EditModelModalProps {
    model: HubModelRecord | null;
    open: boolean;
    onClose: () => void;
}

export default function EditModelModal(props: Readonly<EditModelModalProps>): JSX.Element {
    const { model, open, onClose } = props;
    const dispatch = useDispatch<ThunkDispatch>();

    const [displayName, setDisplayName] = useState('');
    const [description, setDescription] = useState('');
    const [conf, setConf] = useState<number>(0.25);
    const [iou, setIou] = useState<number>(0.45);
    const [imgszText, setImgszText] = useState('640');
    const [device, setDevice] = useState('');
    const [enabled, setEnabled] = useState(true);
    const [labelsText, setLabelsText] = useState('');
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        if (open && model) {
            setDisplayName(model.display_name || '');
            setDescription(model.description || '');
            setConf(model.defaults?.conf ?? 0.25);
            setIou(model.defaults?.iou ?? 0.45);
            setImgszText(formatImgsz(model.defaults?.imgsz).replace('×', 'x'));
            setDevice(model.defaults?.device || '');
            setEnabled(model.enabled);
            setLabelsText(labelsRecordToText(model.labels));
            setError(null);
            setSaving(false);
        }
    }, [open, model]);

    const handleSave = async (): Promise<void> => {
        if (!model) {
            return;
        }
        setError(null);
        let parsedImgsz: number | [number, number] | undefined;
        let parsedLabels: Record<string, string>;
        try {
            parsedImgsz = parseImgszInput(imgszText);
            parsedLabels = parseLabelsInput(labelsText);
        } catch (validationErr) {
            setError(validationErr instanceof Error ? validationErr.message : String(validationErr));
            return;
        }

        const payload: HubUpdateModelPayload = {
            display_name: displayName.trim() || null,
            description: description.trim() || null,
            conf,
            iou,
            ...(parsedImgsz !== undefined ? { imgsz: parsedImgsz } : {}),
            device: device.trim() || null,
            enabled,
            labels: parsedLabels,
        };

        setSaving(true);
        try {
            await dispatch(updateHubModelAsync(model.name, payload));
            message.success(`Updated model "${model.name}"`);
            onClose();
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setSaving(false);
        }
    };

    return (
        <Modal
            open={open}
            title={model ? `Edit model: ${model.name}` : 'Edit model'}
            okText='Save'
            onOk={handleSave}
            onCancel={onClose}
            confirmLoading={saving}
            okButtonProps={{ disabled: !model }}
            destroyOnClose
            width={600}
        >
            {error && (
                <Alert
                    type='error'
                    showIcon
                    message='Could not update model'
                    description={error}
                    style={{ marginBottom: 16 }}
                />
            )}

            <div className='cvat-hub-form-grid'>
                <div className='cvat-hub-form-field'>
                    <Text strong>Display name</Text>
                    <Input
                        value={displayName}
                        onChange={(e) => setDisplayName(e.target.value)}
                        placeholder='Human-friendly title (optional)'
                    />
                </div>

                <div className='cvat-hub-form-field'>
                    <Text strong>Description</Text>
                    <Input.TextArea
                        rows={2}
                        value={description}
                        onChange={(e) => setDescription(e.target.value)}
                        placeholder='Model purpose or training dataset notes'
                    />
                </div>

                <Row gutter={12}>
                    <Col span={8}>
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
                    <Col span={8}>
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
                    <Col span={8}>
                        <div className='cvat-hub-form-field'>
                            <Text strong>Image size</Text>
                            <Input
                                value={imgszText}
                                onChange={(e) => setImgszText(e.target.value)}
                                placeholder='640 or 736x1280'
                            />
                        </div>
                    </Col>
                </Row>

                <Row gutter={12} align='middle'>
                    <Col span={14}>
                        <div className='cvat-hub-form-field'>
                            <Text strong>Device (optional)</Text>
                            <Input
                                value={device}
                                onChange={(e) => setDevice(e.target.value)}
                                placeholder='Auto (e.g. cuda:0 or cpu)'
                            />
                        </div>
                    </Col>
                    <Col span={10}>
                        <div className='cvat-hub-form-switch-row'>
                            <Switch checked={enabled} onChange={setEnabled} />
                            <Text strong>Enabled in AI Tools</Text>
                        </div>
                    </Col>
                </Row>

                <div className='cvat-hub-form-field'>
                    <Text strong>Labels (one per line: id: name, or comma-separated / JSON)</Text>
                    <Input.TextArea
                        rows={5}
                        value={labelsText}
                        onChange={(e) => setLabelsText(e.target.value)}
                        placeholder={'0: person\n1: car'}
                    />
                </div>
            </div>
        </Modal>
    );
}
