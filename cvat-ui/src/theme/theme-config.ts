// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import antdTheme from 'antd/lib/theme';
import type { ThemeConfig } from 'antd/lib/config-provider/context';

export type ThemePreference = 'system' | 'light' | 'dark';
export type ResolvedThemeMode = 'light' | 'dark';

export const THEME_STORAGE_KEY = 'cvat-theme-mode';

export const SYSTEM_FONT_STACK = [
    '-apple-system',
    'BlinkMacSystemFont',
    "'Segoe UI'",
    'Roboto',
    "'Helvetica Neue'",
    'Arial',
    "'Noto Sans'",
    'sans-serif',
    "'Apple Color Emoji'",
    "'Segoe UI Emoji'",
    "'Segoe UI Symbol'",
].join(', ');

export function isThemePreference(value: unknown): value is ThemePreference {
    return value === 'system' || value === 'light' || value === 'dark';
}

export function readThemePreference(): ThemePreference {
    try {
        const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
        if (isThemePreference(stored)) {
            return stored;
        }
    } catch {
        // Ignore storage access failures in restricted environments.
    }
    return 'system';
}

export function saveThemePreference(preference: ThemePreference): void {
    try {
        window.localStorage.setItem(THEME_STORAGE_KEY, preference);
    } catch {
        // Ignore storage access failures in restricted environments.
    }
}

export function getSystemThemeMode(): ResolvedThemeMode {
    if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
        return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    }
    return 'light';
}

export function createAppTheme(mode: ResolvedThemeMode): ThemeConfig {
    const isDark = mode === 'dark';

    return {
        algorithm: isDark ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm,
        token: {
            colorPrimary: '#1677ff',
            colorInfo: '#1677ff',
            colorSuccess: '#52c41a',
            colorWarning: '#faad14',
            colorError: '#ff4d4f',
            borderRadius: 8,
            borderRadiusSM: 6,
            borderRadiusLG: 10,
            sizeUnit: 4,
            sizeStep: 4,
            fontFamily: SYSTEM_FONT_STACK,
            colorBgLayout: isDark ? '#0f1115' : '#f5f6f8',
            colorBgContainer: isDark ? '#181b20' : '#ffffff',
            colorBgElevated: isDark ? '#20242b' : '#ffffff',
        },
        components: {
            Layout: {
                headerHeight: 48,
                headerPadding: '0 16px',
                headerBg: isDark ? '#181b20' : '#ffffff',
                siderBg: isDark ? '#181b20' : '#ffffff',
                bodyBg: isDark ? '#0f1115' : '#f5f6f8',
            },
            Menu: {
                itemBorderRadius: 6,
                activeBarBorderWidth: 0,
            },
        },
    };
}
