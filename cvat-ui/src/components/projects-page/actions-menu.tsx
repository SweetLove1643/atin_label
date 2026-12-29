// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useCallback } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { shallowEqual } from 'utils/redux';
import Dropdown from 'antd/lib/dropdown';
import Modal from 'antd/lib/modal';

import { Project, User } from 'cvat-core-wrapper';
import { useDropdownEditField, usePlugins } from 'utils/hooks';
import { CombinedState } from 'reducers';
import { deleteProjectAsync, updateProjectAsync } from 'actions/projects-actions';
import { exportActions } from 'actions/export-actions';
import { importActions } from 'actions/import-actions';
import UserSelector from 'components/task-page/user-selector';

import { makeBulkOperationAsync } from 'actions/bulk-actions';
import ProjectActionsItems from './actions-menu-items';

interface Props {
    projectInstance: Project;
    triggerElement: JSX.Element;
    dropdownTrigger?: ('click' | 'hover' | 'contextMenu')[];
    onUpdateProject?: (project: Project) => Promise<Project>;
}

function ProjectActionsComponent(props: Readonly<Props>): JSX.Element {
    const {
        projectInstance, triggerElement, dropdownTrigger, onUpdateProject,
    } = props;

    const dispatch = useDispatch();
    const pluginActions = usePlugins((state: CombinedState) => state.plugins.components.projectActions.items, props);

    const {
        selectedIds,
        currentProjects,
    } = useSelector((state: CombinedState) => ({
        selectedIds: state.projects.selected,
        currentProjects: state.projects.current,
    }), shallowEqual);

    const isBulkMode = selectedIds.length > 1;
    const isExportDatasetDisabled = isBulkMode &&
        new Set(
            currentProjects
                .filter((project) => selectedIds.includes(project.id))
                .map((project) => project.dimension),
        ).size > 1;
    const {
        dropdownOpen,
        editField,
        startEditField,
        stopEditField,
        onOpenChange,
        onMenuClick,
    } = useDropdownEditField();

    const onExportDataset = useCallback(() => {
        dispatch(exportActions.openExportDatasetModal(projectInstance));
    }, [projectInstance]);

    const onImportDataset = useCallback(() => {
        dispatch(importActions.openImportDatasetModal(projectInstance));
    }, [projectInstance]);

    const onBackupProject = useCallback(() => {
        dispatch(exportActions.openExportBackupModal(projectInstance));
    }, [projectInstance]);

    const collectObjectsForBulkUpdate = useCallback((): Project[] => {
        const projectIdsToUpdate = selectedIds.includes(projectInstance.id) ? selectedIds : [projectInstance.id];
        const projectsToUpdate = selectedIds.includes(projectInstance.id) ?
            currentProjects.filter((project) => projectIdsToUpdate.includes(project.id)) : [projectInstance];
        return projectsToUpdate;
    }, [selectedIds, currentProjects, projectInstance]);

    const onUpdateProjectAssignee = useCallback((assignee: User | null) => {
        stopEditField();

        if (onUpdateProject) {
            // details page
            projectInstance.assignee = assignee;
            onUpdateProject(projectInstance);
        } else {
            const projectsToUpdate = collectObjectsForBulkUpdate()
                .filter((project) => project.assignee?.id !== assignee?.id);

            if (projectsToUpdate.length === 0) {
                return;
            }

            dispatch(makeBulkOperationAsync(
                projectsToUpdate,
                async (project) => {
                    // eslint-disable-next-line no-param-reassign
                    project.assignee = assignee;
                    await dispatch(updateProjectAsync(project));
                },
                (project, idx, total) => `Updating assignee for project #${project.id} (${idx + 1}/${total})`,
            ));
        }
    }, [projectInstance, stopEditField, dispatch, collectObjectsForBulkUpdate, onUpdateProject]);

    const onDeleteProject = useCallback((): void => {
        const projectsToDelete = currentProjects.filter((project) => selectedIds.includes(project.id));
        Modal.confirm({
            title: isBulkMode ?
                `Delete ${projectsToDelete.length} selected projects` :
                `The project ${projectInstance.id} will be deleted`,
            content: isBulkMode ?
                'All related data (images, annotations) for all selected projects will be lost. Continue?' :
                'All related data (images, annotations) will be lost. Continue?',
            className: 'cvat-modal-confirm-remove-project',
            onOk: () => {
                dispatch(makeBulkOperationAsync<Project>(
                    projectsToDelete.length ? projectsToDelete : [projectInstance],
                    async (project) => {
                        await dispatch(deleteProjectAsync(project));
                    },
                    (project, idx, total) => `Deleting project #${project.id} (${idx + 1}/${total})`,
                ));
            },
            okButtonProps: {
                type: 'primary',
                danger: true,
            },
            okText: isBulkMode ? 'Delete selected' : 'Delete',
        });
    }, [projectInstance, currentProjects, selectedIds, isBulkMode]);
    let menuItems;
    if (editField) {
        const fieldSelectors: Record<string, JSX.Element> = {
            assignee: (
                <UserSelector
                    value={isBulkMode ? null : projectInstance.assignee}
                    onSelect={onUpdateProjectAssignee}
                />
            ),
        };
        menuItems = [{
            key: `${editField}-selector`,
            label: fieldSelectors[editField],
        }];
    } else {
        menuItems = ProjectActionsItems({
            startEditField,
            pluginActions,
            onExportDataset,
            onImportDataset,
            onBackupProject,
            onDeleteProject,
            selectedIds,
            isExportDatasetDisabled,
        }, props);
    }

    return (
        <Dropdown
            destroyPopupOnHide
            trigger={dropdownTrigger || ['click']}
            open={dropdownOpen}
            onOpenChange={onOpenChange}
            menu={{
                selectable: false,
                className: 'cvat-project-actions-menu',
                items: menuItems,
                onClick: onMenuClick,
            }}
        >
            {triggerElement}
        </Dropdown>
    );
}

export default React.memo(ProjectActionsComponent);
