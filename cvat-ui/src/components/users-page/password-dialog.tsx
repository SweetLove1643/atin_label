// Copyright (C) ATIN Label
//
// SPDX-License-Identifier: AGPL-3.0

import React, { useState } from 'react';
import Alert from 'antd/lib/alert';
import Form from 'antd/lib/form';
import Modal from 'antd/lib/modal';

import { getCore, User } from 'cvat-core-wrapper';
import { PasswordInput, ShownPassword } from './password';

const core = getCore();

interface Props {
    user: User;
    onClose(): void;
}

// The password lives only in the state of this dialog, which is unmounted when it is closed
export default function PasswordDialog({ user, onClose }: Readonly<Props>): JSX.Element {
    const [password, setPassword] = useState('');
    const [saved, setSaved] = useState(false);
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const submit = (): void => {
        setSaving(true);
        setError(null);
        core.users.setPassword(user.id, password)
            .then(() => setSaved(true))
            .catch((reason: Error) => setError(reason.message))
            .finally(() => setSaving(false));
    };

    return (
        <Modal
            open
            title={`Set password: ${user.username}`}
            okText={saved ? 'Close' : 'Set password'}
            okButtonProps={{ disabled: !saved && !password, loading: saving }}
            cancelButtonProps={saved ? { style: { display: 'none' } } : undefined}
            maskClosable={false}
            onOk={saved ? onClose : submit}
            onCancel={onClose}
        >
            {error && <Alert type='error' message={error} />}
            {saved ? <ShownPassword username={user.username} password={password} /> : (
                <Form layout='vertical'>
                    <Form.Item label='New password'>
                        <PasswordInput value={password} onChange={setPassword} />
                    </Form.Item>
                </Form>
            )}
        </Modal>
    );
}
