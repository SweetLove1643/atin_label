// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { Redirect, Route, Switch } from 'react-router';
import { RouteComponentProps, withRouter } from 'react-router-dom';
import { Col, Row } from 'antd/lib/grid';
import Modal from 'antd/lib/modal';
import notification from 'antd/lib/notification';
import Spin from 'antd/lib/spin';
import { DisconnectOutlined } from '@ant-design/icons';
import Space from 'antd/lib/space';
import Text from 'antd/lib/typography/Text';

import LogoutComponent from 'components/logout-component';
import LoginPageContainer from 'containers/login-page/login-page';
import RegisterPageContainer from 'containers/register-page/register-page';
import ResetPasswordPageConfirmComponent from 'components/reset-password-confirm-page/reset-password-confirm-page';
import ResetPasswordPageComponent from 'components/reset-password-page/reset-password-page';

import AppShell from 'components/app-shell/app-shell';
import GlobalErrorBoundary from 'components/global-error-boundary/global-error-boundary';

import ShortcutsDialog from 'components/shortcuts-dialog/shortcuts-dialog';
import AutolabelRunsModal from 'components/model-runner-modal/autolabel-runs-modal';
import BatchRunnerDialog from 'components/model-runner-modal/batch-runner-dialog';
import ExportDatasetModal from 'components/export-dataset/export-dataset-modal';
import ExportBackupModal from 'components/export-backup/export-backup-modal';
import ImportDatasetModal from 'components/import-dataset/import-dataset-modal';
import ImportBackupModal from 'components/import-backup/import-backup-modal';
import UploadFileStatusModal from 'components/common/upload-file-status-modal';
import SelectCSUpdatingSchemeModal from 'components/update-linked-cs-modal/select-cs-updating-scheme-modal';

import { ShortcutsContextProvider } from 'components/shortcuts.context';

import { Organization, getCore } from 'cvat-core-wrapper';
import {
    ErrorState, NotificationState, NotificationsState, PluginsState,
} from 'reducers';
import showPlatformNotification, {
    platformInfo,
    stopNotifications,
    showUnsupportedNotification,
} from 'utils/platform-checker';
import '../styles.scss';
import appConfig from 'config';
import branding from 'branding';
import EventRecorder from 'utils/event-recorder';
import { authQuery } from 'utils/auth-query';
import { lazyComponent } from 'utils/load-chunk';
import CVATMarkdown from './common/cvat-markdown';
import LazyBoundary from './common/lazy-boundary';
import EmailConfirmationPage from './email-confirmation-pages/email-confirmed';
import EmailVerificationSentPage from './email-confirmation-pages/email-verification-sent';
import IncorrectEmailConfirmationPage from './email-confirmation-pages/incorrect-email-confirmation';
import InvitationWatcher from './invitation-watcher/invitation-watcher';
import SelectOrganizationModal from './select-organization-modal/select-organization-modal';
import BulkProgress from './bulk-progress';
import ServerUnavailableComponent from './server-unavailable/server-unavailable';

// Pages are separate chunks. Login pages stay in the main one, they are the first to open.
const MyWorkPageComponent = lazyComponent(() => import('components/my-work-page/my-work-page'));
const JobsPageComponent = lazyComponent(() => import('components/jobs-page/jobs-page'));
const ModelsPageComponent = lazyComponent(() => import('components/models-page/models-page'));
const TasksPageContainer = lazyComponent(() => import('containers/tasks-page/tasks-page'));
const CreateTaskPageContainer = lazyComponent(() => import('containers/create-task-page/create-task-page'));
const TaskPageComponent = lazyComponent(() => import('components/task-page/task-page'));
const ProjectsPageComponent = lazyComponent(() => import('components/projects-page/projects-page'));
const CreateProjectPageComponent = lazyComponent(() => import('components/create-project-page/create-project-page'));
const ProjectPageComponent = lazyComponent(() => import('components/project-page/project-page'));
const CloudStoragesPageComponent = lazyComponent(() => import('components/cloud-storages-page/cloud-storages-page'));
const CreateCloudStoragePageComponent = lazyComponent(
    () => import('components/create-cloud-storage-page/create-cloud-storage-page'),
);
const UpdateCloudStoragePageComponent = lazyComponent(
    () => import('components/update-cloud-storage-page/update-cloud-storage-page'),
);
const OrganizationPage = lazyComponent(() => import('components/organization-page/organization-page'));
const CreateOrganizationComponent = lazyComponent(
    () => import('components/create-organization-page/create-organization-page'),
);
const AnnotationGuidePage = lazyComponent(() => import('components/md-guide/annotation-guide-page'));
const InvitationsPage = lazyComponent(() => import('components/invitations-page/invitations-page'));
const RequestsPage = lazyComponent(() => import('components/requests-page/requests-page'));
const ImportFromCvatPageComponent = lazyComponent(
    () => import('components/import-from-cvat-page/import-from-cvat-page'),
);
const AnnotationPageContainer = lazyComponent(() => import('containers/annotation-page/annotation-page'));
const CreateJobPage = lazyComponent(() => import('./create-job-page/create-job-page'));
const ProfilePageComponent = lazyComponent(() => import('./profile-page/profile-page'));

interface CVATAppProps {
    verifyAuthenticated: () => void;
    initPlugins: () => void;
    initModels: () => void;
    resetErrors: () => void;
    resetMessages: () => void;
    loadOrganization: () => void;
    initInvitations: () => void;
    initRequests: () => void;
    loadServerAPISchema: () => void;
    onChangeLocation: (from: string, to: string) => void;
    userInitialized: boolean;
    userFetching: boolean;
    organizationFetching: boolean;
    organizationInitialized: boolean;
    pluginsInitialized: boolean;
    pluginsFetching: boolean;
    modelsInitialized: boolean;
    modelsFetching: boolean;
    notifications: NotificationsState;
    user: any;
    pluginComponents: PluginsState['components'];
    invitationsFetching: boolean;
    invitationsInitialized: boolean;
    requestsFetching: boolean;
    requestsInitialized: boolean;
    serverAPISchemaFetching: boolean;
    serverAPISchemaInitialized: boolean;
    isPasswordResetEnabled: boolean;
    isRegistrationEnabled: boolean;
}

interface CVATAppState {
    healthIinitialized: boolean;
    backendIsHealthy: boolean;
    healthCheckError: string | null;
}
class CVATApplication extends React.PureComponent<CVATAppProps & RouteComponentProps, CVATAppState> {
    private deferredInitTimer: number | null = null;

    constructor(props: CVATAppProps & RouteComponentProps) {
        super(props);

        this.state = {
            healthIinitialized: false,
            backendIsHealthy: false,
            healthCheckError: null,
        };
    }

    public componentDidMount(): void {
        const core = getCore();
        const { history, onChangeLocation } = this.props;
        const {
            HEALTH_CHECK_RETRIES, HEALTH_CHECK_PERIOD, HEALTH_CHECK_REQUEST_TIMEOUT,
            RESET_NOTIFICATIONS_PATHS,
        } = appConfig;

        // Logger configuration
        const listener = (e: MouseEvent | KeyboardEvent): void => {
            if (e instanceof MouseEvent && e.type === 'click') {
                EventRecorder.recordMouseEvent(e);
            }

            EventRecorder.recordUserActivity();
        };

        let listenerRegistered = false;
        const visibilityChangeListener = (): void => {
            if (!window.document.hidden) {
                if (!listenerRegistered) {
                    window.addEventListener('keydown', listener, { capture: true });
                    window.addEventListener('click', listener, { capture: true });
                    listenerRegistered = true;
                }
            } else {
                window.removeEventListener('keydown', listener);
                window.removeEventListener('click', listener);
                listenerRegistered = false;
            }
        };

        visibilityChangeListener(); // initial setup other event listeners
        window.addEventListener('visibilitychange', visibilityChangeListener);

        core.logger.configure(() => window.document.hasFocus());
        core.config.onOrganizationChange = (newOrgId: number | null) => {
            if (newOrgId === null) {
                localStorage.removeItem('currentOrganization');
                window.location.reload();
            } else {
                core.organizations.get({
                    filter: `{"and":[{"==":[{"var":"id"},${newOrgId}]}]}`,
                }).then(([organization]: Organization[]) => {
                    if (organization) {
                        localStorage.setItem('currentOrganization', organization.slug);
                        window.location.reload();
                    }
                });
            }
        };

        history.listen((newLocation) => {
            const { location: prevLocation } = this.props;

            onChangeLocation(prevLocation.pathname, newLocation.pathname);

            const shouldResetNotifications = RESET_NOTIFICATIONS_PATHS.from.some(
                (pathname) => prevLocation.pathname === pathname,
            );
            const pathExcluded = shouldResetNotifications && RESET_NOTIFICATIONS_PATHS.exclude.some(
                (pathname) => newLocation.pathname.includes(pathname),
            );
            if (shouldResetNotifications && !pathExcluded) {
                this.resetNotifications();
            }
        });

        core.server.healthCheck(
            HEALTH_CHECK_RETRIES,
            HEALTH_CHECK_PERIOD,
            HEALTH_CHECK_REQUEST_TIMEOUT,
        ).then(() => {
            this.setState({
                healthIinitialized: true,
                backendIsHealthy: true,
                healthCheckError: null,
            });
        })
            .catch((error: unknown) => {
                const healthCheckError = error instanceof Error ?
                    error.message :
                    `The ${branding.name} server is not reachable.`;

                this.setState({
                    healthIinitialized: true,
                    backendIsHealthy: false,
                    healthCheckError,
                });
            });

        const {
            name, version, engine, os,
        } = platformInfo();

        if (showPlatformNotification()) {
            stopNotifications(false);
            Modal.warning({
                title: 'Unsupported platform detected',
                className: 'cvat-modal-unsupported-platform-warning',
                content: (
                    <>
                        <Row>
                            <Col>
                                <Text>
                                    {`The browser you are using is ${name} ${version} based on ${engine}.` +
                                        ` ${branding.name} was tested in the latest versions of Chrome and Firefox.` +
                                        ' We recommend to use Chrome (or another Chromium based browser)'}
                                </Text>
                            </Col>
                        </Row>
                        <Row>
                            <Col>
                                <Text type='secondary'>{`The operating system is ${os}`}</Text>
                            </Col>
                        </Row>
                    </>
                ),
                onOk: () => stopNotifications(true),
            });
        } else if (showUnsupportedNotification()) {
            stopNotifications(false);
            Modal.warning({
                title: 'Unsupported features detected',
                className: 'cvat-modal-unsupported-features-warning',
                content: (
                    <Text>
                        {`${name} v${version} does not support API, which is used by ${branding.name}. `}
                        It is strongly recommended to update your browser.
                    </Text>
                ),
                onOk: () => stopNotifications(true),
            });
        }
    }

    public componentDidUpdate(prevProps: CVATAppProps): void {
        const {
            verifyAuthenticated,
            loadOrganization,
            userInitialized,
            userFetching,
            organizationFetching,
            organizationInitialized,
            user,
        } = this.props;

        const { backendIsHealthy } = this.state;

        if (!backendIsHealthy) {
            return;
        }

        this.showErrors();
        this.showMessages();

        if (!userInitialized && !userFetching) {
            verifyAuthenticated();
            return;
        }

        if (user !== prevProps.user) {
            if (user) {
                EventRecorder.initSave();
            } else {
                EventRecorder.cancelSave();
            }
        }

        if (user && user.isVerified && user?.id) {
            if (!organizationInitialized && !organizationFetching) {
                loadOrganization();
                return;
            }
        }

        if (userInitialized && (user == null || !user.isVerified || organizationInitialized)) {
            this.scheduleDeferredInit();
        }
    }

    public componentWillUnmount(): void {
        if (this.deferredInitTimer !== null) {
            window.clearTimeout(this.deferredInitTimer);
            this.deferredInitTimer = null;
        }
    }

    private scheduleDeferredInit(): void {
        if (this.deferredInitTimer !== null) {
            return;
        }

        this.deferredInitTimer = window.setTimeout(() => {
            this.deferredInitTimer = null;
            this.runDeferredInit();
        }, 0);
    }

    private runDeferredInit(): void {
        const {
            loadServerAPISchema,
            initPlugins,
            initModels,
            initRequests,
            initInvitations,
            userInitialized,
            user,
            organizationInitialized,
            serverAPISchemaInitialized,
            serverAPISchemaFetching,
            pluginsInitialized,
            pluginsFetching,
            modelsInitialized,
            modelsFetching,
            requestsInitialized,
            requestsFetching,
            invitationsInitialized,
            invitationsFetching,
            history,
        } = this.props;
        const { backendIsHealthy } = this.state;

        if (!backendIsHealthy || !userInitialized) {
            return;
        }

        if (!serverAPISchemaInitialized && !serverAPISchemaFetching) {
            loadServerAPISchema();
        }

        if (user == null || !user.isVerified || !user?.id || !organizationInitialized) {
            return;
        }

        if (!pluginsInitialized && !pluginsFetching) {
            initPlugins();
        }

        if (!modelsInitialized && !modelsFetching) {
            initModels();
        }

        if (!requestsInitialized && !requestsFetching) {
            initRequests();
        }

        if (!invitationsInitialized && !invitationsFetching && history.location.pathname !== '/invitations') {
            initInvitations();
        }
    }

    private showMessages(): void {
        const { notifications, resetMessages, history } = this.props;
        function showMessage(notificationState: NotificationState): void {
            notification.info({
                message: (
                    <CVATMarkdown history={history}>{notificationState.message}</CVATMarkdown>
                ),
                description: notificationState?.description && (
                    <CVATMarkdown history={history}>{notificationState?.description}</CVATMarkdown>
                ),
                duration: notificationState.duration ?? null,
                className: notificationState.className,
            });
        }

        let shown = false;
        for (const where of Object.keys(notifications.messages)) {
            for (const what of Object.keys((notifications as any).messages[where])) {
                const notificationState = (notifications as any).messages[where][what] as NotificationState;
                shown = shown || !!notificationState;
                if (notificationState) {
                    showMessage(notificationState);
                }
            }
        }

        if (shown) {
            resetMessages();
        }
    }

    private showErrors(): void {
        const { notifications, resetErrors, history } = this.props;

        function showError(title: string, _error: Error, shouldLog?: boolean, className?: string): void {
            const error = _error?.message || _error.toString();
            const dynamicProps = typeof className === 'undefined' ? {} : { className };

            let errorLength = error.length;
            // Do not count the length of the link in the Markdown error message
            if (/]\(.+\)/.test(error)) {
                errorLength = error.replace(/]\(.+\)/, ']').length;
            }

            notification.error({
                ...dynamicProps,
                message: (
                    <CVATMarkdown history={history}>{title}</CVATMarkdown>
                ),
                duration: null,
                description: errorLength > appConfig.MAXIMUM_NOTIFICATION_MESSAGE_LENGTH ?
                    'Open the Browser Console to get details' : <CVATMarkdown history={history}>{error}</CVATMarkdown>,
            });

            if (shouldLog) {
                setTimeout(() => {
                    // throw the error to be caught by global listener
                    throw _error;
                });
            } else {
                console.error(error);
            }
        }

        let shown = false;
        for (const where of Object.keys(notifications.errors)) {
            for (const what of Object.keys((notifications as any).errors[where])) {
                const error = (notifications as any).errors[where][what] as ErrorState;
                shown = shown || !!error;
                if (error && !error.ignore) {
                    showError(error.message, error.reason, error.shouldLog, error.className);
                }
            }
        }
        if (shown) {
            resetErrors();
        }
    }

    private resetNotifications(): void {
        const { resetErrors, resetMessages } = this.props;

        notification.destroy();
        resetErrors();
        resetMessages();
    }

    // Where you go depends on your URL
    public render(): JSX.Element {
        const {
            userInitialized,
            organizationInitialized,
            pluginComponents,
            user,
            location,
            isPasswordResetEnabled,
            isRegistrationEnabled,
            serverAPISchemaInitialized,
        } = this.props;

        const { healthIinitialized, backendIsHealthy, healthCheckError } = this.state;

        const notRegisteredUserInitialized = (userInitialized && (user == null || !user.isVerified));
        // The schema tells which sign-in routes exist: without it a password reset link would redirect to login.
        const readyForRender = backendIsHealthy && (
            (notRegisteredUserInitialized && serverAPISchemaInitialized) || (userInitialized && organizationInitialized)
        );

        const routesToRender = pluginComponents.router
            .filter(({ data: { shouldBeRendered } }) => shouldBeRendered(this.props, this.state))
            .map(({ component: Component }) => Component());

        const queryParams = new URLSearchParams(location.search);
        const authParams = authQuery(queryParams);

        if (readyForRender) {
            if (user && user.isVerified) {
                return (
                    <GlobalErrorBoundary>
                        <ShortcutsContextProvider>
                            <AppShell>
                                <ShortcutsDialog />
                                <LazyBoundary resetKey={location.pathname}>
                                    <Switch>
                                        <Route exact path='/' component={MyWorkPageComponent} />
                                        <Route exact path='/auth/logout' component={LogoutComponent} />
                                        <Route exact path='/projects' component={ProjectsPageComponent} />
                                        <Route exact path='/projects/create' component={CreateProjectPageComponent} />
                                        <Route exact path='/projects/:id' component={ProjectPageComponent} />
                                        <Route exact path='/projects/:id/guide' component={AnnotationGuidePage} />
                                        <Route exact path='/tasks' component={TasksPageContainer} />
                                        <Route exact path='/tasks/create' component={CreateTaskPageContainer} />
                                        <Route exact path='/tasks/:id' component={TaskPageComponent} />
                                        <Route exact path='/tasks/:id/jobs/create' component={CreateJobPage} />
                                        <Route exact path='/tasks/:id/guide' component={AnnotationGuidePage} />
                                        <Route exact path='/tasks/:tid/jobs/:jid' component={AnnotationPageContainer} />
                                        <Route exact path='/jobs' component={JobsPageComponent} />
                                        <Route exact path='/cloudstorages' component={CloudStoragesPageComponent} />
                                        <Route
                                            exact
                                            path='/cloudstorages/create'
                                            component={CreateCloudStoragePageComponent}
                                        />
                                        <Route
                                            exact
                                            path='/cloudstorages/update/:id'
                                            component={UpdateCloudStoragePageComponent}
                                        />
                                        <Route
                                            exact
                                            path='/organizations/create'
                                            component={CreateOrganizationComponent}
                                        />
                                        <Route exact path='/invitations' component={InvitationsPage} />
                                        <Route exact path='/organization' component={OrganizationPage} />
                                        <Route exact path='/requests' component={RequestsPage} />
                                        <Route exact path='/import-from-cvat' component={ImportFromCvatPageComponent} />
                                        <Route exact path='/profile' component={ProfilePageComponent} />
                                        { routesToRender }
                                        <Route
                                            path='/models'
                                        >
                                            <Switch>
                                                <Route exact path='/models' component={ModelsPageComponent} />
                                            </Switch>
                                        </Route>
                                        <Redirect
                                            push
                                            to={{
                                                pathname: queryParams.get('next') ?? '/',
                                                search: authParams ? new URLSearchParams(authParams).toString() : '',
                                            }}
                                        />
                                    </Switch>
                                </LazyBoundary>
                                <ExportDatasetModal />
                                <BatchRunnerDialog />
                                <AutolabelRunsModal />
                                <ExportBackupModal />
                                <ImportDatasetModal />
                                <ImportBackupModal />
                                <InvitationWatcher />
                                <UploadFileStatusModal />
                                <SelectCSUpdatingSchemeModal />
                                <SelectOrganizationModal />
                                <BulkProgress />
                                {/* eslint-disable-next-line */}
                                <a id='downloadAnchor' target='_blank' style={{ display: 'none' }} download />
                            </AppShell>
                        </ShortcutsContextProvider>
                    </GlobalErrorBoundary>
                );
            }

            return (
                <GlobalErrorBoundary>
                    <>
                        <Switch>
                            {isRegistrationEnabled && (
                                <Route exact path='/auth/register' component={RegisterPageContainer} />
                            )}
                            <Route exact path='/auth/email-verification-sent' component={EmailVerificationSentPage} />
                            <Route exact path='/auth/incorrect-email-confirmation' component={IncorrectEmailConfirmationPage} />
                            <Route exact path='/auth/login' component={LoginPageContainer} />
                            {isPasswordResetEnabled && (
                                <Route exact path='/auth/password/reset' component={ResetPasswordPageComponent} />
                            )}
                            {isPasswordResetEnabled && (
                                <Route
                                    exact
                                    path='/auth/password/reset/confirm'
                                    component={ResetPasswordPageConfirmComponent}
                                />
                            )}

                            <Route exact path='/auth/email-confirmation' component={EmailConfirmationPage} />
                            { routesToRender }
                            <Redirect
                                to={location.pathname.length > 1 ? `/auth/login?next=${location.pathname}` : '/auth/login'}
                            />
                        </Switch>
                        <InvitationWatcher />
                    </>
                </GlobalErrorBoundary>
            );
        }

        if (healthIinitialized && !backendIsHealthy) {
            return (
                <Space align='center' direction='vertical' className='cvat-spinner cvat-server-unavailable'>
                    <DisconnectOutlined className='cvat-disconnected' />
                    <Text className='cvat-server-unavailable-title' strong>
                        Cannot connect to the server
                    </Text>
                    <ServerUnavailableComponent details={healthCheckError} />
                </Space>
            );
        }

        return (
            <Spin size='large' fullscreen className='cvat-spinner' tip='Connecting...' />
        );
    }
}

export default withRouter(CVATApplication);
