// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import branding from 'branding';

function CVATLogo(): JSX.Element {
    return (
        <div className='cvat-logo-icon'>
            <svg
                width='140'
                height='28'
                viewBox='0 0 140 28'
                fill='none'
                xmlns='http://www.w3.org/2000/svg'
                role='img'
                aria-label={branding.logoAlt}
            >
                <rect
                    x='2'
                    y='4'
                    width='20'
                    height='20'
                    rx='3'
                    stroke='currentColor'
                    strokeWidth='2.2'
                />
                <circle cx='2' cy='4' r='2' fill='currentColor' />
                <circle cx='22' cy='4' r='2' fill='currentColor' />
                <circle cx='2' cy='24' r='2' fill='currentColor' />
                <circle cx='22' cy='24' r='2' fill='currentColor' />
                <text
                    x='30'
                    y='20'
                    fill='currentColor'
                    fontFamily='Sora, -apple-system, BlinkMacSystemFont, sans-serif'
                    fontSize='16'
                    fontWeight='700'
                    letterSpacing='0.3'
                >
                    {branding.name}
                </text>
            </svg>
        </div>
    );
}

export default React.memo(CVATLogo);
