// Copyright (C) ATIN Label
//
// SPDX-License-Identifier: AGPL-3.0

import React from 'react';
import Button from 'antd/lib/button';
import Input from 'antd/lib/input';
import Space from 'antd/lib/space';
import Alert from 'antd/lib/alert';
import Text from 'antd/lib/typography/Text';

const CHARACTERS = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789!@#$%*+-=?';
const LENGTH = 16;

export function generatePassword(): string {
    const random = window.crypto.getRandomValues(new Uint32Array(LENGTH));
    return Array.from(random, (value) => CHARACTERS[value % CHARACTERS.length]).join('');
}

interface InputProps {
    value?: string;
    onChange?(value: string): void;
}

export function PasswordInput({ value, onChange }: Readonly<InputProps>): JSX.Element {
    return (
        <Space.Compact block>
            <Input.Password value={value} autoComplete='new-password' onChange={(e) => onChange?.(e.target.value)} />
            <Button onClick={() => onChange?.(generatePassword())}>Generate</Button>
        </Space.Compact>
    );
}

export function ShownPassword({ username, password }: Readonly<{ username: string; password: string }>): JSX.Element {
    return (
        <Alert
            type='success'
            message={`The password of ${username} is set`}
            description={(
                <>
                    <Text code copyable>{password}</Text>
                    <br />
                    <Text type='secondary'>Copy it now: it is not shown again.</Text>
                </>
            )}
        />
    );
}
