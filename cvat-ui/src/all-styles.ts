// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// Pages are loaded on demand, but their styles are not independent: for example, the project page shows task cards
// that are styled in tasks-page/styles.scss. So all the styles are loaded at once, always in the same order.
// A stylesheet that is used only by one page does not have to be added here.

import './components/create-job-page/styles.scss';
import './components/signing-common/styles.scss';
import './components/app-shell/styles.scss';
import './components/header/settings-modal/styles.scss';
import './components/my-work-page/styles.scss';
import './components/job-item/job-status-visuals.scss';
import './components/global-error-boundary/styles.scss';
import './components/export-dataset/styles.scss';
import './components/storage/styles.scss';
import './components/export-backup/styles.scss';
import './components/import-dataset/styles.scss';
import './components/common/styles.scss';
import './components/jobs-page/styles.scss';
import './components/resource-sorting-filtering/styles.scss';
import './components/common/resource-card.scss';
import './components/models-page/styles.scss';
import './components/tasks-page/styles.scss';
import './components/model-runner-modal/styles.scss';
import './components/move-task-modal/styles.scss';
import './components/selectors/styles.scss';
import './components/common/cvat-dropdown-menu-paper/index.scss';
import './components/create-task-page/styles.scss';
import './components/labels-editor/styles.scss';
import './components/file-manager/styles.scss';
import './components/task-page/styles.scss';
import './components/job-item/styles.scss';
import './components/md-guide/styles.scss';
import './components/projects-page/styles.scss';
import './components/create-project-page/styles.scss';
import './components/project-page/styles.scss';
import './components/cloud-storages-page/styles.scss';
import './components/create-cloud-storage-page/styles.scss';
import './components/update-cloud-storage-page/styles.scss';
import './components/organization-page/styles.scss';
import './components/create-organization-page/styles.scss';
import './components/invitations-page/styles.scss';
import './components/requests-page/styles.scss';
import './components/import-from-cvat-page/styles.scss';
import './components/annotation-page/styles.scss';
import './components/annotation-page/attribute-annotation-workspace/styles.scss';
import './components/annotation-page/canvas/grid-layout/styles.scss';
import './components/annotation-page/canvas/views/canvas2d/styles.scss';
import './components/annotation-page/tag-annotation-workspace/styles.scss';
import './components/annotation-page/canvas/views/canvas3d/styles.scss';
import './components/annotation-page/canvas/views/context-image/styles.scss';
import './components/annotation-page/single-shape-workspace/styles.scss';
import './components/annotation-page/canvas/views/canvas2d/brush-toolbox-styles.scss';
import './components/annotation-page/review-workspace/styles.scss';
import './components/annotation-page/standard-workspace/objects-side-bar/styles.scss';
import './components/annotation-page/annotations-actions/styles.scss';
import './components/common/virtual-list.scss';
import './components/annotation-page/review/styles.scss';
import './components/annotation-page/standard-workspace/styles.scss';
import './audio/components/annotation-page/audio-workspace/styles.scss';
import './styles.scss';
import './components/email-confirmation-pages/styles.scss';
import './components/profile-page/styles.scss';
import './components/layout-grid/styles.scss';
