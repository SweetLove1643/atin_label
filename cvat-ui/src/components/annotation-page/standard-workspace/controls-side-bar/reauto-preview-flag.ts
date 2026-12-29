// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// Model suggestions are hidden while the preview of re-running auto annotation is open

import { useSyncExternalStore } from 'react';

let open = false;
const listeners = new Set<() => void>();

export function setReautoPreviewOpen(value: boolean): void {
    if (open === value) return;
    open = value;
    listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
}

export function useReautoPreviewOpen(): boolean {
    return useSyncExternalStore(subscribe, () => open);
}
