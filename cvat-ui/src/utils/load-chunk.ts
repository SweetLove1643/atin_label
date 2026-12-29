// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';

// Thrown when a part of the application cannot be downloaded.
// The usual reason is an update of the application: files of the previous build do not exist any more.
export class ChunkLoadError extends Error {
    constructor(reason: unknown) {
        super(
            'Could not load a part of the application. It may have been updated or the network is unavailable. ' +
            'Please, reload the page.',
        );
        this.name = 'ChunkLoadError';
        console.error(reason);
    }
}

export async function loadChunk<T>(load: () => Promise<T>): Promise<T> {
    try {
        return await load();
    } catch (error: unknown) {
        if (error instanceof Error && error.name === 'ChunkLoadError') {
            throw new ChunkLoadError(error);
        }
        // an exception inside the loaded module is a program error, do not hide it
        throw error;
    }
}

export function lazyComponent<T extends React.ComponentType<any>>(
    load: () => Promise<{ default: T }>,
): React.LazyExoticComponent<T> {
    return React.lazy(() => loadChunk(load));
}
