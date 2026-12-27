// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useCallback, useEffect, useState } from 'react';
import { useSelector } from 'react-redux';
import dayjs from 'dayjs';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Divider from 'antd/lib/divider';
import Empty from 'antd/lib/empty';
import Popconfirm from 'antd/lib/popconfirm';
import Space from 'antd/lib/space';
import Spin from 'antd/lib/spin';
import Tag from 'antd/lib/tag';
import Typography from 'antd/lib/typography';
import message from 'antd/lib/message';
import {
    DeleteOutlined,
    ReloadOutlined,
    StarOutlined,
} from '@ant-design/icons';

import {
    getCore,
    MembershipRole,
    Project,
    SerializedAutolabelPreset,
} from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';
import { useIsMounted } from 'utils/hooks';
import { shallowEqual } from 'utils/redux';

const core = getCore();
const { Text } = Typography;

interface AutolabelPresetsSectionProps {
    project: Project;
}

export default function AutolabelPresetsSection(
    props: Readonly<AutolabelPresetsSectionProps>,
): JSX.Element {
    const { project } = props;
    const isMounted = useIsMounted();

    const {
        user,
        currentOrganization,
        currentRole,
    } = useSelector((state: CombinedState) => ({
        user: state.auth.user,
        currentOrganization: state.organizations.current,
        currentRole: state.organizations.currentRole,
    }), shallowEqual);

    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [presets, setPresets] = useState<SerializedAutolabelPreset[]>([]);
    const [busyPresetId, setBusyPresetId] = useState<number | null>(null);
    const [actionError, setActionError] = useState<string | null>(null);

    const isAdmin = Boolean(user?.groups?.includes('admin'));
    const hasUserPerm = Boolean(user?.groups?.some((g) => g === 'admin' || g === 'user'));
    const hasWorkerPerm = Boolean(user?.groups?.some((g) => ['admin', 'user', 'worker'].includes(g)));
    const isOrgMaintainer = Boolean(
        currentOrganization &&
        project.organizationId === currentOrganization.id &&
        (currentRole === MembershipRole.OWNER || currentRole === MembershipRole.MAINTAINER) &&
        hasUserPerm,
    );
    const isProjectStaff = Boolean(
        user &&
        (project.owner?.id === user.id || project.assignee?.id === user.id) &&
        hasWorkerPerm,
    );
    const canEditProject = isAdmin || isOrgMaintainer || isProjectStaff;

    const fetchPresets = useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            const list = await core.lambda.presets.list({ projectId: project.id });
            if (isMounted()) {
                setPresets(Array.from(list));
            }
        } catch (err) {
            if (isMounted()) {
                setError(err instanceof Error ? err.message : String(err));
            }
        } finally {
            if (isMounted()) {
                setLoading(false);
            }
        }
    }, [project.id, isMounted]);

    useEffect(() => {
        fetchPresets();
    }, [fetchPresets]);

    const handleSetDefault = async (preset: SerializedAutolabelPreset): Promise<void> => {
        setBusyPresetId(preset.id);
        setActionError(null);
        try {
            await core.lambda.presets.update(preset.id, { is_default: true });
            if (isMounted()) {
                await fetchPresets();
                message.success(`"${preset.name}" is now the default preset`);
            }
        } catch (err) {
            if (isMounted()) {
                setActionError(err instanceof Error ? err.message : String(err));
            }
        } finally {
            if (isMounted()) {
                setBusyPresetId(null);
            }
        }
    };

    const handleDelete = async (preset: SerializedAutolabelPreset): Promise<void> => {
        setBusyPresetId(preset.id);
        setActionError(null);
        try {
            await core.lambda.presets.delete(preset.id);
            if (isMounted()) {
                await fetchPresets();
                message.success(`Deleted preset "${preset.name}"`);
            }
        } catch (err) {
            if (isMounted()) {
                setActionError(err instanceof Error ? err.message : String(err));
            }
        } finally {
            if (isMounted()) {
                setBusyPresetId(null);
            }
        }
    };

    return (
        <div className='cvat-project-autolabel-presets'>
            <Divider />
            <div className='cvat-project-autolabel-presets-header'>
                <Space size='small'>
                    <Text strong>Autolabel presets</Text>
                    <Text type='secondary'>
                        Saved in project for Automatic annotation and editor AI tools
                    </Text>
                </Space>
                <Button
                    size='small'
                    icon={<ReloadOutlined />}
                    loading={loading}
                    onClick={fetchPresets}
                >
                    Refresh
                </Button>
            </div>

            {actionError && (
                <Alert
                    type='error'
                    showIcon
                    message={actionError}
                    style={{ marginBottom: 8 }}
                />
            )}

            {loading && presets.length === 0 && (
                <div className='cvat-project-autolabel-presets-loading'>
                    <Spin size='small' />
                </div>
            )}

            {!loading && error && (
                <Alert
                    type='error'
                    showIcon
                    message='Could not load autolabel presets'
                    description={error}
                    action={<Button size='small' onClick={fetchPresets}>Retry</Button>}
                />
            )}

            {!loading && !error && presets.length === 0 && (
                <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description='No autolabel presets saved for this project yet. Save presets from the Automatic annotation dialog.'
                />
            )}

            {!error && presets.length > 0 && (
                <div className='cvat-project-autolabel-presets-list'>
                    {presets.map((preset) => {
                        const mappedCount = Object.keys(preset.mapping || {}).length;
                        const isBusy = busyPresetId === preset.id;
                        return (
                            <div key={preset.id} className='cvat-project-autolabel-preset-row'>
                                <div className='cvat-project-autolabel-preset-info'>
                                    <Space size='small' wrap>
                                        <Text strong>{preset.name}</Text>
                                        {preset.is_default && <Tag color='blue'>Default</Tag>}
                                        <Tag>{preset.function_id}</Tag>
                                        <Tag>{`Conf: ${preset.threshold ?? 'default'}`}</Tag>
                                        <Tag>{`Mapped labels: ${mappedCount}`}</Tag>
                                        {preset.conv_mask_to_poly && <Tag>Masks → Poly</Tag>}
                                        {preset.cleanup && <Tag>Cleanup</Tag>}
                                    </Space>
                                    <Text type='secondary'>
                                        {preset.updated_by?.username ? (
                                            `Updated by ${preset.updated_by.username} · ` +
                                            `${dayjs(preset.updated_date).fromNow()}`
                                        ) : (
                                            `Updated ${dayjs(preset.updated_date).fromNow()}`
                                        )}
                                    </Text>
                                </div>

                                {canEditProject && (
                                    <Space size='small'>
                                        {!preset.is_default && (
                                            <Button
                                                size='small'
                                                icon={<StarOutlined />}
                                                loading={isBusy}
                                                disabled={busyPresetId !== null}
                                                onClick={() => handleSetDefault(preset)}
                                            >
                                                Set default
                                            </Button>
                                        )}
                                        <Popconfirm
                                            title={`Delete preset "${preset.name}"?`}
                                            onConfirm={() => handleDelete(preset)}
                                            okText='Delete'
                                            okButtonProps={{ danger: true }}
                                        >
                                            <Button
                                                size='small'
                                                danger
                                                icon={<DeleteOutlined />}
                                                loading={isBusy}
                                                disabled={busyPresetId !== null}
                                            >
                                                Delete
                                            </Button>
                                        </Popconfirm>
                                    </Space>
                                )}
                            </div>
                        );
                    })}
                </div>
            )}
        </div>
    );
}
