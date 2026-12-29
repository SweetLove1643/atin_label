// Copyright (C) 2021-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import type { Canvas3d as Canvas3dImplementation, ViewsDOM } from 'cvat-canvas3d/src/typescript/canvas3d';
import {
    CameraAction, MouseInteraction, Mode as CanvasMode, ViewType,
} from 'cvat-canvas3d/src/typescript/canvas3dModel';
import type { OrientationVisibility } from 'cvat-canvas3d/src/typescript/canvas3dModel';
import { loadChunk } from 'utils/load-chunk';

// The 3D canvas brings the whole three.js, so it is loaded only when a 3D job is opened.
// Keep other imports in this file free of three.js.
let implementation: typeof Canvas3dImplementation | null = null;

export async function loadCanvas3d(): Promise<void> {
    if (!implementation) {
        const { Canvas3d: Canvas3dClass } = await loadChunk(
            () => import('cvat-canvas3d/src/typescript/canvas3d'),
        );
        implementation = Canvas3dClass;
    }
}

class LazyCanvas3d {
    constructor() {
        if (!implementation) {
            throw new Error('3D canvas is not loaded, call loadCanvas3d() first');
        }
        // eslint-disable-next-line no-constructor-return
        return new implementation() as unknown as LazyCanvas3d;
    }

    static [Symbol.hasInstance](value: unknown): boolean {
        return implementation !== null && value instanceof implementation;
    }
}

type Canvas3d = Canvas3dImplementation;
const Canvas3d = LazyCanvas3d as unknown as typeof Canvas3dImplementation;

export {
    Canvas3d, MouseInteraction, ViewType, CameraAction, CanvasMode,
};

export type { ViewsDOM, OrientationVisibility };
