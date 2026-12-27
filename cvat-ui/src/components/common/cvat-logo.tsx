// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import branding from 'branding';

interface Props {
    compact?: boolean;
}

function CVATLogo({ compact = false }: Readonly<Props>): JSX.Element {
    return (
        <div className={`cvat-logo-icon${compact ? ' cvat-logo-icon-compact' : ''}`}>
            <svg
                width={compact ? '24' : '140'}
                height='28'
                viewBox={compact ? '0 0 24 28' : '0 0 140 28'}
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
                {!compact && (
                    <text
                        x='30'
                        y='20'
                        fill='currentColor'
                        fontFamily='var(--cvat-font-family, -apple-system, BlinkMacSystemFont, sans-serif)'
                        fontSize='16'
                        fontWeight='700'
                        letterSpacing='0.3'
                    >
                        {branding.name}
                    </text>
                )}
            </svg>
        </div>
    );
}

export default React.memo(CVATLogo);
