// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// Pure rules that decide what re-running auto annotation adds to and removes from one image.
// The module has no imports, so it can be tested on its own (tests/reauto-merge.test.mjs).

export type ReautoMode = 'replace_auto' | 'add_missing' | 'replace_all';
export type ReautoRegion = [number, number, number, number]; // xtl, ytl, xbr, ybr

export const REAUTO_DUPLICATE_IOU = 0.7;

export interface ReautoObject {
    objectType: string;
    shapeType?: string | null;
    labelID: number;
    source: string;
    points?: number[] | null;
    rotation?: number | null;
    score?: number | null;
    lock?: boolean;
    elements?: { points?: number[] | null; outside?: boolean }[] | null;
}

export interface ReautoParams {
    mode: ReautoMode;
    threshold?: number;
    // null or an empty list means every label
    labelIDs?: number[] | null;
    region?: ReautoRegion | null;
}

export interface ReautoResult {
    add: number[]; // indexes in the list of results
    remove: number[]; // indexes in the list of existing objects
    duplicates: number; // results left out because the image already has the same object
    trackCount: number; // tracks are never changed
    lockedCount: number; // objects that the mode would replace, but they are locked
}

type Box = [number, number, number, number];

function boxOfPoints(points: number[]): Box | null {
    if (points.length < 2) return null;
    const box: Box = [Infinity, Infinity, -Infinity, -Infinity];
    for (let i = 0; i + 1 < points.length; i += 2) {
        box[0] = Math.min(box[0], points[i]);
        box[1] = Math.min(box[1], points[i + 1]);
        box[2] = Math.max(box[2], points[i]);
        box[3] = Math.max(box[3], points[i + 1]);
    }
    return box;
}

function rotateBox(box: Box, angle: number): Box {
    if (!angle) return box;
    const [xtl, ytl, xbr, ybr] = box;
    const [cx, cy] = [(xtl + xbr) / 2, (ytl + ybr) / 2];
    const cos = Math.cos((angle * Math.PI) / 180);
    const sin = Math.sin((angle * Math.PI) / 180);
    return boxOfPoints([[xtl, ytl], [xbr, ytl], [xbr, ybr], [xtl, ybr]].flatMap(([x, y]) => [
        cx + (x - cx) * cos - (y - cy) * sin,
        cy + (x - cx) * sin + (y - cy) * cos,
    ])) as Box;
}

export function getBoundingBox(
    object: Pick<ReautoObject, 'shapeType' | 'points' | 'rotation' | 'elements'>,
): Box | null {
    const points = object.points ?? [];
    switch (object.shapeType) {
        case 'mask': {
            if (points.length < 4) return null;
            const [left, top, right, bottom] = points.slice(-4);
            return [left, top, right + 1, bottom + 1];
        }
        case 'ellipse': {
            // center x, center y, right x, top y
            const [cx, cy, rightX, topY] = points;
            const [rx, ry] = [Math.abs(rightX - cx), Math.abs(cy - topY)];
            return rotateBox([cx - rx, cy - ry, cx + rx, cy + ry], object.rotation ?? 0);
        }
        case 'skeleton': {
            const elements = object.elements ?? [];
            const visible = elements.filter((element) => !element.outside);
            return boxOfPoints((visible.length ? visible : elements).flatMap((element) => element.points ?? []));
        }
        default: {
            const box = boxOfPoints(points);
            return box && rotateBox(box, object.rotation ?? 0);
        }
    }
}

export function computeIoU(first: Box, second: Box): number {
    const width = Math.min(first[2], second[2]) - Math.max(first[0], second[0]);
    const height = Math.min(first[3], second[3]) - Math.max(first[1], second[1]);
    if (width <= 0 || height <= 0) return 0;
    const intersection = width * height;
    const area = (box: Box): number => (box[2] - box[0]) * (box[3] - box[1]);
    return intersection / (area(first) + area(second) - intersection);
}

export function isInRegion(object: ReautoObject, region: ReautoRegion | null | undefined): boolean {
    if (!region) return true;
    const box = getBoundingBox(object);
    if (!box) return false; // tags describe the whole image, not a part of it
    const [x, y] = [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2];
    return x >= region[0] && x <= region[2] && y >= region[1] && y <= region[3];
}

function isDuplicate(result: ReautoObject, existing: ReautoObject): boolean {
    if (result.labelID !== existing.labelID) return false;
    if (result.objectType === 'tag' || existing.objectType === 'tag') {
        return result.objectType === existing.objectType;
    }
    const [first, second] = [getBoundingBox(result), getBoundingBox(existing)];
    return !!first && !!second && computeIoU(first, second) >= REAUTO_DUPLICATE_IOU;
}

export function mergeReautoResults(
    existing: ReautoObject[], results: ReautoObject[], params: ReautoParams,
): ReautoResult {
    const {
        mode, threshold = 0, labelIDs, region,
    } = params;
    const labelInScope = (object: ReautoObject): boolean => !labelIDs?.length || labelIDs.includes(object.labelID);

    let lockedCount = 0;
    const remove: number[] = [];
    if (mode !== 'add_missing') {
        existing.forEach((object, index) => {
            if (
                object.objectType === 'track' || object.source === 'Ground truth' ||
                (mode === 'replace_auto' && object.source !== 'auto') ||
                !labelInScope(object) || !isInRegion(object, region)
            ) {
                return;
            }
            if (object.lock) {
                lockedCount += 1;
            } else {
                remove.push(index);
            }
        });
    }

    const removed = new Set(remove);
    const kept = existing.filter((_, index) => !removed.has(index));
    let duplicates = 0;
    const add: number[] = [];
    results.forEach((result, index) => {
        // Tags have no score, they always pass the threshold.
        if ((result.score ?? 1) < threshold || !labelInScope(result)) return;
        // Tags of a region say nothing about the image.
        if (region && result.objectType === 'tag') return;
        // An object kept in the image (drawn or corrected by a person) must not get a second copy on top.
        if (kept.some((object) => isDuplicate(result, object))) {
            duplicates += 1;
            return;
        }
        add.push(index);
    });

    return {
        add,
        remove,
        duplicates,
        trackCount: existing.filter((object) => object.objectType === 'track').length,
        lockedCount,
    };
}

export const MAX_TEXT_PROMPTS = 10;
export const MAX_TEXT_PROMPT_LENGTH = 64;

export function parseTextPrompts(text: string): { prompts: string[]; error: string | null } {
    const prompts = Array.from(new Set(
        text.split(/[,\n]/).map((prompt) => prompt.trim().replace(/\s+/g, ' ')).filter(Boolean),
    ));
    let error = null;
    if (prompts.length > MAX_TEXT_PROMPTS) {
        error = `Use at most ${MAX_TEXT_PROMPTS} prompts`;
    } else if (prompts.some((prompt) => prompt.length > MAX_TEXT_PROMPT_LENGTH)) {
        error = `A prompt can have at most ${MAX_TEXT_PROMPT_LENGTH} characters`;
    }
    return { prompts, error };
}
