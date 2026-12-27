// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useMemo } from 'react';
import { useSelector } from 'react-redux';
import { matchPath, useLocation } from 'react-router';
import { Link } from 'react-router-dom';
import Breadcrumb from 'antd/lib/breadcrumb';
import type { ItemType } from 'antd/lib/breadcrumb/Breadcrumb';

import { Job, Project, Task } from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';
import { shallowEqual } from 'utils/redux';
import { useBreadcrumbContext } from './breadcrumb-context';

interface CrumbSpec {
    label: string;
    to?: string;
}

function buildCrumbItems(specs: CrumbSpec[]): ItemType[] {
    return specs.map((spec, index) => {
        const isLast = index === specs.length - 1;
        if (isLast || !spec.to) {
            return {
                key: `${index}-${spec.label}`,
                title: <span className='cvat-breadcrumb-current'>{spec.label}</span>,
            };
        }

        return {
            key: `${index}-${spec.label}`,
            title: <Link to={spec.to}>{spec.label}</Link>,
        };
    });
}

function formatProjectLabel(id: number, name?: string | null): string {
    return name || `Project #${id}`;
}

function formatTaskLabel(id: number, name?: string | null): string {
    return name || `Task #${id}`;
}

function AppBreadcrumbs(): JSX.Element {
    const location = useLocation();
    const contextMeta = useBreadcrumbContext();
    const { jobInstance, projects, tasks } = useSelector((state: CombinedState) => ({
        jobInstance: state.annotation.job.instance as Job | null | undefined,
        projects: state.projects.current as Project[],
        tasks: state.tasks.current as Task[],
    }), shallowEqual);

    const items = useMemo((): ItemType[] => {
        const { pathname, search } = location;

        if (pathname === '/') {
            return buildCrumbItems([{ label: 'My work' }]);
        }

        const jobMatch = matchPath<{ tid: string; jid: string }>(pathname, {
            path: '/tasks/:tid/jobs/:jid',
            exact: true,
        });
        if (jobMatch) {
            const taskId = Number(jobMatch.params.tid);
            const jobId = Number(jobMatch.params.jid);
            const activeJob = jobInstance && jobInstance.id === jobId ? jobInstance : null;
            const taskFromList = tasks.find((task) => task.id === taskId);
            const projectId = activeJob?.projectId ?? taskFromList?.projectId ?? null;
            const projectName = activeJob?.projectName ?? taskFromList?.projectName ??
                projects.find((project) => project.id === projectId)?.name ?? null;
            const taskName = activeJob?.taskName ?? taskFromList?.name ?? null;

            const specs: CrumbSpec[] = [];
            if (projectId) {
                specs.push({ label: 'Projects', to: '/projects' });
                specs.push({ label: formatProjectLabel(projectId, projectName), to: `/projects/${projectId}` });
            } else {
                specs.push({ label: 'Tasks', to: '/tasks' });
            }
            specs.push({ label: formatTaskLabel(taskId, taskName), to: `/tasks/${taskId}` });
            specs.push({ label: `Job #${jobId}` });
            return buildCrumbItems(specs);
        }

        const createJobMatch = matchPath<{ id: string }>(pathname, {
            path: '/tasks/:id/jobs/create',
            exact: true,
        });
        if (createJobMatch) {
            const taskId = Number(createJobMatch.params.id);
            const taskFromList = tasks.find((task) => task.id === taskId);
            const taskName = (contextMeta.task?.id === taskId ? contextMeta.task.name : null) ??
                taskFromList?.name ?? null;
            const projectId = contextMeta.project?.id ?? taskFromList?.projectId ?? null;
            const projectName = contextMeta.project?.name ?? taskFromList?.projectName ??
                projects.find((project) => project.id === projectId)?.name ?? null;

            const specs: CrumbSpec[] = [];
            if (projectId) {
                specs.push({ label: 'Projects', to: '/projects' });
                specs.push({ label: formatProjectLabel(projectId, projectName), to: `/projects/${projectId}` });
            } else {
                specs.push({ label: 'Tasks', to: '/tasks' });
            }
            specs.push({ label: formatTaskLabel(taskId, taskName), to: `/tasks/${taskId}` });
            specs.push({ label: 'Add job' });
            return buildCrumbItems(specs);
        }

        const taskGuideMatch = matchPath<{ id: string }>(pathname, {
            path: '/tasks/:id/guide',
            exact: true,
        });
        if (taskGuideMatch) {
            const taskId = Number(taskGuideMatch.params.id);
            const taskFromList = tasks.find((task) => task.id === taskId);
            const taskName = (contextMeta.task?.id === taskId ? contextMeta.task.name : null) ??
                taskFromList?.name ?? null;
            const projectId = contextMeta.project?.id ?? taskFromList?.projectId ?? null;
            const projectName = contextMeta.project?.name ?? taskFromList?.projectName ??
                projects.find((project) => project.id === projectId)?.name ?? null;

            const specs: CrumbSpec[] = [];
            if (projectId) {
                specs.push({ label: 'Projects', to: '/projects' });
                specs.push({ label: formatProjectLabel(projectId, projectName), to: `/projects/${projectId}` });
            } else {
                specs.push({ label: 'Tasks', to: '/tasks' });
            }
            specs.push({ label: formatTaskLabel(taskId, taskName), to: `/tasks/${taskId}` });
            specs.push({ label: 'Annotation guide' });
            return buildCrumbItems(specs);
        }

        if (matchPath(pathname, { path: '/tasks/create', exact: true })) {
            const queryProjectId = Number(new URLSearchParams(search).get('projectId'));
            if (Number.isInteger(queryProjectId) && queryProjectId > 0) {
                const projectName = projects.find((project) => project.id === queryProjectId)?.name ?? null;
                return buildCrumbItems([
                    { label: 'Projects', to: '/projects' },
                    { label: formatProjectLabel(queryProjectId, projectName), to: `/projects/${queryProjectId}` },
                    { label: 'Create task' },
                ]);
            }
            return buildCrumbItems([
                { label: 'Tasks', to: '/tasks' },
                { label: 'Create task' },
            ]);
        }

        const taskMatch = matchPath<{ id: string }>(pathname, {
            path: '/tasks/:id',
            exact: true,
        });
        if (taskMatch) {
            const taskId = Number(taskMatch.params.id);
            const taskFromList = tasks.find((task) => task.id === taskId);
            const taskName = (contextMeta.task?.id === taskId ? contextMeta.task.name : null) ??
                taskFromList?.name ?? null;
            const projectId = contextMeta.project?.id ?? taskFromList?.projectId ?? null;
            const projectName = contextMeta.project?.name ?? taskFromList?.projectName ??
                projects.find((project) => project.id === projectId)?.name ?? null;

            const specs: CrumbSpec[] = [];
            if (projectId) {
                specs.push({ label: 'Projects', to: '/projects' });
                specs.push({ label: formatProjectLabel(projectId, projectName), to: `/projects/${projectId}` });
            } else {
                specs.push({ label: 'Tasks', to: '/tasks' });
            }
            specs.push({ label: formatTaskLabel(taskId, taskName) });
            return buildCrumbItems(specs);
        }

        if (matchPath(pathname, { path: '/tasks', exact: true })) {
            return buildCrumbItems([{ label: 'Tasks' }]);
        }

        const projectGuideMatch = matchPath<{ id: string }>(pathname, {
            path: '/projects/:id/guide',
            exact: true,
        });
        if (projectGuideMatch) {
            const projectId = Number(projectGuideMatch.params.id);
            const projectName = (contextMeta.project?.id === projectId ? contextMeta.project.name : null) ??
                projects.find((project) => project.id === projectId)?.name ?? null;
            return buildCrumbItems([
                { label: 'Projects', to: '/projects' },
                { label: formatProjectLabel(projectId, projectName), to: `/projects/${projectId}` },
                { label: 'Annotation guide' },
            ]);
        }

        if (matchPath(pathname, { path: '/projects/create', exact: true })) {
            return buildCrumbItems([
                { label: 'Projects', to: '/projects' },
                { label: 'Create project' },
            ]);
        }

        const projectMatch = matchPath<{ id: string }>(pathname, {
            path: '/projects/:id',
            exact: true,
        });
        if (projectMatch) {
            const projectId = Number(projectMatch.params.id);
            const projectName = (contextMeta.project?.id === projectId ? contextMeta.project.name : null) ??
                projects.find((project) => project.id === projectId)?.name ?? null;
            return buildCrumbItems([
                { label: 'Projects', to: '/projects' },
                { label: formatProjectLabel(projectId, projectName) },
            ]);
        }

        if (matchPath(pathname, { path: '/projects', exact: true })) {
            return buildCrumbItems([{ label: 'Projects' }]);
        }

        if (matchPath(pathname, { path: '/jobs', exact: true })) {
            return buildCrumbItems([{ label: 'Jobs' }]);
        }

        if (matchPath(pathname, { path: '/models', exact: false })) {
            return buildCrumbItems([{ label: 'Models' }]);
        }

        if (matchPath(pathname, { path: '/requests', exact: true })) {
            return buildCrumbItems([{ label: 'Requests' }]);
        }

        if (matchPath(pathname, { path: '/import-from-cvat', exact: true })) {
            return buildCrumbItems([{ label: 'Import from CVAT' }]);
        }

        const updateStorageMatch = matchPath<{ id: string }>(pathname, {
            path: '/cloudstorages/update/:id',
            exact: true,
        });
        if (updateStorageMatch) {
            return buildCrumbItems([
                { label: 'Storage', to: '/cloudstorages' },
                { label: `Cloud storage #${updateStorageMatch.params.id}` },
            ]);
        }

        if (matchPath(pathname, { path: '/cloudstorages/create', exact: true })) {
            return buildCrumbItems([
                { label: 'Storage', to: '/cloudstorages' },
                { label: 'Attach cloud storage' },
            ]);
        }

        if (matchPath(pathname, { path: '/cloudstorages', exact: true })) {
            return buildCrumbItems([{ label: 'Storage' }]);
        }

        if (matchPath(pathname, { path: '/organizations/create', exact: true })) {
            return buildCrumbItems([
                { label: 'Organization', to: '/organization' },
                { label: 'Create' },
            ]);
        }

        if (matchPath(pathname, { path: '/organization', exact: true })) {
            return buildCrumbItems([{ label: 'Organization' }]);
        }

        if (matchPath(pathname, { path: '/invitations', exact: true })) {
            return buildCrumbItems([{ label: 'Invitations' }]);
        }

        if (matchPath(pathname, { path: '/profile', exact: true })) {
            return buildCrumbItems([{ label: 'Profile' }]);
        }

        return buildCrumbItems([{ label: 'My work', to: '/' }]);
    }, [location, contextMeta, jobInstance, projects, tasks]);

    return (
        <Breadcrumb className='cvat-app-breadcrumbs' separator='›' items={items} />
    );
}

export default React.memo(AppBreadcrumbs);
