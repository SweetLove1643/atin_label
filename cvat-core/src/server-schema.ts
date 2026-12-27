// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { SerializedAPISchema } from './server-response-types';
import serverProxy from './server-proxy';

let schemaCache: SerializedAPISchema | null = null;
let schemaPromise: Promise<SerializedAPISchema> | null = null;

export async function getServerAPISchema(): Promise<SerializedAPISchema> {
    if (schemaCache) {
        return schemaCache;
    }

    if (!schemaPromise) {
        schemaPromise = serverProxy.server.apiSchema()
            .then((schema) => {
                schemaCache = schema;
                return schema;
            })
            .finally(() => {
                schemaPromise = null;
            });
    }

    return schemaPromise;
}
