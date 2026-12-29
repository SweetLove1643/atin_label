// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import {
    SerializedApiToken, SerializedAutolabelPreset, SerializedUser,
} from './server-response-types';
import { JobType } from './enums';
import { Camelized, CamelizedV2 } from './type-utils';

export interface APICommonFilterParams {
    page?: number;
    page_size?: number;
    filter?: string;
    sort?: string;
    org_id?: number;
    org?: string;
    search?: string;
}

export interface ProjectsFilter extends APICommonFilterParams {
    id?: number;
}

export type TasksFilter = ProjectsFilter & { ordering?: string; }; // TODO: Need to clarify how "ordering" is used
export type JobsFilter = ProjectsFilter & {
    task_id?: number;
    type?: JobType;
};

export interface APIApiTokensFilter extends APICommonFilterParams {
    id?: number;
    owner?: number;
    created_date?: string;
    updated_date?: string;
    expiry_date?: string;
    last_used_date?: string;
    read_only?: boolean;
    name?: string;
}
export type ApiTokensFilter = CamelizedV2<APIApiTokensFilter>;

export type APIOrganizationMembersFilter = APICommonFilterParams;
export type OrganizationMembersFilter = Camelized<APIOrganizationMembersFilter>;

export type APIApiTokenModifiableFields = Partial<Pick<SerializedApiToken, 'name' | 'expiry_date' | 'read_only'>>;
export type ApiTokenModifiableFields = CamelizedV2<APIApiTokenModifiableFields>;

export type APIUserModifiableFields = Partial<Pick<SerializedUser,
    | 'username'
    | 'first_name'
    | 'last_name'
    | 'cvat_usage_reason'
    | 'primary_role'
    | 'planned_activities'
    | 'data_types'
    | 'discovery_source'
>>;
export type UserModifiableFields = Camelized<APIUserModifiableFields>;

// Fields an administrator sends to the users API
export interface UserData {
    username: string;
    email: string;
    first_name: string;
    last_name: string;
    groups: ('user' | 'admin' | 'worker')[];
    is_active: boolean;
}

export interface HubUploadOptions {
    onProgress?: (percent: number, loaded: number, total: number) => void;
    signal?: AbortSignal;
}

export interface HubInspectPayload {
    framework?: string;
    task?: string;
}

export interface HubRegisterModelPayload {
    upload_id: string;
    name?: string;
    project?: string;
    arch?: string;
    purpose?: string;
    allow_custom_name?: boolean;
    display_name?: string | null;
    description?: string | null;
    framework?: string;
    task?: string;
    labels?: Record<string, string> | string[];
    conf?: number;
    iou?: number;
    imgsz?: number | [number, number] | string;
    device?: string | null;
    enabled?: boolean;
    skip_inspect?: boolean;
}

export interface HubUpdateModelPayload {
    display_name?: string | null;
    description?: string | null;
    conf?: number;
    iou?: number;
    imgsz?: number | [number, number] | string;
    device?: string | null;
    enabled?: boolean;
    labels?: Record<string, string> | string[];
    defaults?: Record<string, unknown>;
}

export interface HubReplaceWeightsPayload {
    upload_id: string;
    framework?: string;
    task?: string;
    labels?: Record<string, string> | string[];
    imgsz?: number | [number, number] | string;
    confirm_label_change?: boolean;
    skip_inspect?: boolean;
}

export interface HubRollbackModelPayload {
    version?: number;
    confirm_label_change?: boolean;
}

export interface HubPredictFileParams {
    conf?: number;
    iou?: number;
    imgsz?: number | string;
    device?: string;
    format?: 'standard' | 'cvat';
    output_type?: 'auto' | 'rectangle' | 'polygon';
    polygon_epsilon?: number;
}

export interface AutolabelPresetsFilter {
    projectId?: number;
    functionId?: string;
    isDefault?: boolean;
    search?: string;
    page?: number;
    pageSize?: number;
}

export type AutolabelPresetCreatePayload = Pick<
    SerializedAutolabelPreset,
    'project_id' | 'function_id'
> & Partial<Pick<
    SerializedAutolabelPreset,
    'name' | 'threshold' | 'mapping' | 'conv_mask_to_poly' | 'cleanup' | 'is_default'
>>;

export type AutolabelPresetUpdatePayload = Partial<Pick<
    SerializedAutolabelPreset,
    'name' | 'function_id' | 'threshold' | 'mapping' | 'conv_mask_to_poly' | 'cleanup' | 'is_default'
>>;

// Exactly one of the fields is expected
export interface AutolabelSnapshotTarget {
    task?: number;
    job?: number;
}
