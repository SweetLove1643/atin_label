// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, {
    useCallback, useEffect, useMemo, useState,
} from 'react';
import { useDispatch, useSelector } from 'react-redux';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import { Col, Row } from 'antd/lib/grid';
import Pagination from 'antd/lib/pagination';
import Spin from 'antd/lib/spin';
import Typography from 'antd/lib/typography';
import message from 'antd/lib/message';
import notification from 'antd/lib/notification';

import {
    loadHubModelAsync,
    refreshHubStateAsync,
    toggleHubModelEnabledAsync,
    unloadHubModelAsync,
} from 'actions/models-actions';
import { HubModelRecord, ModelProviders } from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';
import dimensions from 'utils/dimensions';
import { shallowEqual, ThunkDispatch } from 'utils/redux';
import AddModelModal from './add-model-modal';
import DeleteModelModal from './delete-model-modal';
import DeployedModelsList from './deployed-models-list';
import EditModelModal from './edit-model-modal';
import EmptyListComponent from './empty-list';
import HubModelCard from './hub-model-card';
import HubModelDetailsModal from './hub-model-details-modal';
import {
    canRunModelInference,
    filterAndSortHubModels,
    HubModelSortField,
    HubModelStatusFilter,
    isAdminUser,
} from './hub-utils';
import { filterModels } from './model-list';
import ReplaceWeightsModal from './replace-weights-modal';
import TestModelModal from './test-model-modal';
import TopBar from './top-bar';

const { Text } = Typography;

function ModelsPageComponent(): JSX.Element {
    const dispatch = useDispatch<ThunkDispatch>();
    const {
        user,
        hub,
        interactors,
        detectors,
        trackers,
        reid,
    } = useSelector((state: CombinedState) => ({
        user: state.auth.user,
        hub: state.models.hub,
        interactors: state.models.interactors,
        detectors: state.models.detectors,
        trackers: state.models.trackers,
        reid: state.models.reid,
    }), shallowEqual);

    const isAdmin = isAdminUser(user);
    const canTest = canRunModelInference(user);

    const [search, setSearch] = useState('');
    const [statusFilter, setStatusFilter] = useState<HubModelStatusFilter>('all');
    const [taskFilter, setTaskFilter] = useState('all');
    const [sort, setSort] = useState<HubModelSortField>('name');
    const [page, setPage] = useState(1);
    const [pageSize, setPageSize] = useState(12);

    const [addOpen, setAddOpen] = useState(false);
    const [detailsModelName, setDetailsModelName] = useState<string | null>(null);
    const [editModelName, setEditModelName] = useState<string | null>(null);
    const [deleteModelName, setDeleteModelName] = useState<string | null>(null);
    const [weightsModalState, setWeightsModalState] = useState<{
        modelName: string;
        tab: 'weights' | 'versions';
    } | null>(null);
    const [testModelName, setTestModelName] = useState<string | null>(null);

    const handleRefresh = useCallback(() => {
        dispatch(refreshHubStateAsync(true));
    }, [dispatch]);

    useEffect(() => {
        handleRefresh();
    }, [handleRefresh]);

    const availableTasks = useMemo(
        () => Array.from(new Set(hub.models.map((m) => m.task).filter(Boolean))).sort(),
        [hub.models],
    );

    const filteredModels = useMemo(
        () => filterAndSortHubModels(hub.models, {
            search,
            statusFilter,
            taskFilter,
            sort,
        }),
        [hub.models, search, statusFilter, taskFilter, sort],
    );

    useEffect(() => {
        const totalPages = Math.max(1, Math.ceil(filteredModels.length / pageSize));
        if (page > totalPages) {
            setPage(1);
        }
    }, [filteredModels.length, page, pageSize]);

    const pagedModels = useMemo(
        () => filteredModels.slice((page - 1) * pageSize, page * pageSize),
        [filteredModels, page, pageSize],
    );

    const hubModelByName = useMemo(() => {
        const map = new Map<string, HubModelRecord>();
        hub.models.forEach((m) => map.set(m.name, m));
        return map;
    }, [hub.models]);

    // Preserve built-in/plugin models (e.g. SAM) if any are not already managed by Model Hub.
    const extraPluginModels = useMemo(() => {
        const combined = [...interactors, ...detectors, ...trackers, ...reid];
        const externalOnly = combined.filter((m) => (
            m.provider !== ModelProviders.CVAT && !hubModelByName.has(String(m.id))
        ));
        return filterModels(externalOnly, {
            page: 1,
            pageSize: Math.max(1, externalOnly.length),
            id: null,
            search: search || null,
            filter: null,
            sort: null,
        });
    }, [interactors, detectors, trackers, reid, hubModelByName, search]);

    const handleToggleLoad = useCallback(async (model: HubModelRecord) => {
        const result = await dispatch(
            model.loaded ? unloadHubModelAsync(model.name) : loadHubModelAsync(model.name),
        );
        if (result.ok) {
            message.success(model.loaded ? `Unloaded "${model.name}"` : `Loaded "${model.name}" into VRAM`);
        } else {
            notification.error({
                message: model.loaded ? `Could not unload "${model.name}"` : `Could not load "${model.name}"`,
                description: result.error,
            });
        }
    }, [dispatch]);

    const handleToggleEnabled = useCallback(async (model: HubModelRecord) => {
        const nextEnabled = !model.enabled;
        const result = await dispatch(toggleHubModelEnabledAsync(model.name, nextEnabled));
        if (result.ok) {
            message.success(nextEnabled ? `Enabled "${model.name}"` : `Disabled "${model.name}"`);
        } else {
            notification.error({
                message: `Could not ${nextEnabled ? 'enable' : 'disable'} "${model.name}"`,
                description: result.error,
            });
        }
    }, [dispatch]);

    const detailsModel = detailsModelName ? (hubModelByName.get(detailsModelName) || null) : null;
    const editModel = editModelName ? (hubModelByName.get(editModelName) || null) : null;
    const deleteModel = deleteModelName ? (hubModelByName.get(deleteModelName) || null) : null;
    const weightsModel = weightsModalState ? (hubModelByName.get(weightsModalState.modelName) || null) : null;
    const testModel = testModelName ? (hubModelByName.get(testModelName) || null) : null;

    let bodyContent: JSX.Element;
    if (hub.fetching && !hub.initialized) {
        bodyContent = (
            <div className='cvat-empty-models-list'>
                <Spin size='large' className='cvat-spinner' />
            </div>
        );
    } else if (!hub.available) {
        bodyContent = (
            <Row justify='center' className='cvat-resource-list-wrapper'>
                <Col {...dimensions}>
                    <Alert
                        type='error'
                        showIcon
                        message='Model Hub is not responding'
                        description={hub.error || 'Could not connect to the Model Hub service.'}
                        action={(
                            <Button size='small' onClick={handleRefresh}>
                                Retry
                            </Button>
                        )}
                    />
                </Col>
            </Row>
        );
    } else if (hub.error && hub.models.length === 0) {
        bodyContent = (
            <Row justify='center' className='cvat-resource-list-wrapper'>
                <Col {...dimensions}>
                    <Alert
                        type='error'
                        showIcon
                        message='Could not load models'
                        description={hub.error}
                        action={(
                            <Button size='small' onClick={handleRefresh}>
                                Retry
                            </Button>
                        )}
                    />
                </Col>
            </Row>
        );
    } else if (filteredModels.length === 0) {
        bodyContent = (
            <EmptyListComponent
                notFound={hub.models.length > 0}
                isAdmin={isAdmin}
                hubAvailable={hub.available}
                onAddModel={() => setAddOpen(true)}
            />
        );
    } else {
        bodyContent = (
            <>
                <Row justify='center' align='top' className='cvat-resource-list-wrapper'>
                    <Col {...dimensions} className='cvat-models-list cvat-resource-card-list'>
                        {hub.error && (
                            <Alert
                                type='warning'
                                showIcon
                                message='Could not refresh models'
                                description={hub.error}
                                action={(
                                    <Button size='small' onClick={handleRefresh}>
                                        Retry
                                    </Button>
                                )}
                                style={{ marginBottom: 12 }}
                            />
                        )}
                        <Row gutter={[12, 12]}>
                            {pagedModels.map((model) => (
                                <Col key={model.name} xs={24} sm={12} lg={8} xl={6}>
                                    <HubModelCard
                                        model={model}
                                        actionState={hub.modelActions[model.name]}
                                        isAdmin={isAdmin}
                                        canTest={canTest}
                                        onOpenDetails={(m) => setDetailsModelName(m.name)}
                                        onTest={(m) => setTestModelName(m.name)}
                                        onEdit={(m) => setEditModelName(m.name)}
                                        onToggleLoad={handleToggleLoad}
                                        onToggleEnabled={handleToggleEnabled}
                                        onReplaceWeights={(m) => setWeightsModalState({
                                            modelName: m.name,
                                            tab: 'weights',
                                        })}
                                        onOpenVersions={(m) => setWeightsModalState({
                                            modelName: m.name,
                                            tab: 'versions',
                                        })}
                                        onDelete={(m) => setDeleteModelName(m.name)}
                                    />
                                </Col>
                            ))}
                        </Row>

                        {extraPluginModels.length > 0 && (
                            <div className='cvat-models-extra-section'>
                                <Text strong className='cvat-models-extra-title'>
                                    Built-in &amp; plugin models
                                </Text>
                                <DeployedModelsList
                                    query={{
                                        page: 1,
                                        pageSize: extraPluginModels.length,
                                        id: null,
                                        search: null,
                                        filter: null,
                                        sort: null,
                                    }}
                                    models={extraPluginModels}
                                    totalCount={extraPluginModels.length}
                                    onChangePage={() => {}}
                                />
                            </div>
                        )}
                    </Col>
                </Row>
                <Row justify='center' align='middle' className='cvat-resource-pagination-wrapper'>
                    <Pagination
                        className='cvat-models-pagination'
                        current={page}
                        pageSize={pageSize}
                        total={filteredModels.length}
                        pageSizeOptions={[12, 24, 48, 96]}
                        showQuickJumper
                        showSizeChanger
                        onChange={(nextPage, nextSize) => {
                            setPage(nextPage);
                            setPageSize(nextSize);
                        }}
                    />
                </Row>
            </>
        );
    }

    return (
        <div className='cvat-models-page'>
            <TopBar
                search={search}
                statusFilter={statusFilter}
                taskFilter={taskFilter}
                availableTasks={availableTasks}
                sort={sort}
                isAdmin={isAdmin}
                systemInfo={hub.systemInfo}
                systemFetching={hub.systemFetching}
                systemError={hub.systemError}
                hubAvailable={hub.available}
                hubFetching={hub.fetching}
                onSearchChange={(val) => {
                    setSearch(val);
                    setPage(1);
                }}
                onStatusFilterChange={(val) => {
                    setStatusFilter(val);
                    setPage(1);
                }}
                onTaskFilterChange={(val) => {
                    setTaskFilter(val);
                    setPage(1);
                }}
                onSortChange={setSort}
                onRefresh={handleRefresh}
                onAddModel={() => setAddOpen(true)}
            />

            {bodyContent}

            <HubModelDetailsModal
                model={detailsModel}
                actionState={detailsModel ? hub.modelActions[detailsModel.name] : undefined}
                open={Boolean(detailsModel)}
                isAdmin={isAdmin}
                canTest={canTest}
                onClose={() => setDetailsModelName(null)}
                onTest={(m) => setTestModelName(m.name)}
                onEdit={(m) => setEditModelName(m.name)}
                onToggleLoad={handleToggleLoad}
                onToggleEnabled={handleToggleEnabled}
                onReplaceWeights={(m) => setWeightsModalState({ modelName: m.name, tab: 'weights' })}
                onOpenVersions={(m) => setWeightsModalState({ modelName: m.name, tab: 'versions' })}
                onDelete={(m) => setDeleteModelName(m.name)}
            />

            {isAdmin && (
                <>
                    <AddModelModal
                        open={addOpen}
                        systemInfo={hub.systemInfo}
                        onClose={() => setAddOpen(false)}
                        onCreated={(created, openTest) => {
                            if (openTest && canTest) {
                                setTestModelName(created.name);
                            }
                        }}
                    />
                    <EditModelModal
                        model={editModel}
                        open={Boolean(editModel)}
                        onClose={() => setEditModelName(null)}
                    />
                    <DeleteModelModal
                        model={deleteModel}
                        open={Boolean(deleteModel)}
                        onClose={() => setDeleteModelName(null)}
                    />
                    <ReplaceWeightsModal
                        model={weightsModel}
                        open={Boolean(weightsModel)}
                        initialTab={weightsModalState?.tab || 'weights'}
                        systemInfo={hub.systemInfo}
                        onClose={() => setWeightsModalState(null)}
                    />
                </>
            )}

            {canTest && (
                <TestModelModal
                    model={testModel}
                    open={Boolean(testModel)}
                    onClose={() => setTestModelName(null)}
                />
            )}
        </div>
    );
}

export { config as legacyModelsFilterConfig } from './models-filter-configuration';

export default React.memo(ModelsPageComponent);
