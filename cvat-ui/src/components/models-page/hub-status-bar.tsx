// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import Button from 'antd/lib/button';
import Progress from 'antd/lib/progress';
import Space from 'antd/lib/space';
import Tag from 'antd/lib/tag';
import Typography from 'antd/lib/typography';
import {
    CheckCircleOutlined,
    DisconnectOutlined,
    HddOutlined,
    LoadingOutlined,
    ReloadOutlined,
    ThunderboltOutlined,
} from '@ant-design/icons';

import CVATTooltip from 'components/common/cvat-tooltip';
import { HubSystemInfo } from 'cvat-core-wrapper';
import { formatBytes, formatMb } from './hub-utils';

const { Text } = Typography;

interface HubStatusBarProps {
    systemInfo: HubSystemInfo | null;
    systemFetching: boolean;
    systemError: string | null;
    hubAvailable: boolean;
    hubFetching: boolean;
    onRefresh: () => void;
}

function HubStatusBar(props: Readonly<HubStatusBarProps>): JSX.Element {
    const {
        systemInfo,
        systemFetching,
        systemError,
        hubAvailable,
        hubFetching,
        onRefresh,
    } = props;

    const isChecking = (systemFetching || hubFetching) && !systemInfo;

    let statusTag: JSX.Element;
    if (isChecking) {
        statusTag = (
            <Tag icon={<LoadingOutlined />} color='processing'>
                Hub: Checking
            </Tag>
        );
    } else if (!hubAvailable) {
        statusTag = (
            <CVATTooltip title={systemError || 'Model Hub is not responding'}>
                <Tag icon={<DisconnectOutlined />} color='error'>
                    Hub: Offline
                </Tag>
            </CVATTooltip>
        );
    } else {
        statusTag = (
            <Tag icon={<CheckCircleOutlined />} color='success'>
                Hub: Online
            </Tag>
        );
    }

    const gpu = systemInfo?.gpu;
    const vramPercent = gpu && gpu.available && gpu.vram_total_mb > 0 ?
        Math.min(100, Math.round((gpu.vram_used_mb / gpu.vram_total_mb) * 100)) :
        0;

    const gpuTooltip = gpu?.available ? (
        <div>
            {gpu.devices.map((dev) => (
                <div key={dev.index}>
                    {`GPU ${dev.index} (${dev.name}): ${formatMb(dev.vram_used_mb)} / ${formatMb(dev.vram_total_mb)}`}
                </div>
            ))}
            {systemInfo?.disk && (
                <div>
                    {`Disk free: ${formatBytes(systemInfo.disk.free_bytes)} · Weights: ${formatBytes(systemInfo.disk.models_bytes)}`}
                </div>
            )}
        </div>
    ) : (
        <div>
            <div>Running in CPU mode (no CUDA GPU reported)</div>
            {systemInfo?.disk && (
                <div>
                    {`Disk free: ${formatBytes(systemInfo.disk.free_bytes)} · Weights: ${formatBytes(systemInfo.disk.models_bytes)}`}
                </div>
            )}
        </div>
    );

    const loadedModelsTooltip = systemInfo?.models.loaded_names.length ?
        `Loaded: ${systemInfo.models.loaded_names.join(', ')}` :
        'No models currently loaded in memory';

    return (
        <div className='cvat-models-hub-status-bar'>
            <Space size='middle' wrap align='center'>
                {statusTag}

                {systemInfo && (
                    <CVATTooltip title={gpuTooltip}>
                        <div className='cvat-models-hub-vram-metric'>
                            <ThunderboltOutlined />
                            {gpu?.available ? (
                                <>
                                    <Text className='cvat-models-hub-metric-label'>
                                        {`VRAM: ${formatMb(gpu.vram_used_mb)} / ${formatMb(gpu.vram_total_mb)}`}
                                    </Text>
                                    <Progress
                                        percent={vramPercent}
                                        size='small'
                                        showInfo={false}
                                        strokeColor={vramPercent >= 90 ? 'var(--cvat-color-error)' : undefined}
                                        className='cvat-models-hub-vram-progress'
                                    />
                                </>
                            ) : (
                                <Text type='secondary'>CPU mode</Text>
                            )}
                        </div>
                    </CVATTooltip>
                )}

                {systemInfo && (
                    <CVATTooltip title={loadedModelsTooltip}>
                        <Tag icon={<HddOutlined />}>
                            {`${systemInfo.models.loaded_count} / ${systemInfo.models.max_cached_models} loaded`}
                        </Tag>
                    </CVATTooltip>
                )}

                {systemError && hubAvailable && (
                    <CVATTooltip title={systemError}>
                        <Tag color='warning'>System info partial</Tag>
                    </CVATTooltip>
                )}
            </Space>

            <Button
                icon={<ReloadOutlined />}
                loading={hubFetching || systemFetching}
                onClick={onRefresh}
            >
                Refresh
            </Button>
        </div>
    );
}

export default React.memo(HubStatusBar);
