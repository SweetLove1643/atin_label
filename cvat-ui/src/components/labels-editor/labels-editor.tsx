// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, {
    useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState,
} from 'react';
import {
    ExclamationCircleOutlined, MoreOutlined, PlusOutlined,
} from '@ant-design/icons';
import Button from 'antd/lib/button';
import Dropdown from 'antd/lib/dropdown';
import Input from 'antd/lib/input';
import Modal from 'antd/lib/modal';
import Select from 'antd/lib/select';

import ColorPicker from 'components/annotation-page/standard-workspace/objects-side-bar/color-picker';
import CVATTooltip from 'components/common/cvat-tooltip';
import { LabelType, SerializedAttribute, SerializedLabel } from 'cvat-core-wrapper';
import patterns from 'utils/validation-patterns';
import { AttributesEditorHandle } from './attributes-editor';
import {
    formatLabelType,
    idGenerator,
    LabelOptColor,
    parsePastedLabelNames,
    pickDistinctColor,
    STANDARD_LABEL_TYPES,
} from './common';
import LabelRow from './label-row';
import PickFromModelComponent from './pick-from-model';
import RawViewer from './raw-viewer';

type InputRef = React.ComponentRef<typeof Input>;
type DropdownMenuItems = NonNullable<React.ComponentProps<typeof Dropdown>['menu']>['items'];

export interface LabelsEditorHandle {
    commitPending: () => Promise<{ ok: boolean; labels: LabelOptColor[] }>;
}

interface LabelsEditorProps {
    labels: SerializedLabel[];
    onSubmit: (labels: LabelOptColor[]) => void | Promise<unknown>;
    enableFromModelCreator?: boolean;
    showLabelType?: boolean;
}

function normalizeLabel(
    label: SerializedLabel,
    existingUnsavedByName?: Map<string, LabelOptColor>,
): LabelOptColor {
    const existing = typeof label.id === 'number' ? undefined : existingUnsavedByName?.get(label.name);
    const id = typeof label.id === 'number' ? label.id : (existing?.id ?? idGenerator());

    return {
        name: label.name,
        id,
        color: label.color,
        type: label.type || LabelType.ANY,
        sublabels: label.sublabels ?
            label.sublabels.map((sublabel) => normalizeLabel(sublabel)) :
            undefined,
        svg: label.svg,
        has_parent: label.has_parent,
        attributes: (label.attributes || []).map(
            (attr: SerializedAttribute): SerializedAttribute => ({
                id: typeof attr.id === 'number' ? attr.id : idGenerator(),
                name: attr.name,
                input_type: attr.input_type,
                mutable: attr.mutable,
                values: [...attr.values],
                default_value: attr.default_value,
            }),
        ),
    };
}

function findLabelByID(labels: SerializedLabel[], id?: number): SerializedLabel | null {
    if (typeof id !== 'number') {
        return null;
    }

    return labels.find((label: SerializedLabel): boolean => label.id === id) ?? null;
}

function findDeletedAttributes(label: LabelOptColor, originalLabel: SerializedLabel): SerializedAttribute[] {
    const currentAttributeIDs = new Set(
        label.attributes
            .map((attr: SerializedAttribute): number | undefined => attr.id)
            .filter((id: number | undefined): id is number => typeof id === 'number' && id >= 0),
    );

    return originalLabel.attributes
        .filter((attr: SerializedAttribute): boolean => (
            typeof attr.id === 'number' && attr.id >= 0 && !currentAttributeIDs.has(attr.id)
        ))
        .map((attr: SerializedAttribute): SerializedAttribute => ({
            ...attr,
            values: [...attr.values],
            deleted: true,
        }));
}

function serializeLabelForSubmit(
    label: LabelOptColor,
    originalLabels: SerializedLabel[],
): LabelOptColor {
    const originalLabel = findLabelByID(originalLabels, label.id);
    const transformed: LabelOptColor = {
        name: label.name,
        id: typeof label.id === 'number' && label.id >= 0 ? label.id : undefined,
        color: label.color,
        type: label.type ?? LabelType.ANY,
        attributes: label.attributes.map((attr: SerializedAttribute): SerializedAttribute => ({
            ...attr,
            id: typeof attr.id === 'number' && attr.id >= 0 ? attr.id : undefined,
            input_type: attr.input_type.toLowerCase() as SerializedAttribute['input_type'],
            values: [...attr.values],
        })),
    };

    if (label.has_parent) {
        transformed.has_parent = label.has_parent;
    }

    if (originalLabel) {
        transformed.attributes.push(...findDeletedAttributes(label, originalLabel));
    }

    if (label.type === LabelType.SKELETON) {
        transformed.svg = label.svg;
        transformed.sublabels = (label.sublabels || []).map((internalLabel: LabelOptColor) => {
            const originalSublabel = originalLabel ?
                findLabelByID(originalLabel.sublabels || [], internalLabel.id) :
                null;
            return serializeLabelForSubmit(
                internalLabel,
                originalSublabel ? [originalSublabel] : [],
            );
        });
    }

    return transformed;
}

function serializeLabels(labels: LabelOptColor[], originalLabels: SerializedLabel[]): LabelOptColor[] {
    return labels.map((label) => serializeLabelForSubmit(label, originalLabels));
}

const LabelsEditor = React.forwardRef<LabelsEditorHandle, LabelsEditorProps>((props, ref) => {
    const {
        labels,
        onSubmit,
        enableFromModelCreator = true,
        showLabelType = true,
    } = props;

    const [internalLabels, setInternalLabels] = useState<LabelOptColor[]>(() => (
        labels.map((label) => normalizeLabel(label))
    ));
    const [submitting, setSubmitting] = useState(false);

    const [draftName, setDraftName] = useState('');
    const [newLabelType, setNewLabelType] = useState<LabelType>(LabelType.ANY);
    const [customNewColor, setCustomNewColor] = useState<string | null>(null);
    const [addError, setAddError] = useState<string | null>(null);

    const [expandedIds, setExpandedIds] = useState<number[]>([]);
    const [rowDraftNames, setRowDraftNames] = useState<Record<number, string>>({});
    const [rowNameErrors, setRowNameErrors] = useState<Record<number, string>>({});

    const [modelModalOpen, setModelModalOpen] = useState(false);
    const [jsonModalOpen, setJsonModalOpen] = useState(false);

    const addInputRef = useRef<InputRef>(null);
    const attributeEditorRefs = useRef<Record<number, AttributesEditorHandle | null>>({});
    const lastSubmittedOutputRef = useRef<LabelOptColor[] | null>(null);
    const prevPropsLabelsRef = useRef<SerializedLabel[]>(labels);
    const internalLabelsRef = useRef<LabelOptColor[]>(internalLabels);
    internalLabelsRef.current = internalLabels;
    const isMountedRef = useRef(false);

    useEffect(() => {
        if (!isMountedRef.current) {
            isMountedRef.current = true;
            return;
        }

        const prevPropsLabels = prevPropsLabelsRef.current;
        prevPropsLabelsRef.current = labels;

        if (labels === lastSubmittedOutputRef.current) {
            return;
        }

        const unsavedByName = new Map<string, LabelOptColor>();
        for (const item of internalLabelsRef.current) {
            if (typeof item.id === 'number' && item.id < 0) {
                unsavedByName.set(item.name, item);
            }
        }

        const normalized = labels.map((label) => normalizeLabel(label, unsavedByName));
        setInternalLabels(normalized);

        if (labels.length === 0 && prevPropsLabels.length > 0) {
            setDraftName('');
            setCustomNewColor(null);
            setAddError(null);
            setExpandedIds([]);
            setRowDraftNames({});
            setRowNameErrors({});
            return;
        }

        const validIds = new Set(normalized.map((item) => item.id as number));
        setExpandedIds((prev) => prev.filter((id) => validIds.has(id)));
        setRowDraftNames((prev) => Object.fromEntries(
            Object.entries(prev).filter(([idStr]) => validIds.has(Number(idStr))),
        ));
        setRowNameErrors((prev) => Object.fromEntries(
            Object.entries(prev).filter(([idStr]) => validIds.has(Number(idStr))),
        ));
    }, [labels]);

    const nextAutoColor = useMemo(
        () => pickDistinctColor(internalLabels.map((label) => label.color)),
        [internalLabels],
    );
    const effectiveNewColor = customNewColor || nextAutoColor;

    const commitLabels = useCallback(async (nextLabels: LabelOptColor[]): Promise<LabelOptColor[]> => {
        const previousLabels = internalLabelsRef.current;
        const output = serializeLabels(nextLabels, prevPropsLabelsRef.current);

        internalLabelsRef.current = nextLabels;
        setInternalLabels(nextLabels);
        lastSubmittedOutputRef.current = output;

        try {
            const result = onSubmit(output);
            if (result && typeof (result as Promise<unknown>).then === 'function') {
                setSubmitting(true);
                try {
                    await result;
                } finally {
                    setSubmitting(false);
                }
            }
            return output;
        } catch (error) {
            internalLabelsRef.current = previousLabels;
            setInternalLabels(previousLabels);
            lastSubmittedOutputRef.current = null;
            throw error;
        }
    }, [onSubmit]);

    const handleAddSingle = useCallback((): void => {
        if (submitting) {
            return;
        }

        const trimmed = draftName.trim();
        if (!trimmed || !patterns.validateLabelName.pattern.test(trimmed)) {
            setAddError('Label name cannot be empty');
            addInputRef.current?.focus();
            return;
        }

        if (internalLabels.some((label) => label.name === trimmed)) {
            setAddError(`Label "${trimmed}" already exists`);
            addInputRef.current?.focus();
            return;
        }

        const newLabel: LabelOptColor = {
            id: idGenerator(),
            name: trimmed,
            color: effectiveNewColor,
            type: showLabelType ? newLabelType : LabelType.ANY,
            attributes: [],
        };

        const nextLabels = [...internalLabels, newLabel];
        setDraftName('');
        setCustomNewColor(null);
        setAddError(null);
        addInputRef.current?.focus();
        commitLabels(nextLabels).catch(() => {});
    }, [submitting, draftName, internalLabels, effectiveNewColor, showLabelType, newLabelType, commitLabels]);

    const handleAddPaste = useCallback((event: React.ClipboardEvent<HTMLInputElement>): void => {
        const pastedText = event.clipboardData.getData('text');
        if (!/[,\r\n]/.test(pastedText)) {
            return;
        }

        event.preventDefault();
        if (submitting) {
            return;
        }

        const inputEl = event.currentTarget;
        const start = inputEl.selectionStart ?? draftName.length;
        const end = inputEl.selectionEnd ?? draftName.length;
        const combined = `${draftName.slice(0, start)}${pastedText}${draftName.slice(end)}`;
        const parsedNames = parsePastedLabelNames(combined);

        if (parsedNames.length === 0) {
            setAddError('Label name cannot be empty');
            addInputRef.current?.focus();
            return;
        }

        const existingNames = new Set(internalLabels.map((label) => label.name));
        const seenInPaste = new Set<string>();
        const duplicates: string[] = [];
        const validNames: string[] = [];

        for (const name of parsedNames) {
            if (existingNames.has(name) || seenInPaste.has(name)) {
                if (!duplicates.includes(name)) {
                    duplicates.push(name);
                }
            } else {
                seenInPaste.add(name);
                validNames.push(name);
            }
        }

        if (validNames.length === 0) {
            setAddError(
                duplicates.length === 1 ?
                    `Label "${duplicates[0]}" already exists` :
                    `Duplicate label names skipped: ${duplicates.join(', ')}`,
            );
            addInputRef.current?.focus();
            return;
        }

        const usedColors = internalLabels.map((label) => label.color);
        const newLabels: LabelOptColor[] = validNames.map((name, index) => {
            const color = index === 0 && customNewColor ?
                customNewColor :
                pickDistinctColor(usedColors);
            usedColors.push(color);
            return {
                id: idGenerator(),
                name,
                color,
                type: showLabelType ? newLabelType : LabelType.ANY,
                attributes: [],
            };
        });

        const nextLabels = [...internalLabels, ...newLabels];
        setDraftName('');
        setCustomNewColor(null);
        setAddError(
            duplicates.length > 0 ?
                `Skipped duplicate labels: ${duplicates.join(', ')}` :
                null,
        );
        addInputRef.current?.focus();
        commitLabels(nextLabels).catch(() => {});
    }, [submitting, draftName, internalLabels, customNewColor, showLabelType, newLabelType, commitLabels]);

    const handleChangeColor = useCallback((labelId: number, color: string): void => {
        if (submitting) {
            return;
        }

        const normalizedColor = color.toLowerCase();
        const nextLabels = internalLabels.map((label) => (
            label.id === labelId ? { ...label, color: normalizedColor } : label
        ));
        commitLabels(nextLabels).catch(() => {});
    }, [submitting, internalLabels, commitLabels]);

    const handleChangeDraftName = useCallback((labelId: number, value: string): void => {
        setRowDraftNames((prev) => ({ ...prev, [labelId]: value }));
        setRowNameErrors((prev) => {
            if (!(labelId in prev)) {
                return prev;
            }
            const next = { ...prev };
            delete next[labelId];
            return next;
        });
    }, []);

    const handleCancelName = useCallback((labelId: number): void => {
        setRowDraftNames((prev) => {
            if (!(labelId in prev)) {
                return prev;
            }
            const next = { ...prev };
            delete next[labelId];
            return next;
        });
        setRowNameErrors((prev) => {
            if (!(labelId in prev)) {
                return prev;
            }
            const next = { ...prev };
            delete next[labelId];
            return next;
        });
    }, []);

    const handleCommitName = useCallback((labelId: number): void => {
        if (submitting || !(labelId in rowDraftNames)) {
            return;
        }

        const targetLabel = internalLabels.find((label) => label.id === labelId);
        if (!targetLabel) {
            return;
        }

        const trimmed = rowDraftNames[labelId].trim();
        if (trimmed === targetLabel.name) {
            handleCancelName(labelId);
            return;
        }

        if (!trimmed || !patterns.validateLabelName.pattern.test(trimmed)) {
            setRowNameErrors((prev) => ({
                ...prev,
                [labelId]: 'Label name cannot be empty',
            }));
            return;
        }

        if (internalLabels.some((other) => other.id !== labelId && other.name === trimmed)) {
            setRowNameErrors((prev) => ({
                ...prev,
                [labelId]: `Label "${trimmed}" already exists`,
            }));
            return;
        }

        handleCancelName(labelId);
        const nextLabels = internalLabels.map((label) => (
            label.id === labelId ? { ...label, name: trimmed } : label
        ));
        commitLabels(nextLabels).catch(() => {});
    }, [submitting, rowDraftNames, internalLabels, handleCancelName, commitLabels]);

    const handleChangeType = useCallback((labelId: number, nextType: LabelType): void => {
        if (submitting) {
            return;
        }

        const nextLabels = internalLabels.map((label) => (
            label.id === labelId ? { ...label, type: nextType } : label
        ));
        commitLabels(nextLabels).catch(() => {});
    }, [submitting, internalLabels, commitLabels]);

    const handleToggleAttributes = useCallback((labelId: number): void => {
        setExpandedIds((prev) => (
            prev.includes(labelId) ?
                prev.filter((id) => id !== labelId) :
                [...prev, labelId]
        ));
    }, []);

    const handleCancelAttributes = useCallback((labelId: number): void => {
        setExpandedIds((prev) => prev.filter((id) => id !== labelId));
    }, []);

    const handleSaveAttributes = useCallback(
        async (labelId: number, nextAttributes: SerializedAttribute[]): Promise<void> => {
            if (submitting) {
                return;
            }

            const nextLabels = internalLabels.map((label) => (
                label.id === labelId ? { ...label, attributes: nextAttributes } : label
            ));
            await commitLabels(nextLabels);
            setExpandedIds((prev) => prev.filter((id) => id !== labelId));
        },
        [submitting, internalLabels, commitLabels],
    );

    const handleDelete = useCallback((label: LabelOptColor): void => {
        if (submitting) {
            return;
        }

        const labelId = label.id as number;
        const deleteLabel = async (): Promise<void> => {
            const nextLabels = internalLabelsRef.current.filter((item) => item.id !== labelId);
            setExpandedIds((prev) => prev.filter((id) => id !== labelId));
            handleCancelName(labelId);
            await commitLabels(nextLabels);
        };

        if (typeof label.id === 'number' && label.id >= 0) {
            Modal.confirm({
                className: 'cvat-modal-delete-label',
                icon: <ExclamationCircleOutlined />,
                title: `Do you want to delete "${label.name}" label?`,
                content: 'This action cannot be undone. All annotations associated to the label will be deleted.',
                type: 'warning',
                okButtonProps: { type: 'primary', danger: true },
                onOk: () => deleteLabel().catch(() => {}),
            });
        } else {
            deleteLabel().catch(() => {});
        }
    }, [submitting, handleCancelName, commitLabels]);

    const handleCreateFromModel = useCallback((modelLabel: LabelOptColor): void => {
        if (submitting || internalLabels.some((label) => label.name === modelLabel.name)) {
            return;
        }

        const usedColors = internalLabels.map((label) => label.color);
        const generated: LabelOptColor = {
            ...modelLabel,
            id: idGenerator(),
            color: (modelLabel.color || pickDistinctColor(usedColors)).toLowerCase(),
            type: modelLabel.type || LabelType.ANY,
            attributes: (modelLabel.attributes || []).map((attr) => ({
                ...attr,
                id: idGenerator(),
                values: [...attr.values],
            })),
            ...(modelLabel.type === LabelType.SKELETON && modelLabel.sublabels ? {
                sublabels: modelLabel.sublabels.map((sublabel) => ({
                    ...sublabel,
                    id: idGenerator(),
                    type: sublabel.type || LabelType.POINTS,
                    has_parent: true,
                    attributes: (sublabel.attributes || []).map((attr) => ({
                        ...attr,
                        id: idGenerator(),
                        values: [...attr.values],
                    })),
                })),
            } : {}),
        };

        commitLabels([...internalLabels, generated]).catch(() => {});
    }, [submitting, internalLabels, commitLabels]);

    const handleRawSubmit = useCallback(async (rawLabels: LabelOptColor[]): Promise<void> => {
        await commitLabels(rawLabels);
        const validIds = new Set(rawLabels.map((label) => label.id as number));
        setExpandedIds((prev) => prev.filter((id) => validIds.has(id)));
        setRowDraftNames({});
        setRowNameErrors({});
        setJsonModalOpen(false);
    }, [commitLabels]);

    useImperativeHandle(ref, () => ({
        commitPending: async (): Promise<{ ok: boolean; labels: LabelOptColor[] }> => {
            const currentOutput = serializeLabels(internalLabels, prevPropsLabelsRef.current);
            if (submitting) {
                return { ok: false, labels: currentOutput };
            }

            let workingLabels = [...internalLabels];
            let changed = false;

            const draftEntries = Object.entries(rowDraftNames);
            if (draftEntries.length > 0) {
                const nextErrors: Record<number, string> = { ...rowNameErrors };
                let hasRowError = false;

                for (const [idStr, value] of draftEntries) {
                    const id = Number(idStr);
                    const index = workingLabels.findIndex((item) => item.id === id);
                    if (index === -1) {
                        continue;
                    }

                    const trimmed = value.trim();
                    if (trimmed === workingLabels[index].name) {
                        delete nextErrors[id];
                        continue;
                    }

                    if (!trimmed || !patterns.validateLabelName.pattern.test(trimmed)) {
                        nextErrors[id] = 'Label name cannot be empty';
                        hasRowError = true;
                        continue;
                    }

                    if (workingLabels.some((other) => other.id !== id && other.name === trimmed)) {
                        nextErrors[id] = `Label "${trimmed}" already exists`;
                        hasRowError = true;
                        continue;
                    }

                    delete nextErrors[id];
                    workingLabels = workingLabels.map((item, idx) => (
                        idx === index ? { ...item, name: trimmed } : item
                    ));
                    changed = true;
                }

                if (hasRowError) {
                    setRowNameErrors(nextErrors);
                    return { ok: false, labels: currentOutput };
                }

                setRowDraftNames({});
                setRowNameErrors({});
            }

            for (const [idStr, editorHandle] of Object.entries(attributeEditorRefs.current)) {
                const id = Number(idStr);
                if (!editorHandle || !editorHandle.isDirty()) {
                    continue;
                }

                const result = await editorHandle.commitIfDirty();
                if (!result.ok) {
                    // show the invalid fields, the row may be collapsed
                    setExpandedIds((prev) => (prev.includes(id) ? prev : [...prev, id]));
                    return { ok: false, labels: currentOutput };
                }

                if (result.attributes) {
                    workingLabels = workingLabels.map((item) => (
                        item.id === id ? { ...item, attributes: result.attributes as SerializedAttribute[] } : item
                    ));
                    changed = true;
                }
            }

            const trimmedNewName = draftName.trim();
            if (trimmedNewName.length > 0) {
                if (!patterns.validateLabelName.pattern.test(trimmedNewName)) {
                    setAddError('Label name cannot be empty');
                    addInputRef.current?.focus();
                    return { ok: false, labels: currentOutput };
                }

                if (workingLabels.some((item) => item.name === trimmedNewName)) {
                    setAddError(`Label "${trimmedNewName}" already exists`);
                    addInputRef.current?.focus();
                    return { ok: false, labels: currentOutput };
                }

                workingLabels = [
                    ...workingLabels,
                    {
                        id: idGenerator(),
                        name: trimmedNewName,
                        color: effectiveNewColor,
                        type: showLabelType ? newLabelType : LabelType.ANY,
                        attributes: [],
                    },
                ];
                setDraftName('');
                setCustomNewColor(null);
                setAddError(null);
                changed = true;
            } else if (draftName.length > 0) {
                setDraftName('');
                setAddError(null);
            }

            if (changed) {
                try {
                    const output = await commitLabels(workingLabels);
                    return { ok: true, labels: output };
                } catch {
                    return { ok: false, labels: currentOutput };
                }
            }

            return { ok: true, labels: currentOutput };
        },
    }), [
        internalLabels,
        submitting,
        rowDraftNames,
        rowNameErrors,
        draftName,
        effectiveNewColor,
        showLabelType,
        newLabelType,
        commitLabels,
    ]);

    const moreMenuItems: DropdownMenuItems = useMemo(() => {
        const items: NonNullable<DropdownMenuItems> = [];
        if (enableFromModelCreator) {
            items.push({
                key: 'from-model',
                label: 'From model',
                onClick: () => setModelModalOpen(true),
            });
        }
        items.push({
            key: 'edit-json',
            label: 'Edit as JSON',
            onClick: () => setJsonModalOpen(true),
        });
        return items;
    }, [enableFromModelCreator]);

    const labelNames = useMemo(
        () => internalLabels.map((label) => label.name),
        [internalLabels],
    );

    return (
        <div
            className={`cvat-labels-editor${showLabelType ? '' : ' cvat-labels-editor-no-type'}`}
        >
            <div className='cvat-labels-editor-header'>
                <div className='cvat-labels-editor-cell-color' />
                <div className='cvat-labels-editor-header-label'>Name</div>
                {showLabelType && (
                    <div className='cvat-labels-editor-header-label'>Type</div>
                )}
                <div className='cvat-labels-editor-header-label'>Attributes</div>
                <div className='cvat-labels-editor-cell-action'>
                    <Dropdown menu={{ items: moreMenuItems }} trigger={['click']} placement='bottomRight'>
                        <Button
                            size='small'
                            type='text'
                            className='cvat-labels-editor-more-button'
                            aria-label='More label actions'
                            icon={<MoreOutlined />}
                        >
                            More
                        </Button>
                    </Dropdown>
                </div>
            </div>

            <div className='cvat-labels-editor-body'>
                {internalLabels.map((label) => {
                    const labelId = label.id as number;
                    const rowDraft = labelId in rowDraftNames ? rowDraftNames[labelId] : label.name;
                    return (
                        <LabelRow
                            key={labelId}
                            label={label}
                            draftName={rowDraft}
                            nameError={rowNameErrors[labelId]}
                            expanded={expandedIds.includes(labelId)}
                            showLabelType={showLabelType}
                            submitting={submitting}
                            attributeEditorRef={(instance) => {
                                if (instance) {
                                    attributeEditorRefs.current[labelId] = instance;
                                } else {
                                    delete attributeEditorRefs.current[labelId];
                                }
                            }}
                            onChangeColor={handleChangeColor}
                            onChangeDraftName={handleChangeDraftName}
                            onCommitName={handleCommitName}
                            onCancelName={handleCancelName}
                            onChangeType={handleChangeType}
                            onToggleAttributes={handleToggleAttributes}
                            onSaveAttributes={handleSaveAttributes}
                            onCancelAttributes={handleCancelAttributes}
                            onDelete={handleDelete}
                        />
                    );
                })}
            </div>

            <div className='cvat-labels-editor-add-wrapper'>
                <div className='cvat-labels-editor-row cvat-labels-editor-add-row'>
                    <div className='cvat-labels-editor-cell-color'>
                        <ColorPicker
                            key={effectiveNewColor}
                            value={effectiveNewColor}
                            resetVisible={false}
                            placement='bottomLeft'
                            onChange={(color: string) => {
                                setCustomNewColor(color ? color.toLowerCase() : null);
                            }}
                        >
                            <CVATTooltip title='Choose color for new label'>
                                <button
                                    type='button'
                                    className='cvat-labels-editor-color-swatch'
                                    aria-label='New label color'
                                    style={{ backgroundColor: effectiveNewColor }}
                                />
                            </CVATTooltip>
                        </ColorPicker>
                    </div>

                    <div className='cvat-labels-editor-cell-name'>
                        <Input
                            ref={addInputRef}
                            size='small'
                            className='cvat-labels-editor-add-input'
                            placeholder='Add label (Enter to add, or paste comma/newline list)'
                            aria-label='New label name'
                            value={draftName}
                            status={addError ? 'error' : undefined}
                            autoComplete='off'
                            onChange={(event) => {
                                setDraftName(event.target.value);
                                if (addError) {
                                    setAddError(null);
                                }
                            }}
                            onKeyDown={(event) => {
                                if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
                                    event.preventDefault();
                                    handleAddSingle();
                                } else if (event.key === 'Escape') {
                                    event.preventDefault();
                                    setDraftName('');
                                    setAddError(null);
                                }
                            }}
                            onPaste={handleAddPaste}
                        />
                    </div>

                    {showLabelType && (
                        <div className='cvat-labels-editor-cell-type'>
                            <Select
                                size='small'
                                className='cvat-labels-editor-add-type'
                                aria-label='New label shape type'
                                value={newLabelType}
                                showSearch={false}
                                popupMatchSelectWidth={false}
                                onChange={(value: LabelType) => setNewLabelType(value)}
                            >
                                {STANDARD_LABEL_TYPES.map((typeOption) => (
                                    <Select.Option
                                        key={typeOption}
                                        value={typeOption}
                                        className={`cvat-label-type-option-${typeOption}`}
                                    >
                                        {formatLabelType(typeOption)}
                                    </Select.Option>
                                ))}
                            </Select>
                        </div>
                    )}

                    <div className='cvat-labels-editor-cell-attributes' />

                    <div className='cvat-labels-editor-cell-action'>
                        <Button
                            size='small'
                            type='primary'
                            ghost
                            className='cvat-labels-editor-add-button'
                            aria-label='Add label'
                            icon={<PlusOutlined />}
                            loading={submitting}
                            onMouseDown={(event) => event.preventDefault()}
                            onClick={handleAddSingle}
                        >
                            Add
                        </Button>
                    </div>
                </div>

                {addError && (
                    <div className='cvat-labels-editor-inline-error' role='alert'>
                        {addError}
                    </div>
                )}
            </div>

            {enableFromModelCreator && (
                <Modal
                    title='Pick labels from model'
                    open={modelModalOpen}
                    onCancel={() => setModelModalOpen(false)}
                    footer={null}
                    destroyOnClose
                    width={680}
                    className='cvat-labels-editor-model-modal'
                >
                    <PickFromModelComponent
                        labelNames={labelNames}
                        submitting={submitting}
                        onCreate={handleCreateFromModel}
                        onCancel={() => setModelModalOpen(false)}
                    />
                </Modal>
            )}

            <Modal
                title='Edit labels as JSON'
                open={jsonModalOpen}
                onCancel={() => setJsonModalOpen(false)}
                footer={null}
                destroyOnClose
                width={720}
                className='cvat-labels-editor-json-modal'
            >
                <RawViewer
                    labels={internalLabels}
                    submitting={submitting}
                    onSubmit={handleRawSubmit}
                    onCancel={() => setJsonModalOpen(false)}
                />
            </Modal>
        </div>
    );
});

export default React.memo(LabelsEditor);
