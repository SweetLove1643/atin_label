// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import Layout from 'antd/lib/layout';

import {
    ActiveControl, Rotation, CombinedState,
} from 'reducers';
import GlobalHotKeys, { KeyMap } from 'utils/mousetrap-react';
import { Canvas, CanvasMode } from 'cvat-canvas-wrapper';
import { LabelType } from 'cvat-core-wrapper';

import { ShortcutScope } from 'utils/enums';
import branding from 'branding';
import { registerComponentShortcuts } from 'actions/shortcuts-actions';
import { subKeyMap } from 'utils/component-subkeymap';
import ControlVisibilityObserver, {
    ExtraControlsControl, ContainerHeightContext,
} from './control-visibility-observer';
import RotateControl, { Props as RotateControlProps } from './rotate-control';
import CursorControl, { Props as CursorControlProps } from './cursor-control';
import SelectControl, { Props as SelectControlProps } from './select-control';
import MoveControl, { Props as MoveControlProps } from './move-control';
import FitControl, { Props as FitControlProps } from './fit-control';
import ResizeControl, { Props as ResizeControlProps } from './resize-control';
import ToolsControl from './tools-control';
import DrawRectangleControl, { Props as DrawRectangleControlProps } from './draw-rectangle-control';
import DrawPolygonControl, { Props as DrawPolygonControlProps } from './draw-polygon-control';
import DrawPolylineControl, { Props as DrawPolylineControlProps } from './draw-polyline-control';

type Label = CombinedState['annotation']['job']['labels'][0];

interface Props {
    canvasInstance: Canvas;
    activeControl: ActiveControl;
    keyMap: KeyMap;
    normalizedKeyMap: Record<string, string>;
    labels: Label[];
    frameData: any;
    hasCopiedSelection: boolean;

    updateActiveControl(activeControl: ActiveControl): void;
    rotateFrame(rotation: Rotation): void;
    rotateActiveObjectOrFrame(rotation: Rotation): void;
    repeatDrawShape(): void;
    pasteShape(): void;
    pasteSelection(): void;
    redrawShape(): void;
}

const componentShortcuts = {
    CLOCKWISE_ROTATION_STANDARD_CONTROLS: {
        name: 'Rotate clockwise',
        description: 'Change active rectangle or ellipse orientation clockwise by 90°, or rotate the image if none is active',
        sequences: ['ctrl+r'],
        scope: ShortcutScope.STANDARD_WORKSPACE_CONTROLS,
    },
    ANTICLOCKWISE_ROTATION_STANDARD_CONTROLS: {
        name: 'Rotate anticlockwise',
        description: 'Change active rectangle or ellipse orientation counterclockwise by 90°, or rotate the image if none is active',
        sequences: ['ctrl+shift+r'],
        scope: ShortcutScope.STANDARD_WORKSPACE_CONTROLS,
    },
    PASTE_SHAPE: {
        name: 'Paste shape',
        description: `Paste a shape from internal ${branding.name} clipboard`,
        sequences: ['ctrl+v', 'command+v'],
        scope: ShortcutScope.OBJECTS_SIDEBAR,
    },
    SWITCH_DRAW_MODE_STANDARD_CONTROLS: {
        name: 'Draw mode',
        description:
            'Repeat the latest procedure of drawing with the same parameters',
        sequences: ['n'],
        scope: ShortcutScope.STANDARD_WORKSPACE_CONTROLS,
    },
    SWITCH_REDRAW_MODE_STANDARD_CONTROLS: {
        name: 'Redraw shape',
        description: 'Remove selected shape and redraw it from scratch',
        sequences: ['shift+n'],
        scope: ShortcutScope.STANDARD_WORKSPACE_CONTROLS,
    },
};

registerComponentShortcuts(componentShortcuts);

// We use the observer to see if these controls are in the scopeport
// They automatically put to extra if not
const ObservedCursorControl = ControlVisibilityObserver<CursorControlProps>(CursorControl, 'CursorControl');
const ObservedSelectControl = ControlVisibilityObserver<SelectControlProps>(SelectControl, 'SelectControl');
const ObservedMoveControl = ControlVisibilityObserver<MoveControlProps>(MoveControl, 'MoveControl');
const ObservedRotateControl = ControlVisibilityObserver<RotateControlProps>(RotateControl, 'RotateControl');
const ObservedFitControl = ControlVisibilityObserver<FitControlProps>(FitControl, 'FitControl');
const ObservedResizeControl = ControlVisibilityObserver<ResizeControlProps>(ResizeControl, 'ResizeControl');
const ObservedToolsControl = ControlVisibilityObserver(ToolsControl, 'ToolsControl');
const ObservedDrawRectangleControl = ControlVisibilityObserver<DrawRectangleControlProps>(DrawRectangleControl, 'DrawRectangleControl');
const ObservedDrawPolygonControl = ControlVisibilityObserver<DrawPolygonControlProps>(DrawPolygonControl, 'DrawPolygonControl');
const ObservedDrawPolylineControl = ControlVisibilityObserver<DrawPolylineControlProps>(DrawPolylineControl, 'DrawPolylineControl');

export default function ControlsSideBarComponent(props: Props): JSX.Element {
    const {
        activeControl,
        canvasInstance,
        normalizedKeyMap,
        keyMap,
        labels,
        updateActiveControl,
        rotateFrame,
        rotateActiveObjectOrFrame,
        repeatDrawShape,
        pasteShape,
        pasteSelection,
        redrawShape,
        frameData,
        hasCopiedSelection,
    } = props;

    const controlsDisabled = !labels.length || frameData.deleted;
    const withUnspecifiedType = labels.some((label: any) => label.type === 'any' && !label.hasParent);
    let rectangleControlVisible = withUnspecifiedType;
    let polygonControlVisible = withUnspecifiedType;
    let polylineControlVisible = withUnspecifiedType;
    labels.forEach((label: Label) => {
        rectangleControlVisible = rectangleControlVisible || label.type === LabelType.RECTANGLE;
        polygonControlVisible = polygonControlVisible || label.type === LabelType.POLYGON;
        polylineControlVisible = polylineControlVisible || label.type === LabelType.POLYLINE;
    });

    const containerRef = React.useRef<HTMLDivElement>(null);
    const containerHeightRef = React.useRef<number>(Number.MAX_SAFE_INTEGER);
    const [containerHeight, setContainerHeight] = React.useState(Number.MAX_SAFE_INTEGER);

    React.useEffect(() => {
        const update = (): void => {
            if (containerRef.current) {
                if (containerHeightRef.current !== containerRef.current.offsetHeight) {
                    containerHeightRef.current = containerRef.current.offsetHeight;
                    setContainerHeight(containerRef.current.offsetHeight);
                }
            }
        };

        update();
        if (containerRef.current) {
            const observer = new ResizeObserver(update);
            observer.observe(containerRef.current);
            return () => {
                observer.disconnect();
            };
        }

        return () => {};
    }, []);

    let handlers: Partial<Record<keyof typeof componentShortcuts, (event?: KeyboardEvent) => void>> = {
        CLOCKWISE_ROTATION_STANDARD_CONTROLS: (event: KeyboardEvent | undefined) => {
            event?.preventDefault();
            rotateActiveObjectOrFrame(Rotation.CLOCKWISE90);
        },
        ANTICLOCKWISE_ROTATION_STANDARD_CONTROLS: (event: KeyboardEvent | undefined) => {
            event?.preventDefault();
            rotateActiveObjectOrFrame(Rotation.ANTICLOCKWISE90);
        },
    };

    const handleDrawMode = (event: KeyboardEvent | undefined, action: 'draw' | 'redraw'): void => {
        event?.preventDefault();
        const drawing = [
            ActiveControl.DRAW_POINTS,
            ActiveControl.DRAW_POLYGON,
            ActiveControl.DRAW_POLYLINE,
            ActiveControl.DRAW_RECTANGLE,
            ActiveControl.DRAW_CUBOID,
            ActiveControl.DRAW_ELLIPSE,
            ActiveControl.DRAW_SKELETON,
            ActiveControl.DRAW_MASK,
            ActiveControl.PASTE_SELECTION,
            ActiveControl.AI_TOOLS,
        ].includes(activeControl);
        const editing = canvasInstance.mode() === CanvasMode.EDIT;

        if (!drawing) {
            if (editing) {
                // users probably will press N as they are used to do when they want to finish editing
                // in this case, if a mask or polyline is being edited we probably want to finish editing first
                canvasInstance.edit({ enabled: false });
                return;
            }

            canvasInstance.cancel();
            // repeatDrawShape gets all the latest parameters
            // and calls canvasInstance.draw() with them

            if (action === 'draw') {
                repeatDrawShape();
            } else {
                redrawShape();
            }
        } else {
            if (activeControl === ActiveControl.AI_TOOLS) {
                // separated API method
                canvasInstance.interact({ enabled: false });
                return;
            }

            canvasInstance.draw({ enabled: false });
        }
    };

    if (!controlsDisabled) {
        handlers = {
            ...handlers,
            PASTE_SHAPE: (event: KeyboardEvent | undefined) => {
                event?.preventDefault();
                canvasInstance.cancel();
                // paste the whole multi-selection when it is on the clipboard, else a single shape
                if (hasCopiedSelection) {
                    pasteSelection();
                } else {
                    pasteShape();
                }
            },
            SWITCH_DRAW_MODE_STANDARD_CONTROLS: (event: KeyboardEvent | undefined) => {
                handleDrawMode(event, 'draw');
            },
            SWITCH_REDRAW_MODE_STANDARD_CONTROLS: (event: KeyboardEvent | undefined) => {
                handleDrawMode(event, 'redraw');
            },
        };
    }

    return (
        <ContainerHeightContext.Provider value={containerHeight}>
            <Layout.Sider ref={containerRef} className='cvat-canvas-controls-sidebar' theme='light' width={44}>
                <GlobalHotKeys keyMap={subKeyMap(componentShortcuts, keyMap)} handlers={handlers} />
                <ObservedCursorControl
                    cursorShortkey={normalizedKeyMap.CANCEL}
                    canvasInstance={canvasInstance}
                    activeControl={activeControl}
                />
                <ObservedSelectControl
                    canvasInstance={canvasInstance}
                    activeControl={activeControl}
                    disabled={controlsDisabled}
                    updateActiveControl={updateActiveControl}
                />
                <ObservedMoveControl canvasInstance={canvasInstance} activeControl={activeControl} />
                <ObservedRotateControl
                    anticlockwiseShortcut={normalizedKeyMap.ANTICLOCKWISE_ROTATION_STANDARD_CONTROLS}
                    clockwiseShortcut={normalizedKeyMap.CLOCKWISE_ROTATION_STANDARD_CONTROLS}
                    rotateFrame={rotateFrame}
                />

                <hr />

                <ObservedFitControl canvasInstance={canvasInstance} />
                <ObservedResizeControl canvasInstance={canvasInstance} activeControl={activeControl} />

                <hr />

                <ObservedToolsControl />
                {
                    rectangleControlVisible && (
                        <ObservedDrawRectangleControl
                            canvasInstance={canvasInstance}
                            isDrawing={activeControl === ActiveControl.DRAW_RECTANGLE}
                            disabled={controlsDisabled}
                        />
                    )
                }
                {
                    polygonControlVisible && (
                        <ObservedDrawPolygonControl
                            canvasInstance={canvasInstance}
                            isDrawing={activeControl === ActiveControl.DRAW_POLYGON}
                            disabled={controlsDisabled}
                        />
                    )
                }
                {
                    polylineControlVisible && (
                        <ObservedDrawPolylineControl
                            canvasInstance={canvasInstance}
                            isDrawing={activeControl === ActiveControl.DRAW_POLYLINE}
                            disabled={controlsDisabled}
                        />
                    )
                }

                <ExtraControlsControl />
            </Layout.Sider>
        </ContainerHeightContext.Provider>
    );
}
