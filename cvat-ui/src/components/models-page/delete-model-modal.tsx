// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useEffect, useState } from 'react';
import Alert from 'antd/lib/alert';
import Checkbox from 'antd/lib/checkbox';
import Input from 'antd/lib/input';
import Modal from 'antd/lib/modal';
import Typography from 'antd/lib/typography';
import message from 'antd/lib/message';
import { useDispatch } from 'react-redux';

import { deleteHubModelAsync } from 'actions/models-actions';
import { HubModelRecord } from 'cvat-core-wrapper';
import { ThunkDispatch } from 'utils/redux';

const { Text } = Typography;

interface DeleteModelModalProps {
    model: HubModelRecord | null;
    open: boolean;
    onClose: () => void;
}

export default function DeleteModelModal(props: Readonly<DeleteModelModalProps>): JSX.Element {
    const { model, open, onClose } = props;
    const dispatch = useDispatch<ThunkDispatch>();

    const [confirmName, setConfirmName] = useState('');
    const [deleteWeights, setDeleteWeights] = useState(false);
    const [deleting, setDeleting] = useState(false);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        if (open) {
            setConfirmName('');
            setDeleteWeights(false);
            setDeleting(false);
            setError(null);
        }
    }, [open, model?.name]);

    const nameMatches = Boolean(model && confirmName.trim() === model.name);

    const handleDelete = async (): Promise<void> => {
        if (!model || !nameMatches) {
            return;
        }
        setDeleting(true);
        setError(null);
        try {
            await dispatch(deleteHubModelAsync(model.name, deleteWeights));
            message.success(`Deleted model "${model.name}"`);
            onClose();
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setDeleting(false);
        }
    };

    return (
        <Modal
            open={open}
            title={model ? `Delete model: ${model.name}` : 'Delete model'}
            okText='Delete'
            okButtonProps={{
                danger: true,
                disabled: !nameMatches,
            }}
            confirmLoading={deleting}
            onOk={handleDelete}
            onCancel={onClose}
            destroyOnClose
        >
            {error && (
                <Alert
                    type='error'
                    showIcon
                    message='Could not delete model'
                    description={error}
                    style={{ marginBottom: 16 }}
                />
            )}

            {model && model.in_use > 0 && (
                <Alert
                    type='warning'
                    showIcon
                    message={`Model currently has ${model.in_use} active request(s)`}
                    description='Deletion is blocked while autolabel or inference requests are using this model.'
                    style={{ marginBottom: 16 }}
                />
            )}

            <div className='cvat-hub-form-grid'>
                <Text>
                    {model ? (
                        <>
                            {'Type '}
                            <Text code strong>{model.name}</Text>
                            {' to confirm deleting this model from Model Hub.'}
                        </>
                    ) : null}
                </Text>

                <Input
                    value={confirmName}
                    onChange={(e) => setConfirmName(e.target.value)}
                    placeholder={model?.name || 'Model name'}
                    autoFocus
                />

                <Checkbox
                    checked={deleteWeights}
                    onChange={(e) => setDeleteWeights(e.target.checked)}
                >
                    Also move weight files to trash (unchecked keeps weight files on disk)
                </Checkbox>
            </div>
        </Modal>
    );
}
