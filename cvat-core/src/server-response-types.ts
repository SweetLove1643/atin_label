// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import {
    ChunkType,
    DimensionType, JobStage, JobState, JobType, MediaType, ProjectStatus,
    ShapeType, StorageLocation, LabelType,
    ShareFileType, Source, TaskMode, TaskStatus,
    CloudStorageCredentialsType, CloudStorageProviderType,
    DataStorageLocation, RQStatus,
} from './enums';

export interface SerializedAnnotationImporter {
    name: string;
    ext: string;
    version: string;
    enabled: boolean;
    dimension: DimensionType;
}

export type SerializedAnnotationExporter = SerializedAnnotationImporter;

export interface SerializedAnnotationFormats {
    importers: SerializedAnnotationImporter[];
    exporters: SerializedAnnotationExporter[];
}

export interface SerializedUser {
    url: string;
    id: number;
    username: string;
    first_name: string;
    last_name: string;
    email?: string;
    groups?: ('user' | 'admin' | 'worker')[];
    is_staff?: boolean;
    is_superuser?: boolean;
    is_active?: boolean;
    last_login?: string;
    date_joined?: string;
    email_verification_required: boolean;
    cvat_usage_reason?: string;
    primary_role?: string;
    planned_activities?: string[];
    data_types?: string[];
    discovery_source?: string;
}

interface SerializedStorage {
    id: number;
    location: StorageLocation;
    cloud_storage_id: number | null;
}

export interface SerializedResourceStatisticsSummary {
    total_frames: number;
    annotated_frames: number;
    jobs_completed: number;
    jobs_total: number;
}

export interface SerializedStatisticsResolution {
    width: number;
    height: number;
    count: number;
}

export interface SerializedStatisticsData {
    total_frames: number;
    annotated_frames: number;
    empty_frames: number;
    deleted_frames: number;
    resolutions: SerializedStatisticsResolution[];
}

export interface SerializedStatisticsLabelCount {
    label_id: number;
    label_name: string;
    color: string;
    shapes: number;
    tags: number;
    tracks: number;
    keyframes: number;
    total: number;
}

export interface SerializedStatisticsObjects {
    total: number;
    shapes: number;
    tags: number;
    tracks: number;
    keyframes: number;
    average_per_frame: number;
    average_per_annotated_frame: number;
    by_label: SerializedStatisticsLabelCount[];
    by_type: Record<string, number>;
}

export interface SerializedStatisticsScoreBucket {
    range_start: number;
    range_end: number;
    count: number;
}

export interface SerializedStatisticsAIQuality {
    auto_count: number;
    semi_auto_count: number;
    edited_rate: number | null;
    average_score: number | null;
    score_distribution: SerializedStatisticsScoreBucket[];
}

export interface SerializedStatisticsAssigneeProgress {
    user_id: number | null;
    username: string | null;
    jobs_total: number;
    jobs_completed: number;
    by_state: Record<string, number>;
}

export interface SerializedStatisticsProgress {
    jobs_total: number;
    jobs_completed: number;
    by_stage: Record<string, number>;
    by_state: Record<string, number>;
    by_assignee: SerializedStatisticsAssigneeProgress[];
    open_issues: number;
    resolved_issues: number;
}

export interface SerializedStatisticsSizeThresholds {
    small_max: number;
    medium_max: number;
}

export interface SerializedStatisticsSizes {
    small: number;
    medium: number;
    large: number;
    thresholds: SerializedStatisticsSizeThresholds;
}

export interface SerializedResourceStatistics {
    scope: 'project' | 'task' | 'job';
    object_id: number;
    computed_at: string;
    included_job_types: JobType[];
    data: SerializedStatisticsData;
    objects: SerializedStatisticsObjects;
    sources: Record<string, number>;
    ai_quality: SerializedStatisticsAIQuality;
    progress: SerializedStatisticsProgress;
    sizes: SerializedStatisticsSizes;
}

export interface SerializedProject {
    assignee: SerializedUser | null;
    id: number;
    bug_tracker: string;
    model_code: string | null;
    created_date: string;
    updated_date: string;
    dimension: DimensionType;
    name: string;
    organization_id: number | null;
    guide_id: number | null;
    owner: SerializedUser;
    source_storage: SerializedStorage | null;
    target_storage: SerializedStorage | null;
    url: string;
    tasks: { count: number; url: string; };
    task_subsets: string[];
    status: ProjectStatus;
    summary?: SerializedResourceStatisticsSummary;
}

export interface SerializedTask {
    assignee: SerializedUser | null;
    bug_tracker: string;
    model_code: string | null;
    effective_model_code: string | null;
    created_date: string;
    data: number;
    data_chunk_size: number | null;
    data_compressed_chunk_type: ChunkType
    data_original_chunk_type: ChunkType;
    data_cloud_storage_id: number | null;
    dimension?: DimensionType;
    media_type?: MediaType;
    id: number;
    image_quality: number;
    jobs: {
        count: number;
        completed: number;
        url: string;
        validation: number;
    };
    labels: { count: number; url: string; };
    mode?: TaskMode;
    name: string;
    organization_id: number | null;
    overlap: number | null;
    owner: SerializedUser;
    project_id: number | null;
    project_name: string | null;
    guide_id: number | null;
    segment_size: number;
    initial_replicas: number;
    size: number;
    source_storage: SerializedStorage | null;
    target_storage: SerializedStorage | null;
    status: TaskStatus;
    subset: string;
    updated_date: string;
    url: string;
    summary?: SerializedResourceStatisticsSummary;
}

export interface SerializedJob {
    assignee: SerializedUser | null;
    bug_tracker: string;
    effective_model_code: string | null;
    data_chunk_size: number | null;
    data_compressed_chunk_type: ChunkType
    dimension: DimensionType;
    media_type: MediaType;
    id: number;
    issues: { count: number; url: string };
    labels: { count: number; url: string };
    mode: TaskMode;
    project_id: number | null;
    project_name: string | null;
    guide_id: number | null;
    stage: JobStage;
    state: JobState;
    type: JobType;
    frame_count: number;
    start_frame: number;
    stop_frame: number;
    task_id: number;
    task_name: string;
    updated_date: string;
    created_date: string;
    url: string;
    source_storage: SerializedStorage | null;
    target_storage: SerializedStorage | null;
    parent_job_id: number | null;
    replicas_count: number;
}

export type AttrInputType = 'select' | 'radio' | 'checkbox' | 'number' | 'text';
export interface SerializedAttribute {
    name: string;
    mutable: boolean;
    input_type: AttrInputType;
    default_value: string;
    values: string[];
    id?: number;
    deleted?: boolean;
}

export interface SerializedLabel {
    id?: number;
    name: string;
    color?: string;
    type: LabelType;
    svg?: string;
    sublabels?: SerializedLabel[];
    has_parent?: boolean;
    attributes: SerializedAttribute[];
}

export interface SerializedAbout {
    description: string;
    name: string;
    version: string;
    logo_url: string;
    subtitle: string;
}

export interface SerializedRemoteFile {
    name: string;
    type: ShareFileType;
    mime_type: string;
}

export interface SerializedRegister {
    email: string;
    email_verification_required: boolean;
    first_name: string;
    last_name: string;
    username: string;
}

export interface SerializedGuide {
    id?: number;
    task_id: number | null;
    project_id: number | null;
    owner: SerializedUser;
    created_date: string;
    updated_date: string;
    markdown: string;
}

export interface SerializedAsset {
    uuid?: string;
    guide?: number;
    filename: string;
    created_date: string;
    owner: SerializedUser;
}

export interface SerializedOrganizationContact {
    email?: string;
    location?: string;
    phoneNumber?: string;
}

export interface SerializedOrganization {
    id?: number;
    slug?: string;
    name?: string;
    description?: string;
    created_date?: string;
    updated_date?: string;
    owner?: any;
    contact?: SerializedOrganizationContact;
}

export interface SerializedInvitationData {
    created_date: string;
    key: string;
    owner: SerializedUser;
    expired: boolean;
    organization: number;
    organization_info: SerializedOrganization;
}

export interface SerializedApiToken {
    id?: number;
    name: string;
    created_date?: string;
    updated_date?: string;
    expiry_date: string | null;
    last_used_date?: string | null;
    read_only: boolean;
    owner?: SerializedUser;
    value?: string;
}

export type SerializedAttributes = { spec_id: number; value: string }[];

export interface SerializedShape {
    id?: number;
    clientID?: number;
    label_id: number;
    group: number;
    frame: number;
    source: Source;
    score?: number;
    attributes: SerializedAttributes;
    elements: Omit<SerializedShape, 'elements'>[];
    occluded: boolean;
    outside: boolean;
    points?: number[];
    rotation: number;
    z_order: number;
    type: ShapeType;
}

export interface SerializedTrack {
    id?: number;
    clientID?: number;
    label_id: number;
    group: number;
    frame: number;
    source: Source;
    attributes: SerializedAttributes;
    shapes: {
        attributes: SerializedTrack['attributes'];
        id?: number;
        points?: number[];
        frame: number;
        occluded: boolean;
        outside: boolean;
        rotation: number;
        type: ShapeType;
        z_order: number;
    }[];
    elements: Omit<SerializedTrack, 'elements'>[];
}

export interface SerializedTag {
    id?: number;
    clientID?: number;
    label_id: number;
    frame: number;
    group: number;
    source: Source;
    score?: number;
    attributes: SerializedAttributes;
}

export interface SerializedInterval {
    id?: number;
    clientID?: number;
    label_id: number;
    start: number;
    stop: number | null;
    group: number;
    source: Source;
    score?: number;
    attributes: SerializedAttributes;
}

export interface SerializedCollection {
    tags: SerializedTag[];
    shapes: SerializedShape[];
    tracks: SerializedTrack[];
    intervals: SerializedInterval[];
}

export interface SerializedCloudStorage {
    id?: number;
    display_name?: string;
    description?: string;
    credentials_type?: CloudStorageCredentialsType;
    provider_type?: CloudStorageProviderType;
    resource?: string;
    account_name?: string;
    key?: string;
    secret_key?: string;
    session_token?: string;
    key_file?: File;
    connection_string?: string;
    specific_attributes?: string;
    owner?: any;
    created_date?: string;
    updated_date?: string;
    manifest_path?: string;
    manifests?: string[];
}

export interface SerializedChapterMetaData {
    title: string;
}

export interface SerializedChapter {
    id: number;
    start: number;
    end: number;
    metadata: SerializedChapterMetaData;
}

export interface SerializedFramesMetaData {
    chunk_size: number;
    chapters: SerializedChapter[] | null
    deleted_frames: number[];
    included_frames: number[] | null;
    frame_filter: string;
    chunks_updated_date: string;
    frames: {
        width?: number;
        height?: number;
        name: string;
        related_files: number;
    }[];
    image_quality: number;
    size: number;
    start_frame: number;
    stop_frame: number;
    storage: DataStorageLocation;
    cloud_storage_id: number | null;
}

export interface SerializedAPISchema {
    openapi: string;
    info: {
        version: string;
        description: string;
        termsOfService: string;
        contact: {
            name: string;
            url: string;
            email: string;
        };
        license: {
            name: string;
            url: string;
        }
    };
    paths: {
        [path: string]: any;
    };
    components: {
        schemas: {
            [component: string]: any;
        }
    }
    externalDocs: {
        description: string;
        url: string;
    };
}

export interface SerializedRequest {
    id: string;
    message: string;
    status: string;
    operation: {
        target: string;
        type: string;
        format: string | null;
        job_id: number | null;
        task_id: number | null;
        project_id: number | null;
        function_id: string | null;
        lightweight?: boolean | null;
    };
    progress?: number;
    result_url?: string;
    result_id?: number;
    created_date: string;
    started_date?: string;
    finished_date?: string;
    expiry_date?: string;
    owner: any;
}

export interface SerializedFunctionRequest {
    id: string;
    status: RQStatus;
    enqueued: string;
    started: string | null;
    ended: string | null;
    exc_info: string;
    progress: number | null;
    processed_frames?: number;
    total_frames?: number | null;
    failed_frames?: number[];
    failed_frames_count?: number;
    speed?: number | null;
    function: {
        id: number | string;
        task: number;
        job?: number;
        threshold?: number | null;
    };
}

export interface SerializedAutolabelSnapshot {
    id: string;
    task_id: number;
    job_id: number | null;
    created_at: string | null;
    run_finished_at: string | null;
    function_id: string | null;
    reason: string;
    annotations_changed: boolean;
    counts: { shapes: number; tags: number; tracks: number; intervals: number };
}

export interface SerializedJobValidationLayout {
    honeypot_count?: number;
    honeypot_frames?: number[];
    honeypot_real_frames?: number[];
}

export interface SerializedTaskValidationLayout extends SerializedJobValidationLayout {
    mode: 'gt' | 'gt_pool' | null;
    validation_frames?: number[];
    disabled_frames?: number[];
}

export interface HubModelDefaults {
    conf?: number;
    iou?: number;
    imgsz?: number | [number, number];
    device?: string | null;
}

export interface HubModelVersion {
    version: number;
    weights: string;
    framework: string;
    task: string;
    labels: Record<string, string>;
    defaults?: HubModelDefaults;
    sha256?: string | null;
    created_at?: string | null;
}

export interface HubModelRecord {
    id: string;
    code?: string;
    name: string;
    display_name?: string | null;
    description?: string | null;
    framework: string;
    task: string;
    weights: string;
    labels: Record<string, string>;
    defaults?: HubModelDefaults;
    loader_config?: Record<string, unknown> | null;
    enabled: boolean;
    version: number;
    versions?: HubModelVersion[];
    sha256?: string | null;
    created_at?: string | null;
    updated_at?: string | null;
    loaded: boolean;
    in_use: number;
}

export interface HubModelsListResponse {
    models: HubModelRecord[];
    count: number;
}

export interface HubGpuDeviceInfo {
    index: number;
    name: string;
    vram_total_mb: number;
    vram_used_mb: number;
    vram_free_mb: number;
    vram_allocated_mb?: number;
    vram_reserved_mb?: number;
}

export interface HubLoadedModelStatus {
    name: string;
    in_use: number;
    last_used_seconds_ago: number;
}

export interface HubSystemInfo {
    status: string;
    gpu: {
        available: boolean;
        device_count: number;
        devices: HubGpuDeviceInfo[];
        vram_total_mb: number;
        vram_used_mb: number;
        vram_free_mb: number;
    };
    models: {
        registered_count: number;
        loaded: HubLoadedModelStatus[];
        loaded_names: string[];
        loaded_count: number;
        max_cached_models: number;
        idle_unload_seconds: number;
    };
    disk: {
        models_dir: string;
        total_bytes: number;
        used_bytes: number;
        free_bytes: number;
        models_bytes: number;
        staging_bytes: number;
        trash_bytes: number;
    };
    limits: {
        max_upload_mb: number;
        staging_ttl_seconds: number;
        inspect_timeout_seconds: number;
        inspect_memory_mb: number;
    };
}

export interface HubUploadResponse {
    upload_id: string;
    filename: string;
    sha256: string;
    size_bytes: number;
    created_at?: string;
}

export interface HubInspectResponse {
    upload_id: string;
    filename: string;
    sha256: string;
    size_bytes: number;
    framework: string;
    task: string | null;
    labels: Record<string, string>;
    imgsz: number | [number, number] | null;
    warnings: string[];
}

export interface HubLabelDiff {
    labels_changed: boolean;
    old_labels: Record<string, string>;
    new_labels: Record<string, string>;
    added: Record<string, string>;
    removed: Record<string, string>;
    changed: Record<string, { old: string; new: string }>;
}

export interface HubLabelChangeConfirmationDetail extends HubLabelDiff {
    code: 'label_change_confirmation_required';
    message: string;
}

export interface HubVersionsResponse {
    model: string;
    current_version: number;
    versions: HubModelVersion[];
}

export interface HubDeleteModelResponse {
    deleted: boolean;
    name: string;
    delete_weights: boolean;
    trashed_weights: string[];
}

export interface HubLoadModelResponse {
    model: string;
    loaded: boolean;
    loaded_models: string[];
}

export interface HubUnloadModelResponse {
    model: string;
    unloaded: boolean;
    in_use: number;
    loaded_models: string[];
}

export type HubModelMutationResponse = HubModelRecord & {
    labels_changed?: boolean;
    label_diff?: HubLabelDiff;
    rolled_back_from?: number;
    rolled_back_to?: number;
};

export interface HubModelMutationResult {
    confirmationRequired: boolean;
    model?: HubModelMutationResponse;
    labelDiff?: HubLabelChangeConfirmationDetail;
}

export interface HubDetectionBBox {
    x1: number;
    y1: number;
    x2: number;
    y2: number;
}

export interface HubDetection {
    class_id: number;
    class_name: string;
    confidence: number;
    bbox: HubDetectionBBox;
    polygon?: number[][];
    polygons?: number[][][];
}

export interface HubPredictionResult {
    schema_version: string;
    model: string;
    task: string;
    image: {
        filename: string;
        width: number;
        height: number;
        relative_path?: string;
    };
    coordinate_format: string;
    detections: HubDetection[];
    detection_count: number;
}

export interface AutolabelPresetMappingEntry {
    name: string;
    attributes?: Record<string, string>;
    sublabels?: Record<string, AutolabelPresetMappingEntry>;
}

export interface SerializedAutolabelPreset {
    id: number;
    project_id: number;
    name: string;
    function_id: string;
    threshold: number | null;
    mapping: Record<string, AutolabelPresetMappingEntry>;
    conv_mask_to_poly: boolean;
    cleanup: boolean;
    is_default: boolean;
    created_by: SerializedUser | null;
    updated_by: SerializedUser | null;
    created_date: string;
    updated_date: string;
}
