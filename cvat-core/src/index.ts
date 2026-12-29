// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { ApiTokensFilter, UserData } from './server-request-types';
import PluginRegistry from './plugins';
import serverProxy from './server-proxy';
import lambdaManager from './lambda-manager';
import AnnotationFormats from './annotation-formats';
import logger from './logger';
import * as enums from './enums';
import config from './config';
import { mask2Rle, rle2Mask } from './rle-utils';
import {
    cropMask, getVisibleSkeletonElements, propagateShapes, validateAttributeValue,
} from './object-utils';
import { createOpenCVInterface } from './opencv/opencv-interface';
import User from './user';
import Project from './project';
import { Job, Task } from './session';
import { Event } from './event';
import { Attribute, Label } from './labels';
import Statistics from './statistics';
import ObjectState from './object-state';
import MLModel from './ml-model';
import Issue from './issue';
import Comment from './comment';
import { FrameData, FramesMetaData } from './frames';
import CloudStorage from './cloud-storage';
import Organization, { Invitation } from './organization';
import AnnotationGuide from './guide';
import ApiToken from './api-token';
import { JobValidationLayout, TaskValidationLayout } from './validation-layout';
import { Request } from './request';
import AboutData from './about';
import {
    runAction,
    callAction,
    listActions,
    registerAction,
    unregisterAction,
} from './annotations-actions/annotations-actions';
import { BaseCollectionAction } from './annotations-actions/base-collection-action';
import { BaseShapesAction } from './annotations-actions/base-shapes-action';
import { setActionMetadata } from './annotations-actions/base-action';
import {
    ArgumentError, DataError, Exception, ScriptingError, ServerError,
} from './exceptions';
import { PaginatedResource } from './core-types';
import { observe } from './capabilities';

export default interface CVATCore {
    capabilities: {
        observe: (...args: Parameters<typeof observe>) => Promise<ReturnType<typeof observe>>;
    };
    plugins: {
        list: typeof PluginRegistry.list;
        register: typeof PluginRegistry.register;
    };
    lambda: {
        list: typeof lambdaManager.list;
        run: typeof lambdaManager.run;
        call: typeof lambdaManager.call;
        cancel: typeof lambdaManager.cancel;
        listen: typeof lambdaManager.listen;
        requests: typeof lambdaManager.requests;
        status: typeof lambdaManager.status;
        retry: typeof lambdaManager.retry;
        snapshots: {
            list: typeof lambdaManager.listSnapshots;
            restore: typeof lambdaManager.restoreSnapshot;
        };
        hub: {
            systemInfo: typeof lambdaManager.hubSystemInfo;
            listModels: typeof lambdaManager.hubListModels;
            getModel: typeof lambdaManager.hubGetModel;
            uploadWeights: typeof lambdaManager.hubUploadWeights;
            deleteUpload: typeof lambdaManager.hubDeleteUpload;
            inspectUpload: typeof lambdaManager.hubInspectUpload;
            registerModel: typeof lambdaManager.hubRegisterModel;
            updateModel: typeof lambdaManager.hubUpdateModel;
            deleteModel: typeof lambdaManager.hubDeleteModel;
            loadModel: typeof lambdaManager.hubLoadModel;
            unloadModel: typeof lambdaManager.hubUnloadModel;
            reloadModels: typeof lambdaManager.hubReloadModels;
            listVersions: typeof lambdaManager.hubListVersions;
            replaceWeights: typeof lambdaManager.hubReplaceWeights;
            rollbackModel: typeof lambdaManager.hubRollbackModel;
            predictFile: typeof lambdaManager.hubPredictFile;
            fetchTaskFrame: typeof lambdaManager.hubFetchTaskFrame;
        };
        presets: {
            list: typeof lambdaManager.listPresets;
            create: typeof lambdaManager.createPreset;
            update: typeof lambdaManager.updatePreset;
            delete: typeof lambdaManager.deletePreset;
        };
    };
    server: {
        about: () => Promise<AboutData>;
        share: (
            ...args: Parameters<typeof serverProxy.server.share>
        ) => Promise<{
            mimeType: string;
            name: string;
            type: enums.ShareFileType;
        }[]>;
        formats: () => Promise<AnnotationFormats>;
        register: (
            ...args: Parameters<typeof serverProxy.server.register>
        ) => ReturnType<typeof serverProxy.server.register>;
        login: typeof serverProxy.server.login;
        logout: typeof serverProxy.server.logout;
        changePassword: typeof serverProxy.server.changePassword;
        requestPasswordReset: typeof serverProxy.server.requestPasswordReset;
        resetPassword: typeof serverProxy.server.resetPassword;
        authenticated: typeof serverProxy.server.authenticated;
        healthCheck: typeof serverProxy.server.healthCheck;
        request: <T = unknown>(
            ...args: Parameters<typeof serverProxy.server.request>
        ) => Promise<T>;
        installedApps: () => Promise<Record<string, boolean>>;
        apiSchema: typeof serverProxy.server.apiSchema;
    };
    assets: {
        create: any;
    };
    users: {
        get: any;
        list: (filter: {
            search?: string;
            page?: number;
            pageSize?: number;
            sort?: string;
        }) => Promise<PaginatedResource<User>>;
        create: (data: UserData & { password: string }) => Promise<User>;
        update: (id: number, data: Partial<UserData>) => Promise<User>;
        delete: (id: number) => Promise<void>;
        setPassword: (id: number, password: string) => Promise<void>;
    };
    apiTokens: {
        get: (filter: ApiTokensFilter) => Promise<PaginatedResource<ApiToken>>;
    };
    jobs: {
        get: (filter: {
            page?: number;
            pageSize?: number;
            filter?: string;
            sort?: string;
            search?: string;
            jobID?: number;
            taskID?: number;
            projectID?: number;
            type?: string;
        }, aggregate?: boolean) => Promise<PaginatedResource<Job>>;
    };
    tasks: {
        get: (filter: {
            page?: number;
            pageSize?: number;
            projectId?: number;
            id?: number;
            sort?: string;
            search?: string;
            filter?: string;
            ordering?: string;
        }, aggregate?: boolean) => Promise<PaginatedResource<Task>>;
    }
    projects: {
        get: (
            filter: {
                id?: number;
                page?: number;
                pageSize?: number;
                search?: string;
                sort?: string;
                filter?: string;
            }
        ) => Promise<PaginatedResource<Project>>;
        searchNames: any;
    };
    cloudStorages: {
        get: any;
    };
    organizations: {
        get: (filter: {
            page?: number;
            search?: string;
            sort?: string;
            filter?: string;
        }) => Promise<PaginatedResource<Organization>>;
        activate: (organization: Organization) => Promise<void>;
        deactivate: () => Promise<void>;
        acceptInvitation: (key: string) => Promise<string>;
        declineInvitation: (key: string) => Promise<void>;
        invitations: (filter: {
            page?: number,
            filter?: string,
        }) => Promise<Invitation[] & { count: number }>;
    };
    frames: {
        getMeta: (type: 'task' | 'job', id: number) => Promise<FramesMetaData>;
    };
    requests: {
        list: () => Promise<PaginatedResource<Request>>;
        listen: (
            rqID: string,
            options: {
                callback: (request: Request) => void,
                initialRequest?: Request,
            }
        ) => Promise<Request>;
        cancel: (rqID: string) => Promise<void>;
    };
    actions: {
        list: typeof listActions;
        register: typeof registerAction;
        unregister: typeof unregisterAction;
        metadata: {
            set: typeof setActionMetadata;
        };
        run: typeof runAction;
        call: typeof callAction;
    };
    logger: typeof logger;
    config: {
        backendAPI: typeof config.backendAPI;
        origin: typeof config.origin;
        uploadChunkSize: typeof config.uploadChunkSize;
        opencvPath: typeof config.opencvPath;
        removeUnderlyingMaskPixels: {
            enabled: boolean;
            onEmptyMaskOccurrence: () => void | null;
        };
        onOrganizationChange: (newOrgId: number | null) => void | null;
        globalObjectsCounter: typeof config.globalObjectsCounter;
        requestsStatusDelay: typeof config.requestsStatusDelay;
        jobMetaDataReloadPeriod: typeof config.jobMetaDataReloadPeriod;
        previewPlaceholders: typeof config.previewPlaceholders;
    },
    enums,
    exceptions: {
        Exception: typeof Exception,
        ArgumentError: typeof ArgumentError,
        DataError: typeof DataError,
        ScriptingError: typeof ScriptingError,
        ServerError: typeof ServerError,
    },
    classes: {
        User: typeof User;
        Project: typeof Project;
        Task: typeof Task;
        Job: typeof Job;
        Event: typeof Event;
        Attribute: typeof Attribute;
        Label: typeof Label;
        Statistics: typeof Statistics;
        ObjectState: typeof ObjectState;
        MLModel: typeof MLModel;
        Comment: typeof Comment;
        Issue: typeof Issue;
        FrameData: typeof FrameData;
        CloudStorage: typeof CloudStorage;
        Organization: typeof Organization;
        AnnotationGuide: typeof AnnotationGuide;
        BaseShapesAction: typeof BaseShapesAction;
        BaseCollectionAction: typeof BaseCollectionAction;
        ApiToken: typeof ApiToken;
        Request: typeof Request;
        FramesMetaData: typeof FramesMetaData;
        JobValidationLayout: typeof JobValidationLayout;
        TaskValidationLayout: typeof TaskValidationLayout;
    };
    utils: {
        mask2Rle: typeof mask2Rle;
        rle2Mask: typeof rle2Mask;
        cropMask: typeof cropMask;
        propagateShapes: typeof propagateShapes;
        validateAttributeValue: typeof validateAttributeValue;
        getVisibleSkeletonElements: typeof getVisibleSkeletonElements;
    };
    opencv: {
        createOpenCVInterface: typeof createOpenCVInterface;
    };
// eslint-disable-next-line semi
}

export type { ResourceStatistics, ResourceStatisticsOptions, ResourceStatisticsSummary } from './statistics';
export type { LambdaRequestProgress, LambdaStatusCallback } from './lambda-manager';
export type {
    AutolabelPresetMappingEntry,
    HubDeleteModelResponse,
    HubDetection,
    HubDetectionBBox,
    HubGpuDeviceInfo,
    HubInspectResponse,
    HubLabelChangeConfirmationDetail,
    HubLabelDiff,
    HubLoadedModelStatus,
    HubLoadModelResponse,
    HubModelDefaults,
    HubModelMutationResponse,
    HubModelMutationResult,
    HubModelRecord,
    HubModelsListResponse,
    HubModelVersion,
    HubPredictionResult,
    HubSystemInfo,
    HubUnloadModelResponse,
    HubUploadResponse,
    HubVersionsResponse,
    SerializedAutolabelPreset,
    SerializedAutolabelSnapshot,
    SerializedFunctionRequest,
} from './server-response-types';
export type {
    AutolabelPresetCreatePayload,
    AutolabelPresetsFilter,
    AutolabelPresetUpdatePayload,
    AutolabelSnapshotTarget,
    HubInspectPayload,
    HubPredictFileParams,
    HubRegisterModelPayload,
    HubReplaceWeightsPayload,
    HubRollbackModelPayload,
    HubUpdateModelPayload,
    HubUploadOptions,
} from './server-request-types';
