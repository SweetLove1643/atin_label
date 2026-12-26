// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { SerializedAPISchema } from './server-response-types';
import serverProxy from './server-proxy';

let schemaCache: SerializedAPISchema | null = null;

export async function getServerAPISchema(): Promise<SerializedAPISchema> {
    if (schemaCache) {
        return schemaCache;
    }

    schemaCache = await serverProxy.server.apiSchema();
    return schemaCache;
}
