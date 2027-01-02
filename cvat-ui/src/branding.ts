// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

export interface BrandingConfig {
    name: string;
    tagline: string;
    description: string;
    basedOn: string;
    copyrightHolders: readonly string[];
    logoAlt: string;
    license: string;
    sourceURL: string;
}

const branding: BrandingConfig = {
    name: 'ATIN Label',
    tagline: 'Data Annotation Platform',
    description: 'ATIN Label is a web-based image and video annotation platform for computer vision datasets.',
    basedOn: 'Based on open source software, see licenses',
    copyrightHolders: [
        'Copyright (C) 2018-2022 Intel Corporation',
        'Copyright (C) 2022-2025 CVAT.ai Corporation',
    ],
    logoAlt: 'ATIN Label Logo',
    license: 'AGPL-3.0',
    sourceURL: 'https://github.com/SweetLove1643/atin_label',
};

export default branding;
