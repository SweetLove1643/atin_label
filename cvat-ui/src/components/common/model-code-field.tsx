// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './model-code-field.scss';
import React, { useEffect, useRef, useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import AutoComplete from 'antd/lib/auto-complete';
import Input from 'antd/lib/input';
import Text from 'antd/lib/typography/Text';

import { getModelsAsync } from 'actions/models-actions';
import { Project, Task } from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';

interface Props {
    instance: Project | Task;
    onSave: () => Promise<unknown>;
}

function canEdit(instance: Project | Task, user: CombinedState['auth']['user']): boolean {
    if (!user) return false;
    // roles inside an organization are only known to the server, it answers in place
    if (user.isSuperuser || user.groups.includes('admin') || instance.organizationId) return true;
    return [instance.owner?.id, instance.assignee?.id].includes(user.id);
}

function ModelCodeField({ instance, onSave }: Readonly<Props>): JSX.Element {
    const dispatch = useDispatch();
    const user = useSelector((state: CombinedState) => state.auth.user);
    const { detectors, initialized, fetching } = useSelector((state: CombinedState) => state.models);
    const project = useSelector((state: CombinedState) => (
        'projectId' in instance ?
            state.projects.current.find((item) => item.id === instance.projectId) : undefined
    ));
    const [value, setValue] = useState(instance.modelCode ?? '');
    const [error, setError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);
    const savingRef = useRef(false);
    const synced = useRef({ id: instance.id, code: instance.modelCode ?? null });

    useEffect(() => {
        if (!fetching) dispatch(getModelsAsync());
    }, []);

    useEffect(() => {
        const current = instance.modelCode ?? null;
        // a refused code is taken back from the instance: the typed text and the error must stay
        if (savingRef.current || (synced.current.id === instance.id && synced.current.code === current)) return;
        synced.current = { id: instance.id, code: current };
        setValue(current ?? '');
        setError(null);
    }, [instance.id, instance.modelCode]);

    const save = async (typed: string): Promise<void> => {
        const code = typed.trim() || null;
        const previous = instance.modelCode ?? null;
        if (savingRef.current) return;
        if (code === previous) {
            setError(null);
            return;
        }
        if (code !== null && !/^\d{5}$/.test(code)) {
            setError('A model code is a number of 5 digits.');
            return;
        }

        savingRef.current = true;
        setSaving(true);
        setError(null);
        try {
            // cvat-core instances are saved by changing them
            // eslint-disable-next-line no-param-reassign
            instance.modelCode = code;
            await onSave();
            synced.current = { id: instance.id, code };
        } catch (exception) {
            // a later save of other fields must not send the refused code again
            // eslint-disable-next-line no-param-reassign
            instance.modelCode = previous;
            setError(exception instanceof Error ? exception.message : String(exception));
        } finally {
            savingRef.current = false;
            setSaving(false);
        }
    };

    const effectiveCode = 'effectiveModelCode' in instance ? instance.effectiveModelCode : instance.modelCode;
    const inherited = !instance.modelCode && Boolean(effectiveCode);
    const code = effectiveCode ?? project?.modelCode ?? null;
    const model = detectors.find((item) => item.code === code);
    const description = [code, model?.name].filter(Boolean).join(' ');

    return (
        <div className='cvat-model-code-field'>
            <Text type='secondary'>Model code</Text>
            {canEdit(instance, user) ? (
                <AutoComplete
                    value={value}
                    disabled={saving}
                    backfill
                    defaultActiveFirstOption={false}
                    popupMatchSelectWidth={false}
                    options={detectors.filter((item) => item.code).map((item) => ({
                        value: item.code as string,
                        label: `${item.code} - ${item.name}`,
                    }))}
                    filterOption={(typed, option) => Boolean(option?.label.toLowerCase().includes(typed.toLowerCase()))}
                    onChange={(typed: string) => setValue(typed)}
                    onSelect={(selected: string) => { save(selected); }}
                    onBlur={() => { save(value); }}
                >
                    <Input
                        maxLength={5}
                        status={error ? 'error' : undefined}
                        placeholder='5 digits'
                        aria-label='Model code'
                        onPressEnter={(event) => { save(event.currentTarget.value); }}
                    />
                </AutoComplete>
            ) : (
                <Text>{instance.modelCode ?? '—'}</Text>
            )}
            {error && <Text type='danger'>{error}</Text>}
            {code && !error && (
                <>
                    <Text type='secondary'>
                        {inherited ? `From project: ${description}` : model?.name}
                    </Text>
                    {initialized && !fetching && !model && (
                        <Text type='warning'>No ready model has this code. It may be deleted or disabled.</Text>
                    )}
                </>
            )}
        </div>
    );
}

export default React.memo(ModelCodeField);
