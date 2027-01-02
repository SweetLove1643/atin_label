// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import config from 'config';
import { FrameZoom, SavedZoom } from 'cvat-canvas-wrapper';

const LATEST_ZOOM_STORAGE_KEY = 'latestZoomStorage';

function isValidSavedZoom(value: unknown): value is SavedZoom {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) {
        return false;
    }

    const {
        scale, offsetX, offsetY, width, height,
    } = value as Record<string, unknown>;

    return (
        typeof scale === 'number' && Number.isFinite(scale) &&
        scale >= FrameZoom.MIN && scale <= FrameZoom.MAX &&
        typeof offsetX === 'number' && Number.isFinite(offsetX) &&
        typeof offsetY === 'number' && Number.isFinite(offsetY) &&
        typeof width === 'number' && Number.isFinite(width) && width > 0 &&
        typeof height === 'number' && Number.isFinite(height) && height > 0
    );
}

function sanitizeSavedZoom(zoom: SavedZoom): SavedZoom {
    return {
        scale: zoom.scale,
        offsetX: zoom.offsetX,
        offsetY: zoom.offsetY,
        width: zoom.width,
        height: zoom.height,
    };
}

export function readLatestZoomStorage(): Map<number, SavedZoom> {
    const result = new Map<number, SavedZoom>();
    try {
        const raw = localStorage.getItem(LATEST_ZOOM_STORAGE_KEY);
        if (!raw) {
            return result;
        }

        const parsed: unknown = JSON.parse(raw);
        if (!Array.isArray(parsed)) {
            return result;
        }

        for (const item of parsed) {
            if (
                Array.isArray(item) &&
                item.length === 2 &&
                typeof item[0] === 'number' &&
                Number.isInteger(item[0]) &&
                item[0] >= 0 &&
                isValidSavedZoom(item[1])
            ) {
                result.set(item[0], sanitizeSavedZoom(item[1]));
            }
        }
    } catch {
        return new Map<number, SavedZoom>();
    }

    return result;
}

export function writeLatestZoom(jobID: number, zoom: SavedZoom): void {
    if (!Number.isInteger(jobID) || jobID < 0 || !isValidSavedZoom(zoom)) {
        return;
    }

    const storage = readLatestZoomStorage();
    storage.delete(jobID);
    const nextStorage = new Map<number, SavedZoom>([
        [jobID, sanitizeSavedZoom(zoom)],
        ...Array.from(storage.entries())
            .slice(0, config.LOCAL_STORAGE_LAST_ZOOM_MEMORY_LIMIT - 1),
    ]);

    try {
        localStorage.setItem(LATEST_ZOOM_STORAGE_KEY, JSON.stringify(Array.from(nextStorage.entries())));
    } catch {
        // ignore storage errors when saving zoom state
    }
}

export function readLatestZoom(jobID: number): SavedZoom | null {
    if (!Number.isInteger(jobID) || jobID < 0) {
        return null;
    }

    return readLatestZoomStorage().get(jobID) ?? null;
}

export function removeLatestZoom(jobID: number): void {
    if (!Number.isInteger(jobID) || jobID < 0) {
        return;
    }

    const storage = readLatestZoomStorage();
    if (!storage.delete(jobID)) {
        return;
    }

    try {
        localStorage.setItem(LATEST_ZOOM_STORAGE_KEY, JSON.stringify(Array.from(storage.entries())));
    } catch {
        // ignore storage errors when saving zoom state
    }
}
