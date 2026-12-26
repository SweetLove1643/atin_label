// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import {
    SerializedApiToken, SerializedUser,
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
