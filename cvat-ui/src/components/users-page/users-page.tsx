// Copyright (C) ATIN Label
//
// SPDX-License-Identifier: AGPL-3.0

import React, { useCallback, useEffect, useState } from 'react';
import { useSelector } from 'react-redux';
import Button from 'antd/lib/button';
import Input from 'antd/lib/input';
import Modal from 'antd/lib/modal';
import Result from 'antd/lib/result';
import Space from 'antd/lib/space';
import Table from 'antd/lib/table';
import Tag from 'antd/lib/tag';
import Title from 'antd/lib/typography/Title';
import notification from 'antd/lib/notification';
import {
    DeleteOutlined, EditOutlined, KeyOutlined, LockOutlined, PlusOutlined, UnlockOutlined,
} from '@ant-design/icons';
import dayjs from 'dayjs';

import { getCore, User } from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';
import CVATTooltip from 'components/common/cvat-tooltip';
import GoBackButton from 'components/common/go-back-button';
import UserDialog from './user-dialog';
import PasswordDialog from './password-dialog';

const core = getCore();
const PAGE_SIZE = 20;

function formatDate(value: string | null): string {
    return value ? dayjs(value).format('YYYY-MM-DD HH:mm') : 'Never';
}

function showError(message: string, error: unknown): void {
    notification.error({ message, description: error instanceof Error ? error.message : String(error) });
}

function UsersTable({ currentUserId }: Readonly<{ currentUserId: number }>): JSX.Element {
    const [query, setQuery] = useState({
        search: '', page: 1, pageSize: PAGE_SIZE, sort: 'username',
    });
    const [users, setUsers] = useState<User[]>([]);
    const [count, setCount] = useState(0);
    const [loading, setLoading] = useState(true);
    const [version, setVersion] = useState(0);
    // undefined: the dialog is closed, null: a new user is created
    const [edited, setEdited] = useState<User | null | undefined>(undefined);
    const [passwordUser, setPasswordUser] = useState<User | null>(null);
    const reload = useCallback(() => setVersion((value) => value + 1), []);

    useEffect(() => {
        let active = true;
        setLoading(true);
        const { search, ...rest } = query;
        core.users.list({ ...rest, ...(search ? { search } : {}) })
            .then((result) => {
                if (!active) return;
                setUsers([...result]);
                setCount(result.count);
                setLoading(false);
            })
            .catch((error: unknown) => {
                if (!active) return;
                // the last page may disappear after a removal
                if (query.page > 1) {
                    setQuery({ ...query, page: 1 });
                    return;
                }
                setLoading(false);
                showError('Could not get the users', error);
            });
        return () => {
            active = false;
        };
    }, [query, version]);

    const toggleLock = (user: User): void => {
        core.users.update(user.id, { is_active: !user.isActive })
            .then(reload)
            .catch((error: unknown) => showError(`Could not update the user ${user.username}`, error));
    };

    const remove = (user: User): void => {
        Modal.confirm({
            title: `Delete the user ${user.username}?`,
            content: 'Their projects and tasks stay, but lose their owner. This cannot be undone.',
            okText: 'Delete',
            okButtonProps: { danger: true },
            onOk: () => core.users.delete(user.id)
                .then(reload)
                .catch((error: unknown) => showError(`Could not delete the user ${user.username}`, error)),
        });
    };

    const columns = [
        {
            title: 'Username', dataIndex: 'username', key: 'username', sorter: true, defaultSortOrder: 'ascend' as const,
        },
        {
            title: 'Name',
            key: 'first_name',
            sorter: true,
            render: (_: unknown, user: User) => `${user.firstName} ${user.lastName}`.trim(),
        },
        { title: 'Email', dataIndex: 'email', key: 'email' },
        {
            title: 'Role',
            key: 'role',
            render: (_: unknown, user: User) => (user.groups ?? []).map((group) => <Tag key={group}>{group}</Tag>),
        },
        {
            title: 'Active',
            key: 'is_active',
            sorter: true,
            render: (_: unknown, user: User) => (user.isActive ? <Tag color='green'>Active</Tag> : <Tag>Locked</Tag>),
        },
        { title: 'Last login', key: 'lastLogin', render: (_: unknown, user: User) => formatDate(user.lastLogin) },
        { title: 'Joined', key: 'dateJoined', render: (_: unknown, user: User) => formatDate(user.dateJoined) },
        {
            title: 'Actions',
            key: 'actions',
            render: (_: unknown, user: User) => {
                const own = user.id === currentUserId;
                return (
                    <Space>
                        <CVATTooltip title='Edit'>
                            <Button aria-label='Edit' icon={<EditOutlined />} onClick={() => setEdited(user)} />
                        </CVATTooltip>
                        <CVATTooltip title='Set password'>
                            <Button
                                aria-label='Set password'
                                icon={<KeyOutlined />}
                                onClick={() => setPasswordUser(user)}
                            />
                        </CVATTooltip>
                        <CVATTooltip title={user.isActive ? 'Lock' : 'Unlock'}>
                            <Button
                                aria-label={user.isActive ? 'Lock' : 'Unlock'}
                                icon={user.isActive ? <LockOutlined /> : <UnlockOutlined />}
                                disabled={own}
                                onClick={() => toggleLock(user)}
                            />
                        </CVATTooltip>
                        <CVATTooltip title='Delete'>
                            <Button
                                danger
                                aria-label='Delete'
                                icon={<DeleteOutlined />}
                                disabled={own}
                                onClick={() => remove(user)}
                            />
                        </CVATTooltip>
                    </Space>
                );
            },
        },
    ];

    return (
        <div className='cvat-users-page'>
            <Title level={4}>Users</Title>
            <div className='cvat-users-page-top-bar'>
                <Input.Search
                    enterButton
                    allowClear
                    placeholder='Search ...'
                    onSearch={(search: string) => setQuery({ ...query, search, page: 1 })}
                />
                <Button type='primary' icon={<PlusOutlined />} onClick={() => setEdited(null)}>Create user</Button>
            </div>
            <Table
                rowKey='id'
                dataSource={users}
                columns={columns}
                loading={loading}
                scroll={{ x: true }}
                pagination={{
                    current: query.page, pageSize: query.pageSize, total: count, showSizeChanger: true,
                }}
                onChange={(pagination, _, sorter) => {
                    const { columnKey, order } = Array.isArray(sorter) ? sorter[0] : sorter;
                    setQuery({
                        ...query,
                        page: pagination.current ?? 1,
                        pageSize: pagination.pageSize ?? PAGE_SIZE,
                        sort: order ? `${order === 'descend' ? '-' : ''}${columnKey}` : 'username',
                    });
                }}
            />
            {edited !== undefined && (
                <UserDialog
                    user={edited}
                    own={edited?.id === currentUserId}
                    onClose={() => setEdited(undefined)}
                    onSaved={reload}
                />
            )}
            {passwordUser && <PasswordDialog user={passwordUser} onClose={() => setPasswordUser(null)} />}
        </div>
    );
}

export default function UsersPage(): JSX.Element {
    const user = useSelector((state: CombinedState) => state.auth.user);

    if (!user?.isSuperuser) {
        return (
            <Result
                status='403'
                title='You are not allowed to see this page'
                subTitle='Only an administrator can manage users'
                extra={<GoBackButton />}
            />
        );
    }

    return <UsersTable currentUserId={user.id} />;
}
