// Copyright (C) ATIN Label
//
// SPDX-License-Identifier: AGPL-3.0

import React, { useState } from 'react';
import Alert from 'antd/lib/alert';
import Form from 'antd/lib/form';
import Input from 'antd/lib/input';
import Modal from 'antd/lib/modal';
import Select from 'antd/lib/select';
import Switch from 'antd/lib/switch';

import { getCore, User } from 'cvat-core-wrapper';
import { PasswordInput, ShownPassword } from './password';

const core = getCore();

type Role = 'admin' | 'user' | 'worker';

interface Values {
    username: string;
    email: string;
    first_name: string;
    last_name: string;
    role: Role;
    is_active: boolean;
    password: string;
}

interface Props {
    user: User | null;
    own: boolean;
    onClose(): void;
    onSaved(): void;
}

function mainRole(user: User): Role | undefined {
    return (['admin', 'user', 'worker'] as Role[]).find((role) => user.groups?.includes(role));
}

export default function UserDialog({
    user, own, onClose, onSaved,
}: Readonly<Props>): JSX.Element {
    const [form] = Form.useForm<Values>();
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [created, setCreated] = useState<{ username: string; password: string } | null>(null);

    const submit = async (): Promise<void> => {
        let values: Values;
        try {
            values = await form.validateFields();
        } catch {
            return;
        }

        const {
            role, is_active: isActive, password, ...fields
        } = values;
        setSaving(true);
        setError(null);
        try {
            if (user) {
                await core.users.update(user.id, {
                    ...fields,
                    // the own role and lock cannot be changed; an unchanged role keeps all groups
                    ...(own ? {} : { is_active: isActive }),
                    ...(own || role === mainRole(user) ? {} : { groups: [role] }),
                });
                onSaved();
                onClose();
            } else {
                await core.users.create({
                    ...fields, is_active: isActive, groups: [role], password,
                });
                onSaved();
                setCreated({ username: fields.username, password });
            }
        } catch (reason: unknown) {
            setError(reason instanceof Error ? reason.message : String(reason));
        } finally {
            setSaving(false);
        }
    };

    let okText = user ? 'Save' : 'Create';
    if (created) okText = 'Close';

    return (
        <Modal
            open
            title={user ? `Edit user: ${user.username}` : 'Create user'}
            okText={okText}
            okButtonProps={{ loading: saving }}
            cancelButtonProps={created ? { style: { display: 'none' } } : undefined}
            maskClosable={false}
            onOk={created ? onClose : submit}
            onCancel={onClose}
        >
            {error && <Alert type='error' message={error} className='cvat-users-dialog-error' />}
            {created ? <ShownPassword {...created} /> : (
                <Form
                    form={form}
                    layout='vertical'
                    autoComplete='off'
                    initialValues={user ? {
                        username: user.username,
                        email: user.email,
                        first_name: user.firstName,
                        last_name: user.lastName,
                        role: mainRole(user),
                        is_active: user.isActive,
                    } : {
                        first_name: '', last_name: '', role: 'user', is_active: true,
                    }}
                >
                    <Form.Item name='username' label='Username' rules={[{ required: true }]}>
                        <Input />
                    </Form.Item>
                    <Form.Item name='email' label='Email' rules={[{ required: true, type: 'email' }]}>
                        <Input />
                    </Form.Item>
                    <Form.Item name='first_name' label='First name'>
                        <Input />
                    </Form.Item>
                    <Form.Item name='last_name' label='Last name'>
                        <Input />
                    </Form.Item>
                    <Form.Item name='role' label='Role' rules={[{ required: !own }]}>
                        <Select
                            disabled={own}
                            options={['admin', 'user', 'worker'].map((role) => ({ value: role, label: role }))}
                        />
                    </Form.Item>
                    <Form.Item name='is_active' label='Active' valuePropName='checked'>
                        <Switch disabled={own} />
                    </Form.Item>
                    {!user && (
                        <Form.Item name='password' label='Password' rules={[{ required: true }]}>
                            <PasswordInput />
                        </Form.Item>
                    )}
                </Form>
            )}
        </Modal>
    );
}
