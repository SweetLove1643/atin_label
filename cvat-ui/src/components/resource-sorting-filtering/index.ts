// Copyright (C) 2022 Intel Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import { Indexable } from 'reducers';
import SortingComponent from './sorting';
import { ResourceSelectionInfo } from './resource-selection-info';

const defaultVisibility = {
    sorting: false,
};

function updateHistoryFromQuery(query: Indexable): string {
    const search = new URLSearchParams({
        ...(query.search ? { search: query.search } : {}),
        ...(query.sort ? { sort: query.sort } : {}),
        ...(query.page ? { page: `${query.page}` } : {}),
        ...(query.pageSize ? { pageSize: `${query.pageSize}` } : {}),
    }).toString();

    return search ? `?${search}` : '';
}

export {
    SortingComponent,
    ResourceSelectionInfo,
    defaultVisibility,
    updateHistoryFromQuery,
};
