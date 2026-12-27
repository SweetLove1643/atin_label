#!/usr/bin/env bash
# ATIN Label backup script (PostgreSQL database + AI model registry/inventory)
# Safe for shared servers: operates strictly inside its own directory and project 'atinlabel'.

set -euo pipefail

CALLER_PWD="$(pwd -P)"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd "${SCRIPT_DIR}"

COMPOSE_FILE="${SCRIPT_DIR}/docker-compose.yml"
ENV_FILE="${SCRIPT_DIR}/.env"
MIN_FREE_KB=31457280 # 30 GiB in 1024-byte blocks

CHECK_ONLY=0
INCLUDE_WEIGHTS=0
KEEP_DAYS=14
BACKUP_LABEL=""
OUTPUT_DIR_ARG=""

TMP_STAGING_DIR=""

log_info() {
    printf '[INFO] %s\n' "$*"
}

log_ok() {
    printf '[OK]   %s\n' "$*"
}

log_warn() {
    printf '[WARN] %s\n' "$*" >&2
}

log_err() {
    printf '[ERR]  %s\n' "$*" >&2
}

die() {
    log_err "$*"
    exit 1
}

cleanup_on_exit() {
    local rc=$?
    if [[ -n "${TMP_STAGING_DIR}" && -d "${TMP_STAGING_DIR}" ]]; then
        rm -rf -- "${TMP_STAGING_DIR}" || true
    fi
    exit "${rc}"
}
trap cleanup_on_exit EXIT INT TERM

usage() {
    cat <<'EOF'
Usage: ./backup.sh [OPTIONS]

Back up ATIN Label PostgreSQL database and AI model registry/inventory.

Options:
  --check              Validate prerequisites and print the backup plan without writing files
  --output-dir DIR     Store backups under DIR (default: $ATINLABEL_DATA_DIR/backups)
  --label NAME         Optional label suffix for the backup directory (A-Za-z0-9._-)
  --keep DAYS          Delete timestamped backups older than DAYS (default: 14; 0 keeps all)
  --include-weights    Include model weight files in models/weights.tar (excluding .staging/.trash)
  -h, --help           Show this help and an example cron entry

Example crontab (run daily at 02:30 without elevated privileges):
  30 2 * * * flock -n /tmp/atinlabel-backup.lock /mnt/atin/atinlabel/backup.sh --keep 14 >> /mnt/atin/atinlabel/data/logs/backup-cron.log 2>&1
EOF
}

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --check)
                CHECK_ONLY=1
                shift
                ;;
            --include-weights)
                INCLUDE_WEIGHTS=1
                shift
                ;;
            --output-dir)
                [[ $# -ge 2 ]] || die "--output-dir requires a directory path"
                OUTPUT_DIR_ARG="$2"
                shift 2
                ;;
            --label)
                [[ $# -ge 2 ]] || die "--label requires a value"
                BACKUP_LABEL="$2"
                [[ "${BACKUP_LABEL}" =~ ^[A-Za-z0-9._-]+$ ]] || die "Invalid --label '${BACKUP_LABEL}' (allowed: A-Za-z0-9._-)"
                shift 2
                ;;
            --keep)
                [[ $# -ge 2 ]] || die "--keep requires a non-negative integer"
                KEEP_DAYS="$2"
                [[ "${KEEP_DAYS}" =~ ^[0-9]+$ ]] || die "Invalid --keep value '${KEEP_DAYS}' (must be a non-negative integer)"
                shift 2
                ;;
            -h|--help)
                usage
                exit 0
                ;;
            *)
                die "Unknown option: $1 (see --help)"
                ;;
        esac
    done
}

canonicalize_path() {
    local input="$1"
    if [[ -z "${input}" ]]; then
        return 1
    fi
    if realpath -m / >/dev/null 2>&1; then
        realpath -m -- "${input}"
        return 0
    fi

    local probe="${input}"
    local suffix=""
    local base=""
    while [[ ! -e "${probe}" && "${probe}" != "/" && "${probe}" != "." ]]; do
        base="${probe##*/}"
        if [[ -n "${base}" ]]; then
            if [[ -n "${suffix}" ]]; then
                suffix="${base}/${suffix}"
            else
                suffix="${base}"
            fi
        fi
        probe="${probe%/*}"
        [[ -n "${probe}" ]] || probe="/"
    done

    local resolved_prefix=""
    if [[ -d "${probe}" ]]; then
        resolved_prefix="$(cd -- "${probe}" && pwd -P)"
    elif [[ -e "${probe}" ]]; then
        resolved_prefix="$(cd -- "$(dirname -- "${probe}")" && pwd -P)/$(basename -- "${probe}")"
    else
        resolved_prefix="${probe}"
    fi

    local combined=""
    if [[ -n "${suffix}" ]]; then
        if [[ "${resolved_prefix}" == "/" ]]; then
            combined="/${suffix}"
        else
            combined="${resolved_prefix}/${suffix}"
        fi
    else
        combined="${resolved_prefix}"
    fi

    # Normalize . and .. lexically
    local IFS='/'
    local -a parts=()
    local -a stack=()
    local part=""
    read -r -a parts <<< "${combined}"
    for part in "${parts[@]}"; do
        case "${part}" in
            ""|".")
                continue
                ;;
            "..")
                if [[ ${#stack[@]} -gt 0 ]]; then
                    unset 'stack[${#stack[@]}-1]'
                fi
                ;;
            *)
                stack+=("${part}")
                ;;
        esac
    done

    if [[ ${#stack[@]} -eq 0 ]]; then
        printf '/\n'
    else
        printf '/%s' "${stack[@]}"
        printf '\n'
    fi
}

paths_overlap() {
    local a="$1"
    local b="$2"
    [[ -n "${a}" && -n "${b}" ]] || return 1
    if [[ "${a}" == "${b}" || "${a}" == "${b}/"* || "${b}" == "${a}/"* ]]; then
        return 0
    fi
    return 1
}

read_env_value() {
    local file="$1"
    local target_key="$2"
    local line=""
    local key=""
    local val=""
    local found=""
    local has_key=0

    [[ -f "${file}" ]] || return 1

    while IFS= read -r line || [[ -n "${line}" ]]; do
        line="${line%$'\r'}"
        [[ "${line}" =~ ^[[:space:]]*(#.*)?$ ]] && continue
        line="${line#export }"
        if [[ "${line}" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
            key="${BASH_REMATCH[1]}"
            if [[ "${key}" == "${target_key}" ]]; then
                has_key=1
                val="${BASH_REMATCH[2]}"
                if [[ "${val}" =~ ^\"(.*)\"[[:space:]]*$ ]]; then
                    val="${BASH_REMATCH[1]}"
                elif [[ "${val}" =~ ^\'(.*)\'[[:space:]]*$ ]]; then
                    val="${BASH_REMATCH[1]}"
                else
                    val="${val%"${val##*[![:space:]]}"}"
                    val="${val#"${val%%[![:space:]]*}"}"
                fi
                found="${val}"
            fi
        fi
    done < "${file}"

    if (( has_key )); then
        printf '%s' "${found}"
        return 0
    fi
    return 1
}

compose() {
    docker compose \
        --project-name "atinlabel" \
        --project-directory "${SCRIPT_DIR}" \
        -f "${COMPOSE_FILE}" \
        --env-file "${ENV_FILE}" \
        "$@"
}

sha256_file() {
    local target="$1"
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum -- "${target}"
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 -- "${target}"
    else
        die "Neither sha256sum nor shasum is installed"
    fi
}

check_own_project_environment() {
    if [[ -n "${COMPOSE_PROJECT_NAME:-}" && "${COMPOSE_PROJECT_NAME}" != "atinlabel" ]]; then
        die "COMPOSE_PROJECT_NAME is set to '${COMPOSE_PROJECT_NAME}'; must be 'atinlabel' or unset"
    fi
    if [[ -n "${COMPOSE_FILE:-}" ]]; then
        local env_cf=""
        env_cf="$(canonicalize_path "${COMPOSE_FILE}")"
        if [[ "${env_cf}" != "${SCRIPT_DIR}/docker-compose.yml" ]]; then
            die "COMPOSE_FILE is set to '${COMPOSE_FILE}'; must point to '${SCRIPT_DIR}/docker-compose.yml'"
        fi
    fi

    export COMPOSE_PROJECT_NAME="atinlabel"
    COMPOSE_FILE="${SCRIPT_DIR}/docker-compose.yml"

    [[ -f "${COMPOSE_FILE}" ]] || die "Missing docker-compose.yml in ${SCRIPT_DIR}"
    if ! grep -Eq '^[[:space:]]*name:[[:space:]]*atinlabel[[:space:]]*$' "${COMPOSE_FILE}"; then
        die "${COMPOSE_FILE} must declare top-level 'name: atinlabel'"
    fi
}

check_docker_available() {
    command -v docker >/dev/null 2>&1 || die "docker CLI is not installed"
    if ! docker info >/dev/null 2>&1; then
        die "Cannot connect to Docker daemon (ensure Docker is running and your user is in the 'docker' group)"
    fi
    if ! docker compose version >/dev/null 2>&1; then
        die "Docker Compose v2 ('docker compose') is required"
    fi
}

check_no_foreign_atinlabel_project() {
    local ps_lines=""
    ps_lines="$(docker ps -a \
        --filter "label=com.docker.compose.project=atinlabel" \
        --format '{{.Names}}|{{.Label "com.docker.compose.project.working_dir"}}|{{.Label "com.docker.compose.project.config_files"}}' 2>/dev/null || true)"

    local line=""
    local cname=""
    local wdir=""
    local cfiles=""
    local wdir_norm=""
    local cf=""
    local cf_norm=""
    local -a cf_list=()

    while IFS= read -r line; do
        [[ -z "${line}" ]] && continue
        IFS='|' read -r cname wdir cfiles <<< "${line}"
        if [[ -z "${wdir}" ]]; then
            die "Container '${cname}' belongs to compose project 'atinlabel' without working_dir metadata; refusing"
        fi
        wdir_norm="$(canonicalize_path "${wdir}")"
        if [[ "${wdir_norm}" != "${SCRIPT_DIR}" ]]; then
            die "Another compose project named 'atinlabel' exists in '${wdir_norm}' (container '${cname}')"
        fi
        if [[ -n "${cfiles}" ]]; then
            IFS=',' read -r -a cf_list <<< "${cfiles}"
            for cf in "${cf_list[@]}"; do
                [[ -n "${cf}" ]] || continue
                if [[ "${cf}" != /* ]]; then
                    cf="${wdir_norm}/${cf}"
                fi
                cf_norm="$(canonicalize_path "${cf}")"
                if [[ "${cf_norm}" != "${COMPOSE_FILE}" ]]; then
                    die "Compose project 'atinlabel' uses unexpected compose file '${cf_norm}' (container '${cname}')"
                fi
            done
        fi
    done <<< "${ps_lines}"

    # Cross-check compose project list if available
    local ls_json=""
    if command -v python3 >/dev/null 2>&1; then
        ls_json="$(docker compose ls -a --format json 2>/dev/null || true)"
        if [[ "${ls_json}" == \[* ]]; then
            local conflict=""
            conflict="$(python3 - "${SCRIPT_DIR}/docker-compose.yml" "${ls_json}" <<'PY'
import json
import os
import sys

expected_cf = os.path.realpath(sys.argv[1])
try:
    items = json.loads(sys.argv[2])
except Exception:
    sys.exit(0)

for item in items:
    if not isinstance(item, dict):
        continue
    if item.get("Name") == "atinlabel":
        raw_cf = item.get("ConfigFiles") or ""
        for part in str(raw_cf).split(","):
            part = part.strip()
            if part and os.path.realpath(part) != expected_cf:
                print(part)
                sys.exit(0)
PY
)"
            if [[ -n "${conflict}" ]]; then
                die "Another compose project named 'atinlabel' references '${conflict}'"
            fi
        fi
    else
        local ls_table=""
        ls_table="$(docker compose ls -a 2>/dev/null || true)"
        local proj_name=""
        local rest=""
        local cfg_field=""
        while IFS= read -r line; do
            [[ -z "${line}" ]] && continue
            read -r proj_name _ rest <<< "${line}"
            if [[ "${proj_name}" == "atinlabel" && -n "${rest}" ]]; then
                cfg_field="${rest%%,*}"
                if [[ -n "${cfg_field}" && "${cfg_field}" == /* ]]; then
                    cf_norm="$(canonicalize_path "${cfg_field}")"
                    if [[ "${cf_norm}" != "${COMPOSE_FILE}" ]]; then
                        die "Another compose project named 'atinlabel' references '${cf_norm}'"
                    fi
                fi
            fi
        done <<< "${ls_table}"
    fi
}

is_system_mount_source() {
    local src="$1"
    case "${src}" in
        ""|/var/run/docker.sock|/run/docker.sock|/etc/localtime|/etc/timezone)
            return 0
            ;;
        /dev|/dev/*|/proc|/proc/*|/sys|/sys/*)
            return 0
            ;;
    esac
    return 1
}

check_foreign_container_overlap() {
    local target="$1"
    local cids=""
    cids="$(docker ps -aq 2>/dev/null || true)"
    [[ -n "${cids}" ]] || return 0

    local cid=""
    local info=""
    local cname=""
    local cproj=""
    local cwdir=""
    local cwdir_norm=""
    local mount_line=""
    local msrc_norm=""

    while IFS= read -r cid; do
        [[ -z "${cid}" ]] && continue
        info="$(docker inspect --format '{{.Name}}|{{index .Config.Labels "com.docker.compose.project"}}|{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "${cid}" 2>/dev/null || true)"
        [[ -n "${info}" ]] || continue
        IFS='|' read -r cname cproj cwdir <<< "${info}"
        cname="${cname#/}"

        if [[ "${cproj}" == "atinlabel" && -n "${cwdir}" ]]; then
            cwdir_norm="$(canonicalize_path "${cwdir}")"
            if [[ "${cwdir_norm}" == "${SCRIPT_DIR}" ]]; then
                continue
            fi
        fi

        if [[ -n "${cwdir}" ]]; then
            cwdir_norm="$(canonicalize_path "${cwdir}")"
            if paths_overlap "${target}" "${cwdir_norm}"; then
                die "Directory '${target}' overlaps foreign compose working directory '${cwdir_norm}' (container '${cname}')"
            fi
        fi

        while IFS= read -r mount_line; do
            [[ -z "${mount_line}" ]] && continue
            is_system_mount_source "${mount_line}" && continue
            msrc_norm="$(canonicalize_path "${mount_line}")"
            if paths_overlap "${target}" "${msrc_norm}"; then
                die "Directory '${target}' overlaps bind mount '${msrc_norm}' of container '${cname}'"
            fi
        done < <(docker inspect --format '{{range .Mounts}}{{if eq .Type "bind"}}{{.Source}}{{"\n"}}{{end}}{{end}}' "${cid}" 2>/dev/null || true)
    done <<< "${cids}"
}

validate_safe_dir() {
    local raw_dir="$1"
    local role="$2"

    [[ -n "${raw_dir}" ]] || die "${role} must not be empty"
    [[ "${raw_dir}" == /* ]] || die "${role} must be an absolute path (got: '${raw_dir}')"
    if [[ "${raw_dir}" == /path/to/* || "${raw_dir}" == *"<"* || "${raw_dir}" == *">"* ]]; then
        die "${role} still contains a placeholder path ('${raw_dir}')"
    fi

    local target=""
    target="$(canonicalize_path "${raw_dir}")"

    case "${target}" in
        /|/root|/home|/etc|/usr|/var|/opt|/tmp|/mnt|/srv|/bin|/sbin|/lib|/lib64|/boot|/dev|/proc|/sys|/run|/mnt/atin|/mnt/atin/docker-data)
            die "${role} '${target}' points to a protected system/root directory"
            ;;
    esac

    if [[ "${target}" == "${SCRIPT_DIR}" ]]; then
        die "${role} '${target}' must not be the repository root itself"
    fi
    if [[ "${SCRIPT_DIR}" == "${target}/"* ]]; then
        die "${role} '${target}' must not be an ancestor of '${SCRIPT_DIR}'"
    fi

    local marker=""
    local cur=""
    local rel=""
    local -a segs=()
    local seg=""
    local seg_lc=""
    local -a app_markers=(
        "docker-compose.yml"
        "docker-compose.yaml"
        "compose.yml"
        "compose.yaml"
        ".git"
        "manage.py"
        "package.json"
        "pyproject.toml"
        "Dockerfile"
    )

    if [[ "${target}" == "${SCRIPT_DIR}/"* ]]; then
        rel="${target#"${SCRIPT_DIR}"/}"
        IFS='/' read -r -a segs <<< "${rel}"
        for seg in "${segs[@]}"; do
            seg_lc="${seg,,}"
            if [[ "${seg_lc}" == *cvat* || "${seg_lc}" == *nuclio* ]]; then
                die "${role} '${target}' points inside a CVAT/Nuclio directory component ('${seg}')"
            fi
        done
        case "${rel%%/*}" in
            cvat|cvat-*|model-hub|docs|dev|tests|site|utils|supervisord|backend_entrypoint.d|ai-models|.git|.agents|.github|.regal)
                die "${role} '${target}' must not point inside repository code directory '${rel%%/*}'"
                ;;
        esac
        cur="${target}"
        while [[ "${cur}" != "${SCRIPT_DIR}" && "${cur}" != "/" ]]; do
            for marker in "${app_markers[@]}"; do
                if [[ -e "${cur}/${marker}" ]]; then
                    die "${role} '${target}' is inside an application directory ('${cur}/${marker}')"
                fi
            done
            cur="$(dirname -- "${cur}")"
        done
    else
        IFS='/' read -r -a segs <<< "${target#/}"
        for seg in "${segs[@]}"; do
            seg_lc="${seg,,}"
            if [[ "${seg_lc}" == *cvat* || "${seg_lc}" == *nuclio* ]]; then
                die "${role} '${target}' contains forbidden CVAT/Nuclio path segment '${seg}'"
            fi
        done
        cur="${target}"
        while [[ "${cur}" != "/" ]]; do
            if [[ "${cur}" != "${SCRIPT_DIR}" ]]; then
                for marker in "${app_markers[@]}"; do
                    if [[ -e "${cur}/${marker}" ]]; then
                        die "${role} '${target}' is inside another application directory ('${cur}/${marker}')"
                    fi
                done
            fi
            cur="$(dirname -- "${cur}")"
        done
    fi

    check_foreign_container_overlap "${target}"
    printf '%s' "${target}"
}

check_free_disk_30gb() {
    local target="$1"
    local label="$2"
    local probe="${target}"

    while [[ ! -e "${probe}" && "${probe}" != "/" ]]; do
        probe="$(dirname -- "${probe}")"
    done

    local df_out=""
    while true; do
        if df_out="$(df -Pk "${probe}" 2>/dev/null)"; then
            break
        fi
        [[ "${probe}" != "/" ]] || die "Cannot determine free disk space for ${label} ('${target}')"
        probe="$(dirname -- "${probe}")"
    done

    local avail_kb=""
    avail_kb="$(printf '%s\n' "${df_out}" | awk 'NR==2 {print $4}')"
    [[ "${avail_kb}" =~ ^[0-9]+$ ]] || die "Failed to parse df output for ${label} ('${probe}')"

    local avail_gb=""
    avail_gb="$(awk -v kb="${avail_kb}" 'BEGIN {printf "%.1f", kb / 1048576}')"
    if (( avail_kb < MIN_FREE_KB )); then
        die "Insufficient free disk space on ${label} (${probe}): ${avail_gb} GB free, minimum 30.0 GB required"
    fi
    log_ok "Disk space on ${label} (${probe}): ${avail_gb} GB free (>= 30.0 GB)"
}

check_data_marker() {
    local data_dir="$1"
    local marker_file="${data_dir}/.atinlabel-data"
    if [[ -f "${marker_file}" ]]; then
        local recorded_dir=""
        recorded_dir="$(read_env_value "${marker_file}" "app_dir" || true)"
        if [[ -n "${recorded_dir}" ]]; then
            local recorded_norm=""
            recorded_norm="$(canonicalize_path "${recorded_dir}")"
            if [[ "${recorded_norm}" != "${SCRIPT_DIR}" ]]; then
                die "${data_dir} belongs to a different ATIN Label directory ('${recorded_norm}')"
            fi
        fi
    fi
}

check_db_ready() {
    local cid=""
    cid="$(compose ps -q cvat_db 2>/dev/null || true)"
    if [[ -z "${cid}" ]]; then
        return 1
    fi
    local running=""
    running="$(docker inspect --format '{{.State.Running}}' "${cid}" 2>/dev/null || true)"
    [[ "${running}" == "true" ]] || return 1
    # shellcheck disable=SC2016
    compose exec -T cvat_db sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB" >/dev/null 2>&1'
}

collect_protected_backups() {
    local releases_dir="$1"
    [[ -d "${releases_dir}" ]] || return 0
    local rel_file=""
    local bdir=""
    for rel_file in "${releases_dir}"/*.env; do
        [[ -f "${rel_file}" ]] || continue
        bdir="$(read_env_value "${rel_file}" "PRE_DEPLOY_BACKUP_DIR" || true)"
        if [[ -n "${bdir}" ]]; then
            canonicalize_path "${bdir}"
        fi
    done
}

run_retention_cleanup() {
    local backup_root="$1"
    local current_backup="$2"
    local releases_dir="$3"

    if (( KEEP_DAYS <= 0 )); then
        log_info "Retention cleanup skipped (--keep 0)"
        return 0
    fi

    local -a protected=()
    local p=""
    while IFS= read -r p; do
        [[ -n "${p}" ]] && protected+=("${p}")
    done < <(collect_protected_backups "${releases_dir}")
    protected+=("$(canonicalize_path "${current_backup}")")
    if [[ -L "${backup_root}/latest" ]]; then
        local latest_target=""
        latest_target="$(canonicalize_path "${backup_root}/latest")"
        protected+=("${latest_target}")
    fi

    local cand=""
    local cand_norm=""
    local base=""
    local skip=0
    local removed=0

    while IFS= read -r -d '' cand; do
        base="$(basename -- "${cand}")"
        if [[ ! "${base}" =~ ^20[0-9]{6}-[0-9]{6}([._-][A-Za-z0-9._-]+)?$ ]]; then
            continue
        fi
        cand_norm="$(canonicalize_path "${cand}")"
        if [[ "$(dirname -- "${cand_norm}")" != "${backup_root}" ]]; then
            continue
        fi
        skip=0
        for p in "${protected[@]}"; do
            if [[ "${cand_norm}" == "${p}" ]]; then
                skip=1
                break
            fi
        done
        if (( skip )); then
            log_info "Keeping referenced/recent backup: ${base}"
            continue
        fi
        rm -rf -- "${cand_norm}"
        removed=$((removed + 1))
        log_info "Expired old backup (> ${KEEP_DAYS}d): ${base}"
    done < <(find "${backup_root}" -mindepth 1 -maxdepth 1 -type d -mtime +"${KEEP_DAYS}" -print0 2>/dev/null || true)

    log_info "Retention cleanup complete (removed ${removed} expired backup(s), policy: ${KEEP_DAYS} days)"
}

main() {
    parse_args "$@"

    check_own_project_environment
    check_docker_available
    check_no_foreign_atinlabel_project

    [[ -f "${ENV_FILE}" ]] || die "Missing ${ENV_FILE}; run ./deploy.sh first"

    local raw_data_dir=""
    raw_data_dir="$(read_env_value "${ENV_FILE}" "ATINLABEL_DATA_DIR" || true)"
    [[ -n "${raw_data_dir}" ]] || die "ATINLABEL_DATA_DIR is missing in ${ENV_FILE}"

    local data_dir=""
    data_dir="$(validate_safe_dir "${raw_data_dir}" "ATINLABEL_DATA_DIR")"
    check_data_marker "${data_dir}"
    log_ok "Validated ATINLABEL_DATA_DIR: ${data_dir}"

    local backup_root=""
    if [[ -n "${OUTPUT_DIR_ARG}" ]]; then
        local out_raw="${OUTPUT_DIR_ARG}"
        if [[ "${out_raw}" != /* ]]; then
            out_raw="${CALLER_PWD}/${out_raw}"
        fi
        backup_root="$(validate_safe_dir "${out_raw}" "--output-dir")"
    else
        backup_root="${data_dir}/backups"
    fi
    log_ok "Validated backup destination: ${backup_root}"

    check_free_disk_30gb "${backup_root}" "backup destination"

    local version=""
    local pg_db=""
    local pg_user=""
    version="$(read_env_value "${ENV_FILE}" "ATINLABEL_VERSION" || printf 'dev')"
    pg_db="$(read_env_value "${ENV_FILE}" "ATINLABEL_POSTGRES_DB" || printf 'cvat')"
    pg_user="$(read_env_value "${ENV_FILE}" "ATINLABEL_POSTGRES_USER" || printf 'atinlabel')"

    local db_ready=0
    if check_db_ready; then
        db_ready=1
        log_ok "PostgreSQL service (cvat_db) is running and ready"
    else
        if (( CHECK_ONLY )); then
            log_warn "PostgreSQL service (cvat_db) is not running or not ready; real backup requires cvat_db to be running"
        else
            die "PostgreSQL service (cvat_db) for project 'atinlabel' in ${SCRIPT_DIR} is not running or not ready"
        fi
    fi

    local timestamp=""
    timestamp="$(date -u +%Y%m%d-%H%M%S)"
    local label_part=""
    if [[ -n "${BACKUP_LABEL}" ]]; then
        label_part="-${BACKUP_LABEL}"
    fi
    local backup_name="${timestamp}${label_part}"
    local final_dir="${backup_root}/${backup_name}"
    if [[ -e "${final_dir}" ]]; then
        backup_name="${timestamp}-$$${label_part}"
        final_dir="${backup_root}/${backup_name}"
    fi

    if (( CHECK_ONLY )); then
        printf '\n=== ATIN Label Backup Plan (--check) ===\n'
        printf 'Project          : atinlabel (%s)\n' "${SCRIPT_DIR}"
        printf 'Database         : %s (user: %s, ready: %s)\n' "${pg_db}" "${pg_user}" "$( (( db_ready )) && printf 'yes' || printf 'no' )"
        printf 'Destination      : %s\n' "${final_dir}"
        printf 'Model registry   : %s/ai_engine/registry/models.json\n' "${data_dir}"
        printf 'Include weights  : %s\n' "$( (( INCLUDE_WEIGHTS )) && printf 'yes (models/weights.tar)' || printf 'no (SHA-256 inventory only)' )"
        printf 'Retention        : %s\n' "$( (( KEEP_DAYS > 0 )) && printf '%s days' "${KEEP_DAYS}" || printf 'disabled (--keep 0)' )"
        printf 'No files or containers were modified.\n'
        if (( ! db_ready )); then
            exit 1
        fi
        exit 0
    fi

    local registry_dir="${data_dir}/ai_engine/registry"
    local models_dir="${data_dir}/ai_engine/models"
    local releases_dir="${data_dir}/deploy/releases"

    (
        umask 077
        mkdir -p -- "${backup_root}"
    )

    TMP_STAGING_DIR="${backup_root}/.tmp-${backup_name}-$$"
    (
        umask 077
        mkdir -p -- "${TMP_STAGING_DIR}/models"

        log_info "Dumping PostgreSQL database '${pg_db}'..."
        # shellcheck disable=SC2016
        compose exec -T cvat_db sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --no-privileges' \
            | gzip -c > "${TMP_STAGING_DIR}/database.sql.gz"
        gzip -t "${TMP_STAGING_DIR}/database.sql.gz"
        [[ -s "${TMP_STAGING_DIR}/database.sql.gz" ]] || die "Database dump produced an empty archive"

        # Capture applied Django migration list (empty if DB has not migrated yet)
        # shellcheck disable=SC2016
        compose exec -T cvat_db sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -t -A -F ":" -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT app, name FROM django_migrations ORDER BY app, name;"' \
            > "${TMP_STAGING_DIR}/migrations.txt" 2>/dev/null || : > "${TMP_STAGING_DIR}/migrations.txt"

        local registry_found="no"
        if [[ -f "${registry_dir}/models.json" ]]; then
            cp -p -- "${registry_dir}/models.json" "${TMP_STAGING_DIR}/models/models.json"
            registry_found="yes"
        fi
        if [[ -d "${registry_dir}" ]]; then
            local extra_json=""
            while IFS= read -r -d '' extra_json; do
                local extra_base=""
                extra_base="$(basename -- "${extra_json}")"
                [[ "${extra_base}" == "models.json" ]] && continue
                cp -p -- "${extra_json}" "${TMP_STAGING_DIR}/models/${extra_base}"
            done < <(find "${registry_dir}" -maxdepth 1 -type f -name '*.json' -print0 2>/dev/null || true)
        fi

        local inventory_file="${TMP_STAGING_DIR}/models/weights_inventory.txt"
        : > "${inventory_file}"
        local weight_count=0
        if [[ -d "${models_dir}" ]]; then
            local wf=""
            local wrel=""
            local wsize=""
            local wsha=""
            while IFS= read -r -d '' wf; do
                wrel="${wf#"${models_dir}"/}"
                wsize="$(wc -c < "${wf}" | tr -d '[:space:]')"
                wsha="$(sha256_file "${wf}" | awk '{print $1}')"
                printf '%s\t%s\t%s\n' "${wsha}" "${wsize}" "${wrel}" >> "${inventory_file}"
                weight_count=$((weight_count + 1))
            done < <(find "${models_dir}" -type f ! -path "${models_dir}/.staging/*" ! -path "${models_dir}/.trash/*" ! -path "${models_dir}/.staging" ! -path "${models_dir}/.trash" -print0 2>/dev/null | LC_ALL=C sort -z || true)
        fi

        local weights_archived="no"
        if (( INCLUDE_WEIGHTS )) && (( weight_count > 0 )); then
            log_info "Archiving ${weight_count} model weight file(s)..."
            tar -C "${models_dir}" --exclude='.staging' --exclude='.trash' -cf "${TMP_STAGING_DIR}/models/weights.tar" .
            weights_archived="yes"
        fi

        cat > "${TMP_STAGING_DIR}/metadata.txt" <<EOF
created_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)
project=atinlabel
app_dir=${SCRIPT_DIR}
data_dir=${data_dir}
version=${version}
postgres_db=${pg_db}
postgres_user=${pg_user}
label=${BACKUP_LABEL}
registry_present=${registry_found}
weight_files_inventoried=${weight_count}
weights_archived=${weights_archived}
EOF

        (
            cd -- "${TMP_STAGING_DIR}"
            : > SHA256SUMS
            local rel_file=""
            while IFS= read -r -d '' rel_file; do
                rel_file="${rel_file#./}"
                sha256_file "${rel_file}" >> SHA256SUMS
            done < <(find . -type f ! -name 'SHA256SUMS' -print0 | LC_ALL=C sort -z)
        )
    )

    mv -- "${TMP_STAGING_DIR}" "${final_dir}"
    TMP_STAGING_DIR=""
    ln -sfn "${backup_name}" "${backup_root}/latest"

    run_retention_cleanup "${backup_root}" "${final_dir}" "${releases_dir}"

    log_ok "Backup completed: ${final_dir}"
    printf 'BACKUP_PATH=%s\n' "${final_dir}"
}

main "$@"
