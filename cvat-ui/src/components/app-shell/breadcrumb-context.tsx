// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, {
    createContext, useContext, useEffect, useMemo, useState,
} from 'react';

export interface BreadcrumbResource {
    id: number;
    name?: string | null;
}

export interface BreadcrumbMeta {
    project?: BreadcrumbResource | null;
    task?: BreadcrumbResource | null;
}

interface BreadcrumbContextValue {
    meta: BreadcrumbMeta;
    setMeta: React.Dispatch<React.SetStateAction<BreadcrumbMeta>>;
}

const BreadcrumbContext = createContext<BreadcrumbContextValue>({
    meta: {},
    setMeta: () => {},
});

export function BreadcrumbProvider({ children }: { children: React.ReactNode }): JSX.Element {
    const [meta, setMeta] = useState<BreadcrumbMeta>({});
    const value = useMemo(() => ({ meta, setMeta }), [meta]);

    return (
        <BreadcrumbContext.Provider value={value}>
            {children}
        </BreadcrumbContext.Provider>
    );
}

export function useBreadcrumbContext(): BreadcrumbMeta {
    return useContext(BreadcrumbContext).meta;
}

export function useBreadcrumbMeta(nextMeta: BreadcrumbMeta): void {
    const { setMeta } = useContext(BreadcrumbContext);
    const projectId = nextMeta.project?.id ?? null;
    const projectName = nextMeta.project?.name ?? null;
    const taskId = nextMeta.task?.id ?? null;
    const taskName = nextMeta.task?.name ?? null;

    useEffect(() => {
        setMeta({
            project: projectId !== null ? { id: projectId, name: projectName } : null,
            task: taskId !== null ? { id: taskId, name: taskName } : null,
        });
    }, [projectId, projectName, taskId, taskName, setMeta]);

    useEffect(() => () => {
        setMeta({});
    }, [setMeta]);
}
