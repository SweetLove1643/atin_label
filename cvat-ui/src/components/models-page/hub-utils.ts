// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import {
    HubLabelDiff, HubModelRecord, User,
} from 'cvat-core-wrapper';
import { HubModelActionState } from 'reducers';

export const KNOWN_WEIGHT_EXTENSIONS = ['.pt', '.pth', '.onnx', '.engine', '.ts', '.torchscript'] as const;
export const SAFE_MODEL_NAME_PATTERN = /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$/;
export const STANDARD_MODEL_NAME_PATTERN =
    /^[a-z][a-z0-9]*(?:_[a-z0-9]+)*_model_[a-z][a-z0-9]*_[a-z][a-z0-9]*(?:_[a-z0-9]+)*$/;

export interface HubModelStatusMeta {
    key: 'loading' | 'error' | 'disabled' | 'loaded' | 'ready';
    label: string;
    color: string;
}

export type HubModelSortField = 'name' | '-name' | 'created_at' | '-created_at' | 'status' | 'task';
export type HubModelStatusFilter = 'all' | 'loaded' | 'ready' | 'disabled';

export function isAdminUser(user: User | null | undefined): boolean {
    return Boolean(user && Array.isArray(user.groups) && user.groups.includes('admin'));
}

export function canRunModelInference(user: User | null | undefined): boolean {
    return Boolean(
        user &&
        Array.isArray(user.groups) &&
        user.groups.some((group) => ['admin', 'user', 'worker'].includes(group)),
    );
}

export function formatBytes(bytes: number | null | undefined): string {
    if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) {
        return '—';
    }
    if (bytes < 1024) {
        return `${bytes} B`;
    }
    const units = ['KB', 'MB', 'GB', 'TB'];
    let value = bytes / 1024;
    let unitIdx = 0;
    while (value >= 1024 && unitIdx < units.length - 1) {
        value /= 1024;
        unitIdx += 1;
    }
    return `${value >= 100 ? value.toFixed(0) : value.toFixed(1)} ${units[unitIdx]}`;
}

export function formatMb(mb: number | null | undefined): string {
    if (typeof mb !== 'number' || !Number.isFinite(mb) || mb < 0) {
        return '—';
    }
    if (mb >= 1024) {
        return `${(mb / 1024).toFixed(1)} GB`;
    }
    return `${Math.round(mb)} MB`;
}

export function formatImgsz(imgsz: number | [number, number] | number[] | null | undefined): string {
    if (Array.isArray(imgsz)) {
        if (imgsz.length === 2) {
            return `${imgsz[0]}×${imgsz[1]}`;
        }
        return imgsz.join('×');
    }
    if (typeof imgsz === 'number' && Number.isFinite(imgsz)) {
        return `${imgsz}`;
    }
    return '640';
}

export function parseImgszInput(raw: string | number | null | undefined): number | [number, number] | undefined {
    if (raw === null || raw === undefined) {
        return undefined;
    }
    if (typeof raw === 'number') {
        if (!Number.isInteger(raw) || raw < 32) {
            throw new Error('Image size must be an integer >= 32 (e.g. 640 or 736x1280)');
        }
        return raw;
    }
    const cleaned = raw.trim().replace(/^[[(]|[\])]$/g, '').trim();
    if (!cleaned) {
        return undefined;
    }
    const parts = cleaned.split(/[,xX×\s]+/).filter(Boolean);
    if (parts.length === 1) {
        const val = Number(parts[0]);
        if (!Number.isInteger(val) || val < 32) {
            throw new Error('Image size must be an integer >= 32');
        }
        return val;
    }
    if (parts.length === 2) {
        const h = Number(parts[0]);
        const w = Number(parts[1]);
        if (!Number.isInteger(h) || !Number.isInteger(w) || h < 32 || w < 32) {
            throw new Error('Rectangular image size dimensions must be integers >= 32 (e.g. 736x1280)');
        }
        return h === w ? h : [h, w];
    }
    throw new Error('Image size must be a single integer (640) or HxW (736x1280)');
}

export function getHubModelDisplayName(model: HubModelRecord): string {
    const display = model.display_name?.trim();
    return display || model.name;
}

export function getHubModelStatus(
    model: HubModelRecord,
    actionState?: HubModelActionState,
): HubModelStatusMeta {
    if (actionState?.loading) {
        return { key: 'loading', label: 'Loading', color: 'processing' };
    }
    if (actionState?.error) {
        return { key: 'error', label: 'Error', color: 'error' };
    }
    if (!model.enabled) {
        return { key: 'disabled', label: 'Disabled', color: 'default' };
    }
    if (model.loaded) {
        return { key: 'loaded', label: 'Loaded', color: 'success' };
    }
    return { key: 'ready', label: 'Ready', color: 'blue' };
}

export function labelsRecordToText(labels?: Record<string, string> | null): string {
    if (!labels) {
        return '';
    }
    return Object.entries(labels)
        .map(([key, value]) => `${key}: ${value}`)
        .join('\n');
}

export function parseLabelsInput(raw: string): Record<string, string> {
    const text = raw.trim();
    if (!text) {
        return {};
    }

    if (text.startsWith('{') || text.startsWith('[')) {
        const parsed = JSON.parse(text);
        if (Array.isArray(parsed)) {
            return Object.fromEntries(
                parsed.map((item, idx) => [String(idx), String(item).trim()]).filter(([, v]) => Boolean(v)),
            );
        }
        if (parsed && typeof parsed === 'object') {
            return Object.fromEntries(
                Object.entries(parsed)
                    .map(([k, v]) => [String(k).trim(), String(v).trim()])
                    .filter(([k, v]) => Boolean(k) && Boolean(v)),
            );
        }
        throw new Error('JSON labels must be an array or an object mapping id -> label name');
    }

    const lines = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    if (lines.length === 1 && !lines[0].includes(':') && lines[0].includes(',')) {
        const parts = lines[0].split(',').map((item) => item.trim()).filter(Boolean);
        return Object.fromEntries(parts.map((name, idx) => [String(idx), name]));
    }

    const result: Record<string, string> = {};
    lines.forEach((line, idx) => {
        const colonIdx = line.indexOf(':');
        if (colonIdx > 0) {
            const key = line.slice(0, colonIdx).trim();
            const val = line.slice(colonIdx + 1).trim();
            if (key && val) {
                result[key] = val;
            }
        } else {
            result[String(idx)] = line;
        }
    });
    return result;
}

export function computeLocalLabelDiff(
    oldLabels?: Record<string, string> | null,
    newLabels?: Record<string, string> | null,
): HubLabelDiff {
    const oldNorm: Record<string, string> = Object.fromEntries(
        Object.entries(oldLabels || {}).map(([k, v]) => [String(k), String(v)]),
    );
    const newNorm: Record<string, string> = Object.fromEntries(
        Object.entries(newLabels || {}).map(([k, v]) => [String(k), String(v)]),
    );

    const added: Record<string, string> = {};
    const removed: Record<string, string> = {};
    const changed: Record<string, { old: string; new: string }> = {};

    for (const [key, val] of Object.entries(newNorm)) {
        if (!(key in oldNorm)) {
            added[key] = val;
        } else if (oldNorm[key] !== val) {
            changed[key] = { old: oldNorm[key], new: val };
        }
    }
    for (const [key, val] of Object.entries(oldNorm)) {
        if (!(key in newNorm)) {
            removed[key] = val;
        }
    }

    return {
        labels_changed: Boolean(
            Object.keys(added).length || Object.keys(removed).length || Object.keys(changed).length,
        ),
        old_labels: oldNorm,
        new_labels: newNorm,
        added,
        removed,
        changed,
    };
}

export function slugifyTokenClient(raw: string, allowUnderscore = true): string {
    const replaced = raw.replace(/đ/g, 'd').replace(/Đ/g, 'd');
    const normalized = replaced.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    if (allowUnderscore) {
        return normalized.replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
    }
    return normalized.replace(/[^a-z0-9]+/g, '');
}

export function previewStandardModelName(project: string, arch: string, purpose: string): {
    name: string;
    valid: boolean;
    error: string | null;
} {
    const p = slugifyTokenClient(project, true);
    const a = slugifyTokenClient(arch, false);
    const u = slugifyTokenClient(purpose, true);
    if (!p || !a || !u) {
        return {
            name: `${p || '<project>'}_model_${a || '<arch>'}_${u || '<purpose>'}`,
            valid: false,
            error: 'Project, architecture, and purpose are all required.',
        };
    }
    if (!/^[a-z]/.test(p) || !/^[a-z]/.test(a) || !/^[a-z]/.test(u)) {
        return {
            name: `${p}_model_${a}_${u}`,
            valid: false,
            error: 'Each naming segment must start with a letter (a-z).',
        };
    }
    const candidate = `${p}_model_${a}_${u}`;
    const valid = STANDARD_MODEL_NAME_PATTERN.test(candidate);
    return {
        name: candidate,
        valid,
        error: valid ? null : 'Generated name does not match <project>_model_<arch>_<purpose>.',
    };
}

export function validateSafeModelNameClient(name: string): string | null {
    if (!name.trim()) {
        return 'Model name is required.';
    }
    if (name.includes('..') || name.includes('/') || name.includes('\\') || name.startsWith('.') || /\s/.test(name)) {
        return 'Model name cannot contain "..", path separators, whitespace, or start with ".".';
    }
    if (!SAFE_MODEL_NAME_PATTERN.test(name)) {
        return 'Allowed characters: A-Z, a-z, 0-9, "_", "-", "." (max 128 chars).';
    }
    return null;
}

export function validateUploadFilenameClient(filename: string): string | null {
    if (!filename.trim()) {
        return 'Filename must not be empty.';
    }
    if (filename.includes('..') || filename.includes('/') || filename.includes('\\') || filename.startsWith('.')) {
        return 'Filename contains invalid path characters.';
    }
    const lower = filename.toLowerCase();
    const hasKnownExt = KNOWN_WEIGHT_EXTENSIONS.some((ext) => lower.endsWith(ext));
    if (!hasKnownExt) {
        return `Unsupported file extension. Supported: ${KNOWN_WEIGHT_EXTENSIONS.join(', ')}`;
    }
    return null;
}

export function filterAndSortHubModels(
    models: HubModelRecord[],
    options: {
        search: string;
        statusFilter: HubModelStatusFilter;
        taskFilter: string;
        sort: HubModelSortField;
    },
): HubModelRecord[] {
    const phrase = options.search.trim().toLowerCase();

    const filtered = models.filter((model) => {
        if (options.statusFilter === 'loaded' && (!model.enabled || !model.loaded)) {
            return false;
        }
        if (options.statusFilter === 'ready' && (!model.enabled || model.loaded)) {
            return false;
        }
        if (options.statusFilter === 'disabled' && model.enabled) {
            return false;
        }
        if (options.taskFilter !== 'all' && model.task !== options.taskFilter) {
            return false;
        }
        if (phrase) {
            const labelNames = Object.values(model.labels || {}).join(' ').toLowerCase();
            const searchable = [
                model.name,
                model.display_name || '',
                model.description || '',
                model.framework,
                model.task,
                labelNames,
            ].join(' ').toLowerCase();
            if (!searchable.includes(phrase)) {
                return false;
            }
        }
        return true;
    });

    const sorted = [...filtered];
    sorted.sort((a, b) => {
        switch (options.sort) {
            case '-name':
                return getHubModelDisplayName(b).localeCompare(getHubModelDisplayName(a));
            case 'created_at':
                return new Date(a.created_at || 0).valueOf() - new Date(b.created_at || 0).valueOf();
            case '-created_at':
                return new Date(b.created_at || 0).valueOf() - new Date(a.created_at || 0).valueOf();
            case 'task':
                return a.task.localeCompare(b.task) || a.name.localeCompare(b.name);
            case 'status': {
                const rank = (m: HubModelRecord): number => {
                    if (!m.enabled) return 2;
                    return m.loaded ? 0 : 1;
                };
                return rank(a) - rank(b) || a.name.localeCompare(b.name);
            }
            case 'name':
            default:
                return getHubModelDisplayName(a).localeCompare(getHubModelDisplayName(b));
        }
    });
    return sorted;
}

export const DETECTION_TAG_COLORS = [
    'blue',
    'green',
    'orange',
    'magenta',
    'cyan',
    'purple',
    'gold',
    'red',
] as const;

export function getDetectionColorIndex(classId: number, className: string): number {
    let hash = Math.abs(classId);
    for (let i = 0; i < className.length; i += 1) {
        hash = (hash * 31 + className.charCodeAt(i)) % 100000;
    }
    return hash % DETECTION_TAG_COLORS.length;
}

export function getDetectionTagColor(classId: number, className: string): string {
    return DETECTION_TAG_COLORS[getDetectionColorIndex(classId, className)];
}
