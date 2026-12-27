// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, { useCallback, useMemo, useState } from 'react';
import { connect } from 'react-redux';
import { matchPath, useHistory, useLocation } from 'react-router';
import { Link } from 'react-router-dom';
import type { MenuProps } from 'antd/lib/menu';
import {
    BulbOutlined,
    CaretDownOutlined,
    CarryOutOutlined,
    CheckOutlined,
    CloudServerOutlined,
    ControlOutlined,
    DeploymentUnitOutlined,
    FolderOutlined,
    GithubOutlined,
    HomeOutlined,
    ImportOutlined,
    InfoCircleOutlined,
    LaptopOutlined,
    LoadingOutlined,
    LogoutOutlined,
    MailOutlined,
    MenuFoldOutlined,
    MenuUnfoldOutlined,
    MoonOutlined,
    PlusOutlined,
    ProfileOutlined,
    QuestionCircleOutlined,
    SettingOutlined,
    SunOutlined,
    SyncOutlined,
    TeamOutlined,
    UserOutlined,
} from '@ant-design/icons';
import Button from 'antd/lib/button';
import Dropdown from 'antd/lib/dropdown';
import Layout from 'antd/lib/layout';
import Menu from 'antd/lib/menu';
import Text from 'antd/lib/typography/Text';

import { logoutAsync } from 'actions/auth-actions';
import { getOrganizationsAsync, organizationActions } from 'actions/organization-actions';
import { switchSettingsModalVisible as switchSettingsModalVisibleAction } from 'actions/settings-actions';
import { registerComponentShortcuts, shortcutsActions } from 'actions/shortcuts-actions';
import branding from 'branding';
import CVATLogo from 'components/common/cvat-logo';
import CVATTooltip from 'components/common/cvat-tooltip';
import SettingsModal from 'components/header/settings-modal/settings-modal';
import { Organization } from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';
import { ThemePreference } from 'theme/theme-config';
import { useThemeMode } from 'theme/theme-context';
import { subKeyMap } from 'utils/component-subkeymap';
import { ShortcutScope } from 'utils/enums';
import { usePlugins } from 'utils/hooks';
import GlobalHotKeys, { KeyMap } from 'utils/mousetrap-react';
import AboutModal from './about-modal';
import AppBreadcrumbs from './app-breadcrumbs';
import { BreadcrumbProvider } from './breadcrumb-context';

const SIDEBAR_COLLAPSED_STORAGE_KEY = 'cvat-sidebar-collapsed';

function readSidebarCollapsed(): boolean {
    try {
        return window.localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY) === 'true';
    } catch {
        return false;
    }
}

function saveSidebarCollapsed(collapsed: boolean): void {
    try {
        window.localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, String(collapsed));
    } catch {
        // Ignore storage write errors in restricted environments.
    }
}

interface StateToProps {
    user: any;
    keyMap: KeyMap;
    switchSettingsShortcut: string;
    settingsModalVisible: boolean;
    shortcutsModalVisible: boolean;
    logoutFetching: boolean;
    organizationFetching: boolean;
    currentOrganization: Organization | null;
    organizationsList: Organization[];
    organizationsListFetching: boolean;
    organizationsListSearch: string;
    organizationsListPage: number;
    modelsInitialized: boolean;
}

interface DispatchToProps {
    onLogout: () => void;
    switchSettingsModalVisible: (visible: boolean) => void;
    switchShortcutsModalVisible: (visible: boolean) => void;
    fetchOrganizations: () => void;
    openSelectOrganizationModal: (onSelectOrgCallback: (org: Organization | null) => void) => void;
}

interface OwnProps {
    children: React.ReactNode;
}

const componentShortcuts = {
    SWITCH_SHORTCUTS: {
        name: 'Show shortcuts',
        description: 'Open/hide the list of available shortcuts',
        sequences: ['f1'],
        scope: ShortcutScope.GENERAL,
    },
    SWITCH_SETTINGS: {
        name: 'Show settings',
        description: 'Open/hide settings dialog',
        sequences: ['f2'],
        scope: ShortcutScope.GENERAL,
    },
};

registerComponentShortcuts(componentShortcuts);

function mapStateToProps(state: CombinedState): StateToProps {
    const {
        auth: {
            user,
            fetching: logoutFetching,
        },
        shortcuts: { normalizedKeyMap, keyMap, visibleShortcutsHelp: shortcutsModalVisible },
        settings: { showDialog: settingsModalVisible },
        organizations: {
            fetching: organizationFetching,
            current: currentOrganization,
            currentArray: organizationsList,
            currentArrayFetching: organizationsListFetching,
            gettingQuery: {
                search: organizationsListSearch,
                page: organizationsListPage,
            },
        },
        models: {
            initialized: modelsInitialized,
        },
    } = state;

    return {
        user,
        switchSettingsShortcut: normalizedKeyMap.SWITCH_SETTINGS,
        keyMap,
        settingsModalVisible,
        shortcutsModalVisible,
        logoutFetching,
        organizationFetching,
        currentOrganization: currentOrganization ?? null,
        organizationsList,
        organizationsListFetching,
        organizationsListSearch,
        organizationsListPage,
        modelsInitialized,
    };
}

function mapDispatchToProps(dispatch: any): DispatchToProps {
    return {
        onLogout: (): void => dispatch(logoutAsync()),
        switchShortcutsModalVisible: (visible: boolean): void => dispatch(
            shortcutsActions.switchShortcutsModalVisible(visible),
        ),
        switchSettingsModalVisible: (visible: boolean): void => dispatch(
            switchSettingsModalVisibleAction(visible),
        ),
        fetchOrganizations: (): void => dispatch(
            getOrganizationsAsync({}),
        ),
        openSelectOrganizationModal: (
            onSelectOrgCallback: (org: Organization | null) => void,
        ): void => dispatch(
            organizationActions.openSelectOrganizationModal(onSelectOrgCallback),
        ),
    };
}

type Props = StateToProps & DispatchToProps & OwnProps;

function getSelectedNavKey(pathname: string): string[] {
    if (pathname === '/') return ['my-work'];
    if (pathname.startsWith('/projects')) return ['projects'];
    if (pathname.startsWith('/tasks')) return ['tasks'];
    if (pathname.startsWith('/jobs')) return ['jobs'];
    if (pathname.startsWith('/models')) return ['models'];
    if (pathname.startsWith('/requests')) return ['requests'];
    if (pathname.startsWith('/cloudstorages')) return ['cloudstorages'];
    if (pathname.startsWith('/import-from-cvat')) return ['import-from-cvat'];
    return [];
}

function AppShell(props: Readonly<Props>): JSX.Element {
    const {
        children,
        user,
        keyMap,
        logoutFetching,
        settingsModalVisible,
        shortcutsModalVisible,
        switchSettingsShortcut,
        organizationFetching,
        currentOrganization,
        organizationsList,
        organizationsListFetching,
        organizationsListSearch,
        organizationsListPage,
        modelsInitialized,
        switchSettingsModalVisible,
        switchShortcutsModalVisible,
        fetchOrganizations,
        openSelectOrganizationModal,
    } = props;

    const history = useHistory();
    const location = useLocation();
    const [collapsed, setCollapsed] = useState<boolean>(() => readSidebarCollapsed());
    const [aboutModalOpen, setAboutModalOpen] = useState(false);
    const [organizationsLoaded, setOrganizationsLoaded] = useState(false);
    const { preference: themePreference, resolvedMode, setPreference: setThemePreference } = useThemeMode();

    const isAnnotationPage = Boolean(
        matchPath(location.pathname, { path: '/tasks/:tid/jobs/:jid', exact: true }),
    );

    const { repository, guide } = branding.links;

    const toggleCollapsed = useCallback(() => {
        setCollapsed((prev) => {
            const next = !prev;
            saveSidebarCollapsed(next);
            return next;
        });
    }, []);

    const handlers: Record<keyof typeof componentShortcuts, (event?: KeyboardEvent) => void> = {
        SWITCH_SHORTCUTS: (event: KeyboardEvent | undefined) => {
            if (event) event.preventDefault();
            if (!settingsModalVisible) {
                switchShortcutsModalVisible(!shortcutsModalVisible);
            }
        },
        SWITCH_SETTINGS: (event: KeyboardEvent | undefined) => {
            if (event) event.preventDefault();
            if (!shortcutsModalVisible) {
                switchSettingsModalVisible(!settingsModalVisible);
            }
        },
    };

    const closeSettings = useCallback(() => {
        switchSettingsModalVisible(false);
    }, [switchSettingsModalVisible]);

    const closeAbout = useCallback(() => {
        setAboutModalOpen(false);
    }, []);

    const resetOrganization = useCallback((): void => {
        localStorage.removeItem('currentOrganization');
        if (/\d+/.test(window.location.pathname)) {
            window.location.pathname = '/';
        } else {
            window.location.reload();
        }
    }, []);

    const setNewOrganization = useCallback((organization: Organization | null): void => {
        if (currentOrganization && !organization) {
            resetOrganization();
        } else if (organization && (!currentOrganization || currentOrganization.slug !== organization.slug)) {
            localStorage.setItem('currentOrganization', organization.slug);
            if (/\d+/.test(window.location.pathname)) {
                window.location.pathname = '/';
            } else {
                window.location.reload();
            }
        }
    }, [currentOrganization, resetOrganization]);

    const handleAccountMenuOpenChange = useCallback((open: boolean) => {
        if (open && (!organizationsLoaded || organizationsListSearch || organizationsListPage !== 1)) {
            setOrganizationsLoaded(true);
            fetchOrganizations();
        }
    }, [organizationsLoaded, organizationsListSearch, organizationsListPage, fetchOrganizations]);

    const userMenuPlugins = usePlugins(
        (state: CombinedState) => state.plugins.components.header.userMenu.items,
        props,
    );

    const userMenuItems = useMemo((): NonNullable<MenuProps['items']> => {
        const items: [NonNullable<MenuProps['items']>[0], number][] = [];
        if (user?.isStaff) {
            items.push([{
                key: 'admin_page',
                icon: <ControlOutlined />,
                onClick: (): void => {
                    window.open('/admin', '_blank');
                },
                label: 'Admin page',
            }, 0]);
        }

        items.push([{
            key: 'profile',
            icon: <UserOutlined />,
            onClick: (): void => {
                history.push('/profile');
            },
            label: 'Profile',
        }, 10]);

        const viewType: 'menu' | 'list' = (organizationsList?.length || 0) > 5 ? 'list' : 'menu';

        items.push([{
            key: 'organization',
            icon: organizationFetching || organizationsListFetching ? <LoadingOutlined /> : <TeamOutlined />,
            label: 'Organization',
            disabled: organizationFetching || organizationsListFetching,
            children: [
                ...(currentOrganization ? [{
                    key: 'open_organization',
                    icon: <SettingOutlined />,
                    label: 'Settings',
                    className: 'cvat-header-menu-open-organization',
                    onClick: () => history.push('/organization'),
                }] : []),
                {
                    key: 'invitations',
                    icon: <MailOutlined />,
                    label: 'Invitations',
                    className: 'cvat-header-menu-organization-invitations-item',
                    onClick: () => history.push('/invitations'),
                },
                {
                    key: 'create_organization',
                    icon: <PlusOutlined />,
                    label: 'Create',
                    className: 'cvat-header-menu-create-organization',
                    onClick: () => history.push('/organizations/create'),
                },
                ...(!!organizationsList && viewType === 'list' ? [{
                    key: 'switch_organization',
                    label: 'Switch organization',
                    onClick: () => {
                        openSelectOrganizationModal(setNewOrganization);
                    },
                }] : []),
                ...(!!organizationsList && viewType === 'menu' ? [{
                    type: 'divider' as const,
                }, {
                    key: '$personal',
                    label: 'Personal workspace',
                    className: !currentOrganization ?
                        'cvat-header-menu-active-organization-item' : 'cvat-header-menu-organization-item',
                    onClick: resetOrganization,
                }, ...organizationsList.map((organization: Organization) => ({
                    key: organization.slug,
                    onClick: () => setNewOrganization(organization),
                    className: currentOrganization?.slug === organization.slug ?
                        'cvat-header-menu-active-organization-item' : 'cvat-header-menu-organization-item',
                    label: organization.slug,
                }))] : []),
            ],
        }, 20]);

        items.push([{
            key: 'settings',
            icon: <SettingOutlined />,
            onClick: () => switchSettingsModalVisible(true),
            title: `Press ${switchSettingsShortcut} to switch`,
            label: 'Settings',
        }, 30]);

        items.push([{
            key: 'about',
            icon: <InfoCircleOutlined />,
            onClick: () => setAboutModalOpen(true),
            label: 'About',
        }, 40]);

        items.push([{
            key: 'logout',
            icon: logoutFetching ? <LoadingOutlined /> : <LogoutOutlined />,
            onClick: () => history.push('/auth/logout'),
            label: 'Logout',
            disabled: logoutFetching,
        }, 50]);

        items.push(...userMenuPlugins.map(({ component, weight }): typeof items[0] => [
            (component as (pluginProps?: any) => NonNullable<MenuProps['items']>[0])({ targetProps: props }),
            weight,
        ]));

        return items.sort((item1, item2) => item1[1] - item2[1]).map((item) => item[0]);
    }, [
        user,
        history,
        organizationsList,
        organizationFetching,
        organizationsListFetching,
        currentOrganization,
        openSelectOrganizationModal,
        setNewOrganization,
        resetOrganization,
        switchSettingsModalVisible,
        switchSettingsShortcut,
        logoutFetching,
        userMenuPlugins,
        props,
    ]);

    const navItems = useMemo((): NonNullable<MenuProps['items']> => {
        const items: NonNullable<MenuProps['items']> = [
            {
                key: 'my-work',
                icon: <HomeOutlined />,
                label: <Link to='/'>My work</Link>,
            },
            {
                key: 'projects',
                icon: <FolderOutlined />,
                label: <Link to='/projects'>Projects</Link>,
            },
            {
                key: 'tasks',
                icon: <CarryOutOutlined />,
                label: <Link to='/tasks'>Tasks</Link>,
            },
            {
                key: 'jobs',
                icon: <ProfileOutlined />,
                label: <Link to='/jobs'>Jobs</Link>,
            },
        ];

        if (modelsInitialized) {
            items.push({
                key: 'models',
                icon: <DeploymentUnitOutlined />,
                label: <Link to='/models'>Models</Link>,
            });
        }

        items.push(
            {
                key: 'requests',
                icon: <SyncOutlined />,
                label: <Link to='/requests'>Requests</Link>,
            },
            {
                key: 'cloudstorages',
                icon: <CloudServerOutlined />,
                label: <Link to='/cloudstorages'>Storage</Link>,
            },
            {
                key: 'import-from-cvat',
                icon: <ImportOutlined />,
                label: <Link to='/import-from-cvat'>Import from CVAT</Link>,
            },
        );

        return items;
    }, [modelsInitialized]);

    const themeMenuItems = useMemo((): NonNullable<MenuProps['items']> => {
        const options: { key: ThemePreference; label: string; icon: JSX.Element }[] = [
            { key: 'system', label: 'System', icon: <LaptopOutlined /> },
            { key: 'light', label: 'Light', icon: <SunOutlined /> },
            { key: 'dark', label: 'Dark', icon: <MoonOutlined /> },
        ];

        return options.map((opt) => ({
            key: opt.key,
            icon: opt.icon,
            label: (
                <span className='cvat-theme-menu-item-label'>
                    <span>{opt.label}</span>
                    {themePreference === opt.key && <CheckOutlined />}
                </span>
            ),
            onClick: () => setThemePreference(opt.key),
        }));
    }, [themePreference, setThemePreference]);

    const selectedNavKeys = useMemo(
        () => getSelectedNavKey(location.pathname),
        [location.pathname],
    );

    const displayUsername = user?.username || '';
    const truncatedUsername = displayUsername.length > 14 ?
        `${displayUsername.slice(0, 11)}...` : displayUsername;

    const themeIcon = resolvedMode === 'dark' ? <MoonOutlined /> : <SunOutlined />;
    const themeLabel = themePreference === 'system' ?
        `Theme: System (${resolvedMode})` : `Theme: ${themePreference}`;

    const aboutPluginTargetProps = useMemo(() => ({
        user,
        currentOrganization,
    }), [user, currentOrganization]);

    const accountDropdownTrigger = (
        <Dropdown
            trigger={['click']}
            destroyPopupOnHide
            placement={isAnnotationPage ? 'bottomRight' : 'topRight'}
            menu={{
                items: userMenuItems,
                triggerSubMenuAction: 'click',
                className: 'cvat-header-menu',
            }}
            onOpenChange={handleAccountMenuOpenChange}
        >
            <Button
                type='text'
                className='cvat-header-menu-user-dropdown cvat-shell-account-button'
                aria-label='Account menu'
            >
                <UserOutlined className='cvat-header-dropdown-icon' />
                {(!collapsed || isAnnotationPage) && (
                    <span className='cvat-shell-account-info'>
                        <Text strong className='cvat-header-menu-user-dropdown-user'>
                            {truncatedUsername}
                        </Text>
                        {currentOrganization ? (
                            <Text type='secondary' className='cvat-header-menu-user-dropdown-organization'>
                                {currentOrganization.slug}
                            </Text>
                        ) : null}
                    </span>
                )}
                {(!collapsed || isAnnotationPage) && (
                    <CaretDownOutlined className='cvat-header-dropdown-icon cvat-shell-account-caret' />
                )}
            </Button>
        </Dropdown>
    );

    return (
        <BreadcrumbProvider>
            <Layout
                hasSider={!isAnnotationPage}
                className={`cvat-shell-layout${isAnnotationPage ? ' cvat-shell-layout-fullscreen' : ''}`}
            >
                <GlobalHotKeys keyMap={subKeyMap(componentShortcuts, keyMap)} handlers={handlers} />
                {!isAnnotationPage && (
                    <Layout.Sider
                        collapsible
                        collapsed={collapsed}
                        trigger={null}
                        width={220}
                        collapsedWidth={64}
                        theme={resolvedMode}
                        className='cvat-shell-sider'
                    >
                        <div className='cvat-shell-sider-top'>
                            <Link to='/' className='cvat-shell-brand-link' aria-label={branding.name}>
                                <CVATLogo compact={collapsed} />
                            </Link>
                            <CVATTooltip
                                title={collapsed ? 'Expand navigation' : 'Collapse navigation'}
                                placement='right'
                            >
                                <Button
                                    type='text'
                                    icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
                                    onClick={toggleCollapsed}
                                    aria-label={collapsed ? 'Expand navigation' : 'Collapse navigation'}
                                    aria-expanded={!collapsed}
                                    className='cvat-shell-collapse-button'
                                />
                            </CVATTooltip>
                        </div>
                        <nav className='cvat-shell-nav' aria-label='Main navigation'>
                            <Menu
                                mode='inline'
                                theme={resolvedMode}
                                selectedKeys={selectedNavKeys}
                                items={navItems}
                                className='cvat-shell-menu'
                            />
                        </nav>
                        <div className='cvat-shell-sider-footer'>
                            <CVATTooltip
                                title={collapsed ? `Settings (${switchSettingsShortcut})` : ''}
                                placement='right'
                            >
                                <Button
                                    type='text'
                                    icon={<SettingOutlined />}
                                    onClick={() => switchSettingsModalVisible(true)}
                                    className='cvat-shell-footer-button'
                                    aria-label='Settings'
                                >
                                    {!collapsed && <span>Settings</span>}
                                </Button>
                            </CVATTooltip>
                            {accountDropdownTrigger}
                        </div>
                    </Layout.Sider>
                )}
                <Layout className='cvat-shell-main'>
                    <Layout.Header className='cvat-header cvat-shell-header'>
                        <div className='cvat-shell-header-left'>
                            {isAnnotationPage && (
                                <Link
                                    to='/'
                                    className='cvat-shell-header-brand-link'
                                    aria-label={`${branding.name} home`}
                                >
                                    <CVATLogo compact />
                                </Link>
                            )}
                            <AppBreadcrumbs />
                        </div>
                        <div className='cvat-right-header'>
                            <Dropdown
                                trigger={['click']}
                                destroyPopupOnHide
                                placement='bottomRight'
                                menu={{ items: themeMenuItems }}
                            >
                                <Button
                                    type='text'
                                    icon={themePreference === 'system' ? <BulbOutlined /> : themeIcon}
                                    className='cvat-header-button cvat-theme-toggle-button'
                                    title={themeLabel}
                                    aria-label={themeLabel}
                                />
                            </Dropdown>
                            {repository ? (
                                <CVATTooltip overlay='Click to open repository'>
                                    <Button
                                        icon={<GithubOutlined />}
                                        className='cvat-open-repository-button cvat-header-button'
                                        type='link'
                                        href={repository}
                                        onClick={(event: React.MouseEvent): void => {
                                            event.preventDefault();
                                            window.open(repository, '_blank');
                                        }}
                                    />
                                </CVATTooltip>
                            ) : null}
                            {guide ? (
                                <CVATTooltip overlay='Click to open guide'>
                                    <Button
                                        icon={<QuestionCircleOutlined />}
                                        className='cvat-open-guide-button cvat-header-button'
                                        type='link'
                                        href={guide}
                                        onClick={(event: React.MouseEvent): void => {
                                            event.preventDefault();
                                            window.open(guide, '_blank');
                                        }}
                                    />
                                </CVATTooltip>
                            ) : null}
                            {isAnnotationPage && (
                                <>
                                    <CVATTooltip overlay={`Settings (${switchSettingsShortcut})`}>
                                        <Button
                                            type='text'
                                            icon={<SettingOutlined />}
                                            onClick={() => switchSettingsModalVisible(true)}
                                            className='cvat-header-button'
                                            aria-label='Settings'
                                        />
                                    </CVATTooltip>
                                    {accountDropdownTrigger}
                                </>
                            )}
                        </div>
                    </Layout.Header>
                    <Layout.Content className='cvat-shell-content'>
                        {children}
                    </Layout.Content>
                </Layout>
                <SettingsModal visible={settingsModalVisible} onClose={closeSettings} />
                <AboutModal open={aboutModalOpen} onClose={closeAbout} pluginTargetProps={aboutPluginTargetProps} />
            </Layout>
        </BreadcrumbProvider>
    );
}

export default connect(mapStateToProps, mapDispatchToProps)(React.memo(AppShell));
