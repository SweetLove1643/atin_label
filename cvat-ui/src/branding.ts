// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

export interface BrandingLinks {
    repository?: string;
    guide?: string;
    changelog?: string;
    license: string;
    upstream: string;
}

export interface BrandingConfig {
    name: string;
    tagline: string;
    description: string;
    basedOn: string;
    copyrightHolders: readonly string[];
    logoAlt: string;
    links: BrandingLinks;
}

const branding: BrandingConfig = {
    name: 'ATIN Label',
    tagline: 'Data Annotation Platform',
    description: 'ATIN Label is a web-based image and video annotation platform for computer vision datasets.',
    basedOn: 'Based on CVAT, MIT License',
    copyrightHolders: [
        'Copyright (C) 2018-2022 Intel Corporation',
        'Copyright (C) 2022-2025 CVAT.ai Corporation',
    ],
    logoAlt: 'ATIN Label Logo',
    links: {
        license: 'https://github.com/cvat-ai/cvat/blob/develop/LICENSE',
        upstream: 'https://github.com/cvat-ai/cvat',
        guide: 'https://docs.cvat.ai/docs',
    },
};

export default branding;
