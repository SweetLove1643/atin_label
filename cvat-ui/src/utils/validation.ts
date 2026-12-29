// Copyright (C) 2024 CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// eslint-disable-next-line import/no-extraneous-dependencies
import { ValidateErrorEntity } from 'rc-field-form/lib/interface';

export function formFieldsError(error: any): string[] {
    return (error as ValidateErrorEntity).errorFields ?
        (error as ValidateErrorEntity).errorFields
            .map((field) => `${field.name} : ${field.errors.join(';')}`) :
        [error.toString()];
}
