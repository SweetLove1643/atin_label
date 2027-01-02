// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// Rules of the model suggestions that are shown when an image opens.
// The module has no imports, so it can be tested on its own (tests/model-suggestions.test.mjs).

export const SUGGESTION_DELAY_MS = 250;
export const SUGGESTION_CACHE_SIZE = 50;

export interface SuggestionLabel {
    name: string;
    type: string;
    attributes?: { name: string }[];
    sublabels?: SuggestionLabel[];
}

export type SuggestionMapping = Record<string, {
    name: string;
    attributes?: Record<string, string>;
    sublabels?: SuggestionMapping;
}>;

export interface SuggestionPreset {
    function_id: string;
    is_default: boolean;
    threshold: number | null;
    mapping: SuggestionMapping;
    conv_mask_to_poly: boolean;
}

export interface SuggestionSettings {
    mapping: SuggestionMapping;
    threshold: number | null;
    convMaskToPoly: boolean;
    signature: string; // results of another signature must not be shown
}

export function labelsCompatible(modelType: string, taskType: string): boolean {
    return modelType === taskType ||
        (taskType === 'any' && modelType !== 'skeleton') ||
        (modelType === 'any' && taskType !== 'skeleton') ||
        (['mask', 'polygon'].includes(modelType) && ['mask', 'polygon'].includes(taskType));
}

// Keeps the entries of a mapping that still match the labels and attributes of the model and of the task.
export function sanitizeMapping(
    mapping: SuggestionMapping, modelLabels: SuggestionLabel[], taskLabels: SuggestionLabel[],
): SuggestionMapping {
    return Object.fromEntries(Object.entries(mapping).flatMap(([modelName, entry]) => {
        const modelLabel = modelLabels.find((label) => label.name === modelName);
        const taskLabel = taskLabels.find((label) => label.name === entry.name);
        if (!modelLabel || !taskLabel || !labelsCompatible(modelLabel.type, taskLabel.type)) return [];

        const attributes = Object.fromEntries(Object.entries(entry.attributes ?? {}).filter(([from, to]) => (
            (modelLabel.attributes ?? []).some((attribute) => attribute.name === from) &&
            (taskLabel.attributes ?? []).some((attribute) => attribute.name === to)
        )));
        let sublabels: SuggestionMapping | null = null;
        if (modelLabel.type === 'skeleton') {
            sublabels = sanitizeMapping(entry.sublabels ?? {}, modelLabel.sublabels ?? [], taskLabel.sublabels ?? []);
            if (!Object.keys(sublabels).length) return [];
        }

        return [[modelName, { name: taskLabel.name, attributes, ...(sublabels ? { sublabels } : {}) }]];
    }));
}

export function buildAutoMapping(modelLabels: SuggestionLabel[], taskLabels: SuggestionLabel[]): SuggestionMapping {
    const byName = (from: SuggestionLabel[], to: SuggestionLabel[]): SuggestionMapping => Object.fromEntries(
        from.flatMap((modelLabel) => {
            const taskLabel = to.find((label) => label.name === modelLabel.name);
            if (!taskLabel) return [];
            return [[modelLabel.name, {
                name: taskLabel.name,
                attributes: Object.fromEntries((modelLabel.attributes ?? []).map(({ name }) => [name, name])),
                sublabels: byName(modelLabel.sublabels ?? [], taskLabel.sublabels ?? []),
            }]];
        }),
    );

    return sanitizeMapping(byName(modelLabels, taskLabels), modelLabels, taskLabels);
}

// The default preset of the project is used if it is of the same model, else labels are matched by name.
export function chooseSettings(
    model: { id: string | number; labels: SuggestionLabel[] },
    taskLabels: SuggestionLabel[],
    presets: SuggestionPreset[],
): SuggestionSettings {
    const preset = presets.find((item) => item.is_default && item.function_id === String(model.id));
    let mapping = preset ? sanitizeMapping(preset.mapping ?? {}, model.labels, taskLabels) : {};
    if (!preset || !Object.keys(preset.mapping ?? {}).length) {
        mapping = buildAutoMapping(model.labels, taskLabels);
    }

    const threshold = preset?.threshold ?? null;
    const convMaskToPoly = preset ? preset.conv_mask_to_poly : Object.values(mapping).some((entry) => (
        taskLabels.find((label) => label.name === entry.name)?.type === 'polygon'
    ));

    return {
        mapping,
        threshold,
        convMaskToPoly,
        signature: JSON.stringify([model.id, model.labels, taskLabels, mapping, threshold, convMaskToPoly]),
    };
}

export type SuggestionStatus = 'running' | 'empty' | 'unmatched' | 'unavailable' | 'ready';

export function getSuggestionStatus(params: {
    modelsReady: boolean;
    hasModel: boolean;
    mapping: SuggestionMapping | null;
    resultsCount: number | null; // null until the model answers for this image
    failed: boolean;
}): SuggestionStatus {
    const {
        modelsReady, hasModel, mapping, resultsCount, failed,
    } = params;
    if (!modelsReady) return 'running';
    if (!hasModel) return 'unavailable';
    if (mapping && !Object.keys(mapping).length) return 'unmatched';
    if (resultsCount !== null) return resultsCount ? 'ready' : 'empty';
    return failed ? 'unavailable' : 'running';
}

// Raw answers of the last images, the objects the user already decided on, and the only running request.
export class SuggestionStore<Result, Handled> {
    private results = new Map<string, Result>();

    private failed = new Set<string>();

    private handled = new Map<string, Handled[]>();

    private signature = '';

    private listeners = new Set<() => void>();

    private version = 0;

    private running = false;

    private readonly size: number;

    public constructor(size: number = SUGGESTION_CACHE_SIZE) {
        this.size = size;
    }

    public subscribe = (listener: () => void): (() => void) => {
        this.listeners.add(listener);
        return () => this.listeners.delete(listener);
    };

    public getVersion = (): number => this.version;

    public get busy(): boolean {
        return this.running;
    }

    public setSignature(signature: string): void {
        if (signature === this.signature) return;
        this.signature = signature;
        this.results.clear();
        this.failed.clear();
        this.changed();
    }

    public get(key: string): Result | null {
        return this.results.get(key) ?? null;
    }

    public isFailed(key: string): boolean {
        return this.failed.has(key);
    }

    public retry(): void {
        this.failed.clear();
        this.changed();
    }

    // Returns false if another request is running. An answer of an old signature is dropped.
    public async request(key: string, run: () => Promise<Result>): Promise<boolean> {
        if (this.running) return false;
        this.running = true;
        const { signature } = this;
        try {
            const result = await run();
            if (signature === this.signature) {
                this.results.delete(key);
                this.results.set(key, result);
                if (this.results.size > this.size) {
                    this.results.delete(this.results.keys().next().value as string);
                }
            }
        } catch {
            if (signature === this.signature) this.failed.add(key);
        } finally {
            this.running = false;
            this.changed();
        }
        return true;
    }

    public getHandled(key: string): Handled[] {
        return this.handled.get(key) ?? [];
    }

    public addHandled(key: string, objects: Handled[]): void {
        this.handled.set(key, [...this.getHandled(key), ...objects]);
        this.changed();
    }

    public removeHandled(key: string, objects: Handled[]): void {
        this.handled.set(key, this.getHandled(key).filter((object) => !objects.includes(object)));
        this.changed();
    }

    private changed(): void {
        this.version += 1;
        this.listeners.forEach((listener) => listener());
    }
}

export interface HitShape {
    shapeType?: string | null;
    points?: number[] | null;
    rotation?: number | null;
    box: [number, number, number, number]; // xtl, ytl, xbr, ybr, rotation is applied
    elements?: { points?: number[] | null; outside?: boolean }[] | null;
}

function segmentDistance(x: number, y: number, x1: number, y1: number, x2: number, y2: number): number {
    const [dx, dy] = [x2 - x1, y2 - y1];
    const length = dx * dx + dy * dy;
    const t = length ? Math.max(0, Math.min(1, ((x - x1) * dx + (y - y1) * dy) / length)) : 0;
    return Math.hypot(x - x1 - t * dx, y - y1 - t * dy);
}

function ringHit(x: number, y: number, ring: number[], closed: boolean): { inside: boolean; distance: number } {
    let inside = false;
    let distance = Infinity;
    const count = ring.length / 2;
    for (let i = 0; i < count; i++) {
        const j = (i + 1) % count;
        const [x1, y1, x2, y2] = [ring[i * 2], ring[i * 2 + 1], ring[j * 2], ring[j * 2 + 1]];
        if (!closed && j === 0) {
            distance = Math.min(distance, Math.hypot(x - x1, y - y1));
        } else {
            distance = Math.min(distance, segmentDistance(x, y, x1, y1, x2, y2));
            if (closed && (y1 > y) !== (y2 > y) && x < ((x2 - x1) * (y - y1)) / (y2 - y1) + x1) {
                inside = !inside;
            }
        }
    }
    return { inside, distance };
}

// The mask is run lengths (background first) followed by left, top, right, bottom
function isMaskPixel(points: number[], x: number, y: number): boolean {
    const [left, top, right, bottom] = points.slice(-4);
    const [column, row] = [Math.floor(x) - left, Math.floor(y) - top];
    if (column < 0 || row < 0 || column > right - left || row > bottom - top) return false;
    let rest = row * (right - left + 1) + column;
    for (let i = 0; i < points.length - 4; i++) {
        rest -= points[i];
        if (rest < 0) return i % 2 === 1;
    }
    return false;
}

// Is the point inside of the shape, or on its outline (within the tolerance)?
function hitShape(shape: HitShape, x: number, y: number, tolerance: number): 'outline' | 'inside' | null {
    const points = shape.points ?? [];
    const { shapeType, box } = shape;
    const angle = ((shape.rotation ?? 0) * Math.PI) / 180;
    const rotate = (px: number, py: number, cx: number, cy: number): [number, number] => [
        cx + (px - cx) * Math.cos(angle) - (py - cy) * Math.sin(angle),
        cy + (px - cx) * Math.sin(angle) + (py - cy) * Math.cos(angle),
    ];

    let ring: number[];
    let closed = true;
    if (shapeType === 'rectangle') {
        const [xtl, ytl, xbr, ybr] = points;
        ring = [[xtl, ytl], [xbr, ytl], [xbr, ybr], [xtl, ybr]]
            .flatMap(([px, py]) => rotate(px, py, (xtl + xbr) / 2, (ytl + ybr) / 2));
    } else if (shapeType === 'ellipse') {
        const [cx, cy, rightX, topY] = points;
        const [rx, ry] = [Math.abs(rightX - cx), Math.abs(cy - topY)];
        ring = Array.from({ length: 48 }, (_, i) => (i * Math.PI) / 24)
            .flatMap((t) => rotate(cx + rx * Math.cos(t), cy + ry * Math.sin(t), cx, cy));
    } else if (shapeType === 'polygon' || shapeType === 'polyline') {
        ring = points;
        closed = shapeType === 'polygon';
    } else if (shapeType === 'points') {
        for (let i = 0; i + 1 < points.length; i += 2) {
            if (Math.hypot(x - points[i], y - points[i + 1]) <= tolerance) return 'outline';
        }
        return null;
    } else {
        // masks and skeletons are drawn with their bounding box, its border picks them too
        const nearElement = (shape.elements ?? []).some((element) => (
            !element.outside && element.points &&
            Math.hypot(x - element.points[0], y - element.points[1]) <= tolerance
        ));
        if (nearElement) return 'outline';
        const [xtl, ytl, xbr, ybr] = box;
        ring = [xtl, ytl, xbr, ytl, xbr, ybr, xtl, ybr];
    }

    const { inside, distance } = ringHit(x, y, ring, closed);
    if (distance <= tolerance) return 'outline';
    if (shapeType === 'mask') return isMaskPixel(points, x, y) ? 'inside' : null;
    return inside ? 'inside' : null;
}

// Picks the suggestion under the pointer: outlines go first, then the smallest shape around the point.
// Over a real object only an outline counts, so the object stays selectable.
export function pickSuggestion(
    shapes: HitShape[], x: number, y: number, tolerance: number, overObject: boolean,
): number | null {
    let best: { index: number; rank: number; area: number } | null = null;
    for (let index = 0; index < shapes.length; index++) {
        const hit = hitShape(shapes[index], x, y, tolerance);
        if (!hit || (overObject && hit === 'inside')) continue;
        const [xtl, ytl, xbr, ybr] = shapes[index].box;
        const rank = hit === 'outline' ? 0 : 1;
        const area = (xbr - xtl) * (ybr - ytl);
        if (!best || rank < best.rank || (rank === best.rank && area < best.area)) {
            best = { index, rank, area };
        }
    }
    return best ? best.index : null;
}
