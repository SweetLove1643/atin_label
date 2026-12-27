// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

export type BackupResourceType = 'project' | 'task';
export type DetectedBackupType = BackupResourceType | 'unknown';

const EOCD_SIGNATURE = 0x06054b50;
const ZIP64_EOCD_LOCATOR_SIGNATURE = 0x07064b50;
const ZIP64_EOCD_SIGNATURE = 0x06064b50;
const CENTRAL_DIR_HEADER_SIGNATURE = 0x02014b50;
const EOCD_MIN_SIZE = 22;
const ZIP64_LOCATOR_SIZE = 20;
const ZIP64_EOCD_HEADER_SIZE = 56;
const MAX_EOCD_SEARCH_BYTES = 65535 + EOCD_MIN_SIZE;
const MAX_CENTRAL_DIR_BYTES = 16 * 1024 * 1024;
const UINT32_MAX = 0xffffffff;

function findEocdOffset(view: DataView): number {
    for (let offset = view.byteLength - EOCD_MIN_SIZE; offset >= 0; offset -= 1) {
        if (view.getUint32(offset, true) === EOCD_SIGNATURE) {
            const commentLen = view.getUint16(offset + 20, true);
            if (offset + EOCD_MIN_SIZE + commentLen === view.byteLength) {
                return offset;
            }
        }
    }
    return -1;
}

async function resolveCentralDirectoryBounds(
    file: File,
    tailView: DataView,
    eocdOffset: number,
): Promise<{ cdSize: number; cdOffset: number } | null> {
    let cdSize = tailView.getUint32(eocdOffset + 12, true);
    let cdOffset = tailView.getUint32(eocdOffset + 16, true);

    if (cdSize === UINT32_MAX || cdOffset === UINT32_MAX) {
        if (eocdOffset < ZIP64_LOCATOR_SIZE) {
            return null;
        }
        const locatorOffset = eocdOffset - ZIP64_LOCATOR_SIZE;
        if (tailView.getUint32(locatorOffset, true) !== ZIP64_EOCD_LOCATOR_SIGNATURE) {
            return null;
        }
        const zip64EocdOffset = Number(tailView.getBigUint64(locatorOffset + 8, true));
        if (
            !Number.isFinite(zip64EocdOffset) ||
            zip64EocdOffset < 0 ||
            zip64EocdOffset + ZIP64_EOCD_HEADER_SIZE > file.size
        ) {
            return null;
        }
        const zip64Buffer = await file
            .slice(zip64EocdOffset, zip64EocdOffset + ZIP64_EOCD_HEADER_SIZE)
            .arrayBuffer();
        const zip64View = new DataView(zip64Buffer);
        if (zip64View.getUint32(0, true) !== ZIP64_EOCD_SIGNATURE) {
            return null;
        }
        cdSize = Number(zip64View.getBigUint64(40, true));
        cdOffset = Number(zip64View.getBigUint64(48, true));
    }

    if (
        !Number.isFinite(cdSize) ||
        !Number.isFinite(cdOffset) ||
        cdOffset < 0 ||
        cdSize <= 0 ||
        cdSize > MAX_CENTRAL_DIR_BYTES ||
        cdOffset + cdSize > file.size
    ) {
        return null;
    }

    return { cdSize, cdOffset };
}

export async function detectBackupType(file: File): Promise<DetectedBackupType> {
    try {
        if (file.size < EOCD_MIN_SIZE) {
            return 'unknown';
        }

        const tailStart = Math.max(0, file.size - MAX_EOCD_SEARCH_BYTES);
        const tailBuffer = await file.slice(tailStart, file.size).arrayBuffer();
        const tailView = new DataView(tailBuffer);

        const eocdOffset = findEocdOffset(tailView);
        if (eocdOffset === -1) {
            return 'unknown';
        }

        const bounds = await resolveCentralDirectoryBounds(file, tailView, eocdOffset);
        if (!bounds) {
            return 'unknown';
        }

        const cdBuffer = await file.slice(bounds.cdOffset, bounds.cdOffset + bounds.cdSize).arrayBuffer();
        const cdView = new DataView(cdBuffer);
        const cdBytes = new Uint8Array(cdBuffer);
        const decoder = new TextDecoder('utf-8');

        let offset = 0;
        let hasTaskManifest = false;

        while (offset + 46 <= cdView.byteLength) {
            if (cdView.getUint32(offset, true) !== CENTRAL_DIR_HEADER_SIGNATURE) {
                break;
            }
            const nameLen = cdView.getUint16(offset + 28, true);
            const extraLen = cdView.getUint16(offset + 30, true);
            const commentLen = cdView.getUint16(offset + 32, true);
            const nameStart = offset + 46;
            const nameEnd = nameStart + nameLen;

            if (nameEnd > cdView.byteLength) {
                break;
            }

            const rawName = decoder.decode(cdBytes.subarray(nameStart, nameEnd));
            const normalizedName = rawName.startsWith('./') ? rawName.slice(2) : rawName;
            if (normalizedName === 'project.json') {
                return 'project';
            }
            if (normalizedName === 'task.json') {
                hasTaskManifest = true;
            }

            offset = nameEnd + extraLen + commentLen;
        }

        if (hasTaskManifest) {
            return 'task';
        }
        return 'unknown';
    } catch {
        return 'unknown';
    }
}
