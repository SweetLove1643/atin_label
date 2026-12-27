// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, {
    createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useState,
} from 'react';
import ConfigProvider from 'antd/lib/config-provider';
import antdTheme from 'antd/lib/theme';

import {
    createAppTheme,
    getSystemThemeMode,
    readThemePreference,
    ResolvedThemeMode,
    saveThemePreference,
    SYSTEM_FONT_STACK,
    ThemePreference,
} from './theme-config';

interface ThemeContextValue {
    preference: ThemePreference;
    resolvedMode: ResolvedThemeMode;
    setPreference: (preference: ThemePreference) => void;
}

const ThemeContext = createContext<ThemeContextValue>({
    preference: 'system',
    resolvedMode: 'light',
    setPreference: () => {},
});

function ThemeVariablesSync({ resolvedMode }: { resolvedMode: ResolvedThemeMode }): null {
    const { token } = antdTheme.useToken();

    useLayoutEffect(() => {
        const root = document.documentElement;
        const cssVariables: Record<string, string> = {
            '--cvat-color-primary': token.colorPrimary,
            '--cvat-color-primary-hover': token.colorPrimaryHover,
            '--cvat-color-primary-bg': token.colorPrimaryBg,
            '--cvat-color-primary-border': token.colorPrimaryBorder,
            '--cvat-color-info': token.colorInfo,
            '--cvat-color-info-bg': token.colorInfoBg,
            '--cvat-color-info-border': token.colorInfoBorder,
            '--cvat-color-success': token.colorSuccess,
            '--cvat-color-success-bg': token.colorSuccessBg,
            '--cvat-color-success-border': token.colorSuccessBorder,
            '--cvat-color-warning': token.colorWarning,
            '--cvat-color-warning-bg': token.colorWarningBg,
            '--cvat-color-warning-border': token.colorWarningBorder,
            '--cvat-color-error': token.colorError,
            '--cvat-color-error-bg': token.colorErrorBg,
            '--cvat-color-error-border': token.colorErrorBorder,
            '--cvat-color-text': token.colorText,
            '--cvat-color-text-secondary': token.colorTextSecondary,
            '--cvat-color-text-tertiary': token.colorTextTertiary,
            '--cvat-color-text-quaternary': token.colorTextQuaternary,
            '--cvat-color-bg-layout': token.colorBgLayout,
            '--cvat-color-bg-container': token.colorBgContainer,
            '--cvat-color-bg-elevated': token.colorBgElevated,
            '--cvat-color-bg-spotlight': token.colorBgSpotlight,
            '--cvat-color-bg-mask': token.colorBgMask,
            '--cvat-color-fill-alter': token.colorFillAlter,
            '--cvat-color-fill-secondary': token.colorFillSecondary,
            '--cvat-color-fill-tertiary': token.colorFillTertiary,
            '--cvat-color-border': token.colorBorder,
            '--cvat-color-border-secondary': token.colorBorderSecondary,
            '--cvat-border-radius': `${token.borderRadius}px`,
            '--cvat-border-radius-sm': `${token.borderRadiusSM}px`,
            '--cvat-border-radius-lg': `${token.borderRadiusLG}px`,
            '--cvat-box-shadow': token.boxShadow,
            '--cvat-font-family': token.fontFamily || SYSTEM_FONT_STACK,
        };

        for (const [name, value] of Object.entries(cssVariables)) {
            root.style.setProperty(name, value);
        }

        root.setAttribute('data-theme', resolvedMode);
        root.style.colorScheme = resolvedMode;
    }, [resolvedMode, token]);

    return null;
}

export function ThemeProvider({ children }: { children: React.ReactNode }): JSX.Element {
    const [preference, setPreferenceState] = useState<ThemePreference>(() => readThemePreference());
    const [systemMode, setSystemMode] = useState<ResolvedThemeMode>(() => getSystemThemeMode());

    useEffect(() => {
        if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
            return undefined;
        }

        const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)');
        const onChange = (event: MediaQueryListEvent): void => {
            setSystemMode(event.matches ? 'dark' : 'light');
        };

        setSystemMode(mediaQuery.matches ? 'dark' : 'light');
        if (typeof mediaQuery.addEventListener === 'function') {
            mediaQuery.addEventListener('change', onChange);
            return () => mediaQuery.removeEventListener('change', onChange);
        }
        mediaQuery.addListener(onChange);
        return () => mediaQuery.removeListener(onChange);
    }, []);

    const setPreference = useCallback((nextPreference: ThemePreference): void => {
        saveThemePreference(nextPreference);
        setPreferenceState(nextPreference);
    }, []);

    const resolvedMode: ResolvedThemeMode = preference === 'system' ? systemMode : preference;
    const themeConfig = useMemo(() => createAppTheme(resolvedMode), [resolvedMode]);
    const contextValue = useMemo<ThemeContextValue>(() => ({
        preference,
        resolvedMode,
        setPreference,
    }), [preference, resolvedMode, setPreference]);

    return (
        <ThemeContext.Provider value={contextValue}>
            <ConfigProvider theme={themeConfig}>
                <ThemeVariablesSync resolvedMode={resolvedMode} />
                {children}
            </ConfigProvider>
        </ThemeContext.Provider>
    );
}

export function useThemeMode(): ThemeContextValue {
    return useContext(ThemeContext);
}
