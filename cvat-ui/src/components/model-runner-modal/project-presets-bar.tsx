// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, {
    useCallback, useEffect, useMemo, useRef, useState,
} from 'react';
import { useSelector } from 'react-redux';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Checkbox from 'antd/lib/checkbox';
import Input from 'antd/lib/input';
import Popconfirm from 'antd/lib/popconfirm';
import Select from 'antd/lib/select';
import Space from 'antd/lib/space';
import Spin from 'antd/lib/spin';
import Tag from 'antd/lib/tag';
import Typography from 'antd/lib/typography';
import message from 'antd/lib/message';
import {
    DeleteOutlined,
    PlusOutlined,
    SaveOutlined,
    StarOutlined,
} from '@ant-design/icons';

import {
    getCore,
    MembershipRole,
    MLModel,
    Project,
    SerializedAutolabelPreset,
} from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';
import { useIsMounted } from 'utils/hooks';
import { shallowEqual } from 'utils/redux';
import { ServerMapping } from './labels-mapper';

const core = getCore();
const { Text } = Typography;

interface ProjectPresetsBarProps {
    projectId: number;
    models: MLModel[];
    currentModelId: string | null;
    currentThreshold: number | null;
    currentMapping: ServerMapping;
    currentConvMaskToPoly: boolean;
    currentCleanup: boolean;
    onApplyPreset: (preset: SerializedAutolabelPreset) => void;
}

export default function ProjectPresetsBar(props: Readonly<ProjectPresetsBarProps>): JSX.Element {
    const {
        projectId,
        models,
        currentModelId,
        currentThreshold,
        currentMapping,
        currentConvMaskToPoly,
        currentCleanup,
        onApplyPreset,
    } = props;

    const isMounted = useIsMounted();
    const {
        user,
        currentOrganization,
        currentRole,
        cachedProjects,
        modelsInitialized,
    } = useSelector((state: CombinedState) => ({
        user: state.auth.user,
        currentOrganization: state.organizations.current,
        currentRole: state.organizations.currentRole,
        cachedProjects: state.projects.current,
        modelsInitialized: state.models.initialized,
    }), shallowEqual);

    const [projectMeta, setProjectMeta] = useState<Project | null>(
        () => (cachedProjects || []).find((p) => p.id === projectId) || null,
    );
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [presets, setPresets] = useState<SerializedAutolabelPreset[]>([]);
    const [selectedPresetId, setSelectedPresetId] = useState<number | null>(null);
    const [missingModelWarning, setMissingModelWarning] = useState<string | null>(null);

    const [showSaveForm, setShowSaveForm] = useState(false);
    const [newPresetName, setNewPresetName] = useState('');
    const [newPresetDefault, setNewPresetDefault] = useState(true);
    const [mutating, setMutating] = useState(false);
    const [actionError, setActionError] = useState<string | null>(null);

    const autoAppliedProjectRef = useRef<number | null>(null);

    const isAdmin = Boolean(user?.groups?.includes('admin'));
    const hasUserPerm = Boolean(user?.groups?.some((g) => g === 'admin' || g === 'user'));
    const hasWorkerPerm = Boolean(user?.groups?.some((g) => ['admin', 'user', 'worker'].includes(g)));
    const isOrgMaintainer = Boolean(
        currentOrganization &&
        projectMeta?.organizationId === currentOrganization.id &&
        (currentRole === MembershipRole.OWNER || currentRole === MembershipRole.MAINTAINER) &&
        hasUserPerm,
    );
    const isProjectStaff = Boolean(
        user &&
        projectMeta &&
        (projectMeta.owner?.id === user.id || projectMeta.assignee?.id === user.id) &&
        hasWorkerPerm,
    );
    const canManagePresets = isAdmin || isOrgMaintainer || isProjectStaff;

    useEffect(() => {
        const fromCache = (cachedProjects || []).find((p) => p.id === projectId) || null;
        if (fromCache) {
            setProjectMeta(fromCache);
            return;
        }
        if (isAdmin) {
            return;
        }
        core.projects.get({
            page: 1,
            pageSize: 1,
            filter: JSON.stringify({ and: [{ '==': [{ var: 'id' }, projectId] }] }),
        }).then(([proj]: Project[]) => {
            if (isMounted() && proj) {
                setProjectMeta(proj);
            }
        }).catch(() => {
            // Permission check falls back safely to read-only if project metadata cannot be fetched.
        });
    }, [projectId, cachedProjects, isAdmin, isMounted]);

    const fetchPresets = useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            const list = await core.lambda.presets.list({ projectId });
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
    }, [projectId, isMounted]);

    useEffect(() => {
        autoAppliedProjectRef.current = null;
        setSelectedPresetId(null);
        setMissingModelWarning(null);
        setShowSaveForm(false);
        setActionError(null);
        fetchPresets();
    }, [fetchPresets]);

    const applyPresetSafe = useCallback((preset: SerializedAutolabelPreset) => {
        setSelectedPresetId(preset.id);
        const matchingModel = models.find((m) => String(m.id) === preset.function_id);
        if (!matchingModel) {
            setMissingModelWarning(
                `Preset "${preset.name}" references model "${preset.function_id}", ` +
                'which is currently unavailable or disabled.',
            );
            return;
        }
        setMissingModelWarning(null);
        onApplyPreset(preset);
    }, [models, onApplyPreset]);

    useEffect(() => {
        if (!modelsInitialized || loading || error || autoAppliedProjectRef.current === projectId) {
            return;
        }
        if (presets.length === 0) {
            autoAppliedProjectRef.current = projectId;
            return;
        }
        const defaultPreset = presets.find((p) => p.is_default);
        if (defaultPreset && currentModelId === null) {
            autoAppliedProjectRef.current = projectId;
            applyPresetSafe(defaultPreset);
        } else {
            autoAppliedProjectRef.current = projectId;
        }
    }, [modelsInitialized, loading, error, presets, projectId, currentModelId, applyPresetSafe]);

    const selectedPreset = useMemo(
        () => presets.find((p) => p.id === selectedPresetId) || null,
        [presets, selectedPresetId],
    );

    const handleCreatePreset = async (): Promise<void> => {
        if (!currentModelId) {
            return;
        }
        const trimmedName = newPresetName.trim();
        if (!trimmedName) {
            setActionError('Preset name is required.');
            return;
        }

        setMutating(true);
        setActionError(null);
        try {
            const created = await core.lambda.presets.create({
                project_id: projectId,
                name: trimmedName,
                function_id: currentModelId,
                threshold: currentThreshold,
                mapping: currentMapping,
                conv_mask_to_poly: currentConvMaskToPoly,
                cleanup: currentCleanup,
                is_default: newPresetDefault,
            });
            if (!isMounted()) {
                return;
            }
            setShowSaveForm(false);
            setNewPresetName('');
            setSelectedPresetId(created.id);
            await fetchPresets();
            message.success(`Saved preset "${created.name}"`);
        } catch (err) {
            if (isMounted()) {
                setActionError(err instanceof Error ? err.message : String(err));
            }
        } finally {
            if (isMounted()) {
                setMutating(false);
            }
        }
    };

    const handleUpdateSelected = async (): Promise<void> => {
        if (!selectedPreset || !currentModelId) {
            return;
        }
        setMutating(true);
        setActionError(null);
        try {
            const updated = await core.lambda.presets.update(selectedPreset.id, {
                function_id: currentModelId,
                threshold: currentThreshold,
                mapping: currentMapping,
                conv_mask_to_poly: currentConvMaskToPoly,
                cleanup: currentCleanup,
            });
            if (!isMounted()) {
                return;
            }
            await fetchPresets();
            message.success(`Updated preset "${updated.name}"`);
        } catch (err) {
            if (isMounted()) {
                setActionError(err instanceof Error ? err.message : String(err));
            }
        } finally {
            if (isMounted()) {
                setMutating(false);
            }
        }
    };

    const handleSetDefault = async (): Promise<void> => {
        if (!selectedPreset) {
            return;
        }
        setMutating(true);
        setActionError(null);
        try {
            await core.lambda.presets.update(selectedPreset.id, { is_default: true });
            if (!isMounted()) {
                return;
            }
            await fetchPresets();
            message.success(`"${selectedPreset.name}" is now the default project preset`);
        } catch (err) {
            if (isMounted()) {
                setActionError(err instanceof Error ? err.message : String(err));
            }
        } finally {
            if (isMounted()) {
                setMutating(false);
            }
        }
    };

    const handleDeleteSelected = async (): Promise<void> => {
        if (!selectedPreset) {
            return;
        }
        setMutating(true);
        setActionError(null);
        try {
            await core.lambda.presets.delete(selectedPreset.id);
            if (!isMounted()) {
                return;
            }
            setSelectedPresetId(null);
            setMissingModelWarning(null);
            await fetchPresets();
            message.success(`Deleted preset "${selectedPreset.name}"`);
        } catch (err) {
            if (isMounted()) {
                setActionError(err instanceof Error ? err.message : String(err));
            }
        } finally {
            if (isMounted()) {
                setMutating(false);
            }
        }
    };

    return (
        <div className='cvat-project-presets-bar'>
            <div className='cvat-project-presets-header'>
                <Text strong>Project preset</Text>
                {loading && <Spin size='small' />}
            </div>

            {error && (
                <Alert
                    type='error'
                    showIcon
                    message='Could not load project presets'
                    description={error}
                    action={<Button size='small' onClick={fetchPresets}>Retry</Button>}
                />
            )}

            {!error && (
                <Space direction='vertical' size='small' style={{ width: '100%' }}>
                    <div className='cvat-project-presets-select-row'>
                        <Select<number>
                            allowClear
                            loading={loading}
                            placeholder={presets.length ? 'Choose a project preset...' : 'No presets saved yet'}
                            value={selectedPresetId ?? undefined}
                            onChange={(val) => {
                                if (val === undefined) {
                                    setSelectedPresetId(null);
                                    setMissingModelWarning(null);
                                    return;
                                }
                                const found = presets.find((p) => p.id === val);
                                if (found) {
                                    applyPresetSafe(found);
                                }
                            }}
                            style={{ flex: 1 }}
                            options={presets.map((preset) => ({
                                value: preset.id,
                                label: (
                                    <Space size='small'>
                                        <span>{preset.name}</span>
                                        {preset.is_default && <Tag color='blue'>Default</Tag>}
                                    </Space>
                                ),
                            }))}
                        />
                    </div>

                    {!loading && presets.length === 0 && (
                        <Text type='secondary'>
                            {canManagePresets ?
                                'Select a model and mapping, then save a preset for the team.' :
                                'No presets saved for this project yet.'}
                        </Text>
                    )}

                    {missingModelWarning && (
                        <Alert type='warning' showIcon message={missingModelWarning} />
                    )}

                    {actionError && (
                        <Alert type='error' showIcon message={actionError} />
                    )}

                    {canManagePresets && (
                        <Space size='small' wrap>
                            <Button
                                size='small'
                                icon={<PlusOutlined />}
                                disabled={!currentModelId || mutating}
                                onClick={() => {
                                    setShowSaveForm((prev) => !prev);
                                    setActionError(null);
                                }}
                            >
                                Save new
                            </Button>

                            {selectedPreset && (
                                <>
                                    <Button
                                        size='small'
                                        icon={<SaveOutlined />}
                                        loading={mutating}
                                        disabled={!currentModelId}
                                        onClick={handleUpdateSelected}
                                    >
                                        Update
                                    </Button>
                                    {!selectedPreset.is_default && (
                                        <Button
                                            size='small'
                                            icon={<StarOutlined />}
                                            loading={mutating}
                                            onClick={handleSetDefault}
                                        >
                                            Set default
                                        </Button>
                                    )}
                                    <Popconfirm
                                        title={`Delete preset "${selectedPreset.name}"?`}
                                        onConfirm={handleDeleteSelected}
                                        okText='Delete'
                                        okButtonProps={{ danger: true }}
                                    >
                                        <Button
                                            size='small'
                                            danger
                                            icon={<DeleteOutlined />}
                                            loading={mutating}
                                        >
                                            Delete
                                        </Button>
                                    </Popconfirm>
                                </>
                            )}
                        </Space>
                    )}

                    {canManagePresets && showSaveForm && (
                        <div className='cvat-project-presets-save-form'>
                            <Input
                                size='small'
                                placeholder='Preset name (e.g. Person Default)'
                                value={newPresetName}
                                onChange={(e) => setNewPresetName(e.target.value)}
                            />
                            <div className='cvat-project-presets-save-actions'>
                                <Checkbox
                                    checked={newPresetDefault}
                                    onChange={(e) => setNewPresetDefault(e.target.checked)}
                                >
                                    Set as default
                                </Checkbox>
                                <Space size='small'>
                                    <Button
                                        size='small'
                                        onClick={() => setShowSaveForm(false)}
                                    >
                                        Cancel
                                    </Button>
                                    <Button
                                        size='small'
                                        type='primary'
                                        loading={mutating}
                                        onClick={handleCreatePreset}
                                    >
                                        Save
                                    </Button>
                                </Space>
                            </div>
                        </div>
                    )}
                </Space>
            )}
        </div>
    );
}
