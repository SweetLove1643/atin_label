// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// The model of the job runs on every opened image. Its objects are only suggestions: they are drawn
// over the canvas and get into the annotations when the user applies them.

import React, {
    useEffect, useMemo, useRef, useState, useSyncExternalStore,
} from 'react';
import ReactDOM from 'react-dom';
import { useDispatch, useSelector, useStore } from 'react-redux';
import Button from 'antd/lib/button';
import Tag from 'antd/lib/tag';
import { CheckOutlined, CloseOutlined, LoadingOutlined } from '@ant-design/icons';

import {
    chooseSettings, getSuggestionStatus, pickSuggestion, SUGGESTION_DELAY_MS,
    SuggestionLabel, SuggestionPreset, SuggestionSettings, SuggestionStore,
} from 'cvat-core/src/model-suggestions';
import { getBoundingBox, mergeReautoResults, ReautoObject } from 'cvat-core/src/reauto-merge';
import {
    DimensionType, getCore, Job, JobState, Label, MLModel, ObjectState, ObjectType,
} from 'cvat-core-wrapper';
import { Canvas } from 'cvat-canvas-wrapper';
import { ActiveControl, CombinedState, Workspace } from 'reducers';
import { replaceAnnotationsAsync } from 'actions/annotation-actions';
import { getModelsAsync } from 'actions/models-actions';
import { registerComponentShortcuts } from 'actions/shortcuts-actions';
import CVATTooltip from 'components/common/cvat-tooltip';
import createStatesFromDetections, {
    type DetectorResults,
} from 'components/annotation-page/standard-workspace/controls-side-bar/detection-states';
import { PreviewShape, toReautoObject } from 'components/annotation-page/standard-workspace/controls-side-bar/reauto-preview';
import { useReautoPreviewOpen } from 'components/annotation-page/standard-workspace/controls-side-bar/reauto-preview-flag';
import { ShortcutScope } from 'utils/enums';
import { ThunkDispatch } from 'utils/redux';
import { subKeyMap } from 'utils/component-subkeymap';
import GlobalHotKeys from 'utils/mousetrap-react';

const core = getCore();

// Lives as long as the page, so returning to an image or a job doesn't run the model again
const store = new SuggestionStore<DetectorResults, ReautoObject>();

// The pointer can move a few pixels during a click
const CLICK_DISTANCE = 4;
const HIT_TOLERANCE = 5;

const componentShortcuts = {
    APPLY_SUGGESTIONS: {
        name: 'Apply all suggestions',
        description: 'Add all objects suggested by the model to the image',
        sequences: ['shift+a'],
        scope: ShortcutScope.ANNOTATION_PAGE,
    },
    REJECT_SUGGESTIONS: {
        name: 'Reject all suggestions',
        description: 'Drop all objects suggested by the model for the image',
        sequences: ['shift+r'],
        scope: ShortcutScope.ANNOTATION_PAGE,
    },
};

registerComponentShortcuts(componentShortcuts);

const statusTexts = {
    running: 'Model is running',
    empty: 'No objects found',
    unmatched: 'No label matches the model',
    unavailable: 'Model unavailable',
};

function toSuggestionLabel(label: Label): SuggestionLabel {
    return {
        name: label.name,
        type: label.type,
        attributes: label.attributes.map((attribute) => ({ name: attribute.name })),
        sublabels: label.structure?.sublabels.map(toSuggestionLabel),
    };
}

async function fetchPresets(projectId: number | null): Promise<SuggestionPreset[]> {
    if (projectId === null) return [];
    const presets = await core.lambda.presets.list({ projectId });
    return [...presets];
}

interface Suggestion {
    state: ObjectState;
    object: ReautoObject;
}

interface OverlayProps {
    canvasInstance: Canvas;
    frameWidth: number;
    frameHeight: number;
    suggestions: Suggestion[]; // shapes only
    clickable: boolean;
    onAccept(suggestion: Suggestion): void;
}

// The overlay never takes pointer events, so zooming, dragging and drawing work as before.
// Clicks are picked from the events of the canvas by coordinates.
function SuggestionsOverlay(props: Readonly<OverlayProps>): JSX.Element | null {
    const {
        canvasInstance, frameWidth, frameHeight, suggestions, clickable, onAccept,
    } = props;
    const svgRef = useRef<SVGSVGElement>(null);
    const [scale, setScale] = useState(canvasInstance.geometry.scale || 1);
    const [hovered, setHovered] = useState<ObjectState | null>(null);

    useEffect(() => {
        const updateScale = (): void => setScale(canvasInstance.geometry.scale || 1);
        const events = ['canvas.zoom', 'canvas.fit', 'canvas.reshape'];
        events.forEach((name) => canvasInstance.html().addEventListener(name, updateScale));
        return () => events.forEach((name) => canvasInstance.html().removeEventListener(name, updateScale));
    }, [canvasInstance]);

    useEffect(() => {
        if (!clickable) return undefined;
        const canvas = canvasInstance.html();
        let pressed: { suggestion: Suggestion; x: number; y: number } | null = null;

        const pick = (event: MouseEvent): Suggestion | null => {
            const matrix = svgRef.current?.getScreenCTM();
            const target = event.target as Element;
            // resize and rotation points of the active object keep their clicks
            if (!matrix || target.closest('[class*="svg_select"]')) return null;
            const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
            const shapes = suggestions.map(({ object }) => ({
                shapeType: object.shapeType,
                points: object.points,
                rotation: object.rotation,
                elements: object.elements,
                box: getBoundingBox(object) ?? [0, 0, 0, 0] as [number, number, number, number],
            }));
            const index = pickSuggestion(
                shapes,
                point.x,
                point.y,
                HIT_TOLERANCE / (canvasInstance.geometry.scale || 1),
                !!target.closest('.cvat_canvas_shape'),
            );
            return index === null ? null : suggestions[index];
        };

        const onMouseMove = (event: MouseEvent): void => {
            const suggestion = event.buttons ? null : pick(event);
            setHovered(suggestion?.state ?? null);
            canvas.style.cursor = suggestion ? 'pointer' : '';
        };
        const onMouseDown = (event: MouseEvent): void => {
            const modified = event.ctrlKey || event.shiftKey || event.altKey || event.metaKey;
            const suggestion = event.button === 0 && !modified ? pick(event) : null;
            pressed = suggestion && { suggestion, x: event.clientX, y: event.clientY };
        };
        const onMouseUp = (event: MouseEvent): void => {
            if (pressed && Math.hypot(event.clientX - pressed.x, event.clientY - pressed.y) < CLICK_DISTANCE) {
                onAccept(pressed.suggestion);
            }
            pressed = null;
        };
        const onMouseLeave = (): void => setHovered(null);

        canvas.addEventListener('mousemove', onMouseMove);
        canvas.addEventListener('mousedown', onMouseDown, true);
        canvas.addEventListener('mouseleave', onMouseLeave);
        window.document.addEventListener('mouseup', onMouseUp);
        return () => {
            canvas.removeEventListener('mousemove', onMouseMove);
            canvas.removeEventListener('mousedown', onMouseDown, true);
            canvas.removeEventListener('mouseleave', onMouseLeave);
            window.document.removeEventListener('mouseup', onMouseUp);
            canvas.style.cursor = '';
        };
    }, [canvasInstance, suggestions, clickable, onAccept]);

    const board = window.document.getElementById('cvat_canvas_attachment_board');
    const { offset } = canvasInstance.geometry;

    return board && ReactDOM.createPortal(
        <svg
            ref={svgRef}
            className='cvat-model-suggestions-overlay'
            width={frameWidth + offset * 2}
            height={frameHeight + offset * 2}
            viewBox={`${-offset} ${-offset} ${frameWidth + offset * 2} ${frameHeight + offset * 2}`}
        >
            {suggestions.map(({ state }, index) => (
                <g
                    // eslint-disable-next-line react/no-array-index-key
                    key={index}
                    className={clickable && state === hovered ?
                        'cvat-model-suggestion cvat-model-suggestion-hovered' : 'cvat-model-suggestion'}
                >
                    <PreviewShape state={state} scale={scale} />
                </g>
            ))}
        </svg>,
        board,
    );
}

function ModelSuggestions({ job, code }: Readonly<{ job: Job; code: string }>): JSX.Element {
    const dispatch = useDispatch<ThunkDispatch>();
    const frame = useSelector((state: CombinedState) => state.annotation.player.frame.number);
    const frameData = useSelector((state: CombinedState) => state.annotation.player.frame.data);
    const playing = useSelector((state: CombinedState) => state.annotation.player.playing);
    const states = useSelector((state: CombinedState) => state.annotation.annotations.states);
    const zOrder = useSelector((state: CombinedState) => state.annotation.annotations.zLayer.cur);
    const labels = useSelector((state: CombinedState) => state.annotation.job.labels);
    const canvasInstance = useSelector((state: CombinedState) => state.annotation.canvas.instance) as Canvas;
    const activeControl = useSelector((state: CombinedState) => state.annotation.canvas.activeControl);
    const detectors = useSelector((state: CombinedState) => state.models.detectors);
    const modelsReady = useSelector((state: CombinedState) => state.models.initialized && !state.models.fetching);
    const needModels = useSelector((state: CombinedState) => !state.models.initialized && !state.models.fetching);
    const keyMap = useSelector((state: CombinedState) => state.shortcuts.keyMap);
    const previewOpen = useReautoPreviewOpen();
    const version = useSyncExternalStore(store.subscribe, store.getVersion);

    const model: MLModel | undefined = detectors.find((item: MLModel) => item.code === code);
    const key = `${job.id}:${frame}`;
    const paused = previewOpen || playing || !!frameData?.deleted;

    const [presets, setPresets] = useState<SuggestionPreset[] | null>(null);
    const [existing, setExisting] = useState<{ key: string; states: ObjectState[] } | null>(null);
    const applying = useRef(false);
    const reduxStore = useStore<CombinedState>();
    const undoDepth = useSelector((state: CombinedState) => state.annotation.annotations.history.undo.length);
    // What was accepted and how long the history was after it: a shorter one means it was undone
    const accepted = useRef<{ key: string; objects: ReautoObject[]; depth: number }[]>([]);

    useEffect(() => {
        accepted.current = [];
    }, [job]);

    useEffect(() => {
        const undone = accepted.current.filter(({ depth }) => depth > undoDepth);
        if (!undone.length) return;
        accepted.current = accepted.current.filter((item) => !undone.includes(item));
        undone.forEach((item) => store.removeHandled(item.key, item.objects));
    }, [undoDepth]);

    useEffect(() => {
        if (needModels) dispatch(getModelsAsync());
    }, [needModels]);

    useEffect(() => {
        let mounted = true;
        setPresets(null);
        fetchPresets(job.projectId)
            .catch(() => [] as SuggestionPreset[])
            .then((list) => {
                if (mounted) setPresets(list);
            });
        return () => {
            mounted = false;
        };
    }, [job]);

    const settings: SuggestionSettings | null = useMemo(() => (
        model && presets ? chooseSettings(model, labels.map(toSuggestionLabel), presets) : null
    ), [model, presets, labels]);

    useEffect(() => {
        if (settings) store.setSignature(settings.signature);
    }, [settings]);

    const result = settings ? store.get(key) : null;
    const failed = store.isFailed(key);
    const runnable = !!model && !!settings && !!Object.keys(settings.mapping).length && !paused;

    useEffect(() => {
        if (!runnable || result || failed || store.busy) return undefined;
        let cancelled = false;
        const timer = window.setTimeout(() => {
            // The default preset could be changed since the last request
            fetchPresets(job.projectId).catch(() => presets as SuggestionPreset[]).then((list) => {
                if (cancelled) return;
                const fresh = chooseSettings(model as MLModel, labels.map(toSuggestionLabel), list);
                if (fresh.signature !== settings!.signature) {
                    setPresets(list);
                    return;
                }

                store.request(key, async () => await core.lambda.call(job.taskId, model as MLModel, {
                    type: 'annotate_frame',
                    frame,
                    job: job.id,
                    mapping: fresh.mapping,
                    conv_mask_to_poly: fresh.convMaskToPoly,
                    ...(fresh.threshold === null ? {} : { threshold: fresh.threshold }),
                }) as DetectorResults);
            });
        }, SUGGESTION_DELAY_MS);
        return () => {
            cancelled = true;
            window.clearTimeout(timer);
        };
    }, [key, settings, runnable, result, failed, version]);

    // The visible states can be filtered, duplicates are searched among all objects of the image
    useEffect(() => {
        let mounted = true;
        job.annotations.get(frame, false, []).then((objects: ObjectState[]) => {
            if (!mounted) return;
            const visible = objects.filter((object) => !object.outside);
            setExisting({ key: `${job.id}:${frame}`, states: visible });
        }).catch(() => {});
        return () => {
            mounted = false;
        };
    }, [job, frame, states]);

    const suggestions: Suggestion[] = useMemo(() => {
        if (!result || paused || existing?.key !== key) return [];
        const known = (id: number): boolean => labels.some((label: Label) => label.id === id);
        const objects = createStatesFromDetections({
            tags: result.tags.filter((tag) => known(tag.label_id)),
            shapes: result.shapes.filter((shape) => known(shape.label_id)),
        } as DetectorResults, frame, labels, zOrder);
        const converted = objects.map(toReautoObject);
        const { add } = mergeReautoResults(
            [...existing.states.map(toReautoObject), ...store.getHandled(key)], converted, { mode: 'add_missing' },
        );
        return add.map((index) => ({ state: objects[index], object: converted[index] }));
    }, [result, existing, paused, key, labels, zOrder, version]);

    const shapes = useMemo(
        () => suggestions.filter(({ object }) => object.objectType !== ObjectType.TAG), [suggestions],
    );
    const tags = suggestions.filter(({ object }) => object.objectType === ObjectType.TAG);

    const accept = async (chosen: Suggestion[]): Promise<void> => {
        if (!chosen.length || applying.current) return;
        applying.current = true;
        const objects = chosen.map(({ object }) => object);
        store.addHandled(key, objects);
        const added = await dispatch(replaceAnnotationsAsync([], chosen.map(({ state }) => state)));
        if (added) {
            const depth = reduxStore.getState().annotation.annotations.history.undo.length;
            accepted.current.push({ key, objects, depth });
        } else {
            store.removeHandled(key, objects);
        }
        applying.current = false;
    };

    const rejectAll = (): void => {
        if (suggestions.length) store.addHandled(key, suggestions.map(({ object }) => object));
    };

    // The overlay keeps its listeners while the suggestions are the same
    const acceptRef = useRef(accept);
    acceptRef.current = accept;
    const acceptOne = useMemo(() => (suggestion: Suggestion) => {
        acceptRef.current([suggestion]);
    }, []);

    const retry = (): void => {
        if (model) {
            store.retry();
        } else {
            dispatch(getModelsAsync());
        }
    };

    const status = paused ? 'ready' : getSuggestionStatus({
        modelsReady,
        hasModel: !!model,
        mapping: settings?.mapping ?? null,
        resultsCount: result ? result.shapes.length + result.tags.length : null,
        failed,
    });

    const handlers: Record<keyof typeof componentShortcuts, (event?: KeyboardEvent) => void> = {
        APPLY_SUGGESTIONS: (event?: KeyboardEvent) => {
            event?.preventDefault();
            accept(suggestions);
        },
        REJECT_SUGGESTIONS: (event?: KeyboardEvent) => {
            event?.preventDefault();
            rejectAll();
        },
    };

    const subKeys = subKeyMap(componentShortcuts, keyMap);
    const shortcuts = Object.fromEntries(Object.entries(subKeys).map(([name, item]) => (
        [name, item.sequences.join(', ')]
    )));
    const buttonStyle: React.CSSProperties = {
        pointerEvents: suggestions.length ? 'initial' : 'none',
        opacity: suggestions.length ? 1 : 0.5,
    };

    return (
        <>
            <GlobalHotKeys keyMap={subKeys} handlers={handlers} />
            <CVATTooltip overlay={`Apply all suggestions ${shortcuts.APPLY_SUGGESTIONS}`}>
                <Button
                    style={buttonStyle}
                    type='link'
                    className='cvat-annotation-header-apply-suggestions-button cvat-annotation-header-button'
                    disabled={!suggestions.length}
                    onClick={() => accept(suggestions)}
                >
                    <CheckOutlined />
                    <span>{`Apply all (${suggestions.length})`}</span>
                </Button>
            </CVATTooltip>
            <CVATTooltip overlay={`Reject all suggestions ${shortcuts.REJECT_SUGGESTIONS}`}>
                <Button
                    style={buttonStyle}
                    type='link'
                    className='cvat-annotation-header-reject-suggestions-button cvat-annotation-header-button'
                    disabled={!suggestions.length}
                    onClick={rejectAll}
                >
                    <CloseOutlined />
                    <span>Reject all</span>
                </Button>
            </CVATTooltip>
            {status !== 'ready' && (
                <div className={`cvat-model-suggestions-state cvat-model-suggestions-state-${status}`}>
                    {status === 'running' && <LoadingOutlined />}
                    <span>{statusTexts[status]}</span>
                    {status === 'unavailable' && (
                        <Button type='link' size='small' className='cvat-model-suggestions-retry-button' onClick={retry}>
                            Retry
                        </Button>
                    )}
                </div>
            )}
            {!!tags.length && (
                <div className='cvat-model-suggestions-tags'>
                    {tags.map((suggestion, index) => (
                        <Tag
                            // eslint-disable-next-line react/no-array-index-key
                            key={index}
                            className='cvat-model-suggestion-tag'
                            onClick={() => accept([suggestion])}
                        >
                            {suggestion.state.label.name}
                        </Tag>
                    ))}
                </div>
            )}
            {!!shapes.length && frameData && (
                <SuggestionsOverlay
                    canvasInstance={canvasInstance}
                    frameWidth={frameData.width}
                    frameHeight={frameData.height}
                    suggestions={shapes}
                    clickable={activeControl === ActiveControl.CURSOR}
                    onAccept={acceptOne}
                />
            )}
        </>
    );
}

// Renders nothing for jobs where the suggestions don't work
function ModelSuggestionsGate(): JSX.Element | null {
    const job = useSelector((state: CombinedState) => state.annotation.job.instance) as Job | null | undefined;
    const workspace = useSelector((state: CombinedState) => state.annotation.workspace);
    const code = job?.effectiveModelCode;

    if (
        !job || !code || workspace !== Workspace.STANDARD ||
        job.dimension !== DimensionType.DIMENSION_2D || job.state === JobState.COMPLETED
    ) {
        return null;
    }

    return <ModelSuggestions job={job} code={code} />;
}

export default React.memo(ModelSuggestionsGate);
