#!/usr/bin/env bash
# ATIN Label deployment and rollback script
# Safe for shared servers: operates strictly inside its own directory and compose project 'atinlabel'.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd "${SCRIPT_DIR}"

COMPOSE_FILE="${SCRIPT_DIR}/docker-compose.yml"
ENV_FILE="${SCRIPT_DIR}/.env"
MIN_FREE_KB=31457280 # 30 GiB in 1024-byte blocks
HEALTH_TIMEOUT_SECONDS="${ATINLABEL_HEALTH_TIMEOUT:-240}"
BUILDER_NAME="atinlabel_builder"
BUILD_CPUS="${ATINLABEL_BUILD_CPUS:-8}"
BUILD_MEMORY="${ATINLABEL_BUILD_MEMORY:-8g}"

MODE="deploy"
CHECK_ONLY=0
NO_BUILD=0
RESTORE_DB=0
TARGET_RELEASE_ARG=""
CHECK_FAILURES=0

EXPECTED_SERVICES=(
    cvat_db
    cvat_redis_inmem
    cvat_redis_ondisk
    cvat_opa
    cvat_server
    cvat_worker_main
    cvat_worker_annotation
    cvat_worker_chunks
    cvat_ui
    traefik
    ai_engine
)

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

report_preflight_fail() {
    local msg="$1"
    if (( CHECK_ONLY )); then
        printf '[FAIL] %s\n' "${msg}" >&2
        CHECK_FAILURES=$((CHECK_FAILURES + 1))
    else
        die "${msg}"
    fi
}

usage() {
    cat <<'EOF'
Usage:
  ./deploy.sh [--check] [--no-build]
  ./deploy.sh --rollback [RELEASE_ID] [--restore-db] [--check]
  ./deploy.sh --list-releases

Deploy, update, verify, or roll back ATIN Label in its own directory on compose project 'atinlabel'.

Options:
  --check                  Run all preflight checks and print planned actions without making changes
  --no-build               Deploy without rebuilding images (requires local images for current version)
  --rollback [RELEASE_ID]  Roll back to previous release (or specified RELEASE_ID)
  --restore-db             With --rollback, force restoring the pre-deploy PostgreSQL backup
  --list-releases          List recorded releases and rollback metadata
  -h, --help               Show this help message
EOF
}

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --check)
                CHECK_ONLY=1
                shift
                ;;
            --no-build)
                NO_BUILD=1
                shift
                ;;
            --restore-db)
                RESTORE_DB=1
                shift
                ;;
            --list-releases)
                [[ "${MODE}" == "deploy" ]] || die "--list-releases cannot be combined with --${MODE}"
                MODE="list"
                shift
                ;;
            --rollback)
                [[ "${MODE}" == "deploy" ]] || die "--rollback cannot be combined with --${MODE}"
                MODE="rollback"
                shift
                if [[ $# -gt 0 && "$1" != -* ]]; then
                    TARGET_RELEASE_ARG="$1"
                    [[ "${TARGET_RELEASE_ARG}" =~ ^[A-Za-z0-9._-]+$ ]] || die "Invalid RELEASE_ID '${TARGET_RELEASE_ARG}'"
                    shift
                fi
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

    if (( RESTORE_DB )) && [[ "${MODE}" != "rollback" ]]; then
        die "--restore-db can only be used together with --rollback"
    fi
    if (( NO_BUILD )) && [[ "${MODE}" != "deploy" ]]; then
        die "--no-build can only be used for normal deployment"
    fi
    if [[ "${MODE}" == "list" ]] && (( CHECK_ONLY )); then
        die "--check cannot be combined with --list-releases"
    fi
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

update_env_key() {
    local file="$1"
    local target_key="$2"
    local new_val="$3"
    local tmp_file=""
    tmp_file="${file}.tmp.$$"

    local line=""
    local replaced=0
    (
        umask 077
        : > "${tmp_file}"
        chmod 600 "${tmp_file}"
        while IFS= read -r line || [[ -n "${line}" ]]; do
            line="${line%$'\r'}"
            if [[ "${line}" =~ ^[[:space:]]*(export[[:space:]]+)?${target_key}= ]]; then
                if (( ! replaced )); then
                    printf '%s=%s\n' "${target_key}" "${new_val}" >> "${tmp_file}"
                    replaced=1
                fi
            else
                printf '%s\n' "${line}" >> "${tmp_file}"
            fi
        done < "${file}"
        if (( ! replaced )); then
            printf '%s=%s\n' "${target_key}" "${new_val}" >> "${tmp_file}"
        fi
    )
    chmod 600 "${tmp_file}"
    mv -- "${tmp_file}" "${file}"
}

compose() {
    docker compose \
        --project-name "atinlabel" \
        --project-directory "${SCRIPT_DIR}" \
        -f "${COMPOSE_FILE}" \
        --env-file "${ENV_FILE}" \
        "$@"
}

# Builds run inside the Docker daemon, where "nice" has no effect. A builder container of our own has
# CPU and memory limits, so a build cannot slow down the other services on this machine.
ensure_builder() {
    if ! docker buildx inspect "${BUILDER_NAME}" >/dev/null 2>&1; then
        docker buildx create --name "${BUILDER_NAME}" --driver docker-container \
            --driver-opt "memory=${BUILD_MEMORY},cpu-period=100000,cpu-quota=$((BUILD_CPUS * 100000))" >/dev/null
        log_ok "Created build container '${BUILDER_NAME}' (${BUILD_CPUS} CPUs, ${BUILD_MEMORY} RAM)"
    fi
}

compose_build_service() {
    BUILDX_BUILDER="${BUILDER_NAME}" compose build "$1"
}

compose_check_no_env() {
    docker compose \
        --project-name "atinlabel" \
        --project-directory "${SCRIPT_DIR}" \
        -f "${COMPOSE_FILE}" \
        --env-file /dev/null \
        "$@"
}

get_file_mode() {
    local file="$1"
    if stat -c '%a' "${file}" >/dev/null 2>&1; then
        stat -c '%a' "${file}"
    elif stat -f '%Lp' "${file}" >/dev/null 2>&1; then
        stat -f '%Lp' "${file}"
    else
        printf 'unknown'
    fi
}

generate_hex_secret() {
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -hex 32
    elif command -v python3 >/dev/null 2>&1; then
        python3 -c 'import secrets; print(secrets.token_hex(32))'
    else
        od -An -tx1 -N32 /dev/urandom | tr -d ' \n'
        printf '\n'
    fi
}

detect_primary_ip() {
    local ip=""
    if command -v ip >/dev/null 2>&1; then
        ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="src") {print $(i+1); exit}}' || true)"
    fi
    if [[ -z "${ip}" ]] && command -v hostname >/dev/null 2>&1; then
        ip="$(hostname -I 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i !~ /^127\./ && $i !~ /:/) {print $i; exit}}' || true)"
    fi
    if [[ -z "${ip}" ]]; then
        ip="localhost"
    fi
    printf '%s' "${ip}"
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
    log_ok "Own directory and compose project verified: ${SCRIPT_DIR} (project: atinlabel)"
}

check_docker_available() {
    command -v docker >/dev/null 2>&1 || die "docker CLI is not installed"
    if ! docker info >/dev/null 2>&1; then
        die "Cannot connect to Docker daemon (ensure Docker is running and your account belongs to the 'docker' group)"
    fi
    if ! docker compose version >/dev/null 2>&1; then
        die "Docker Compose v2 ('docker compose') is required"
    fi
    log_ok "Docker Engine and Docker Compose v2 are available"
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
            die "Container '${cname}' belongs to compose project 'atinlabel' without working_dir label; refusing"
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
    log_ok "No conflicting 'atinlabel' compose project in other directories"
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
                die "Data directory '${target}' overlaps foreign compose working directory '${cwdir_norm}' (container '${cname}')"
            fi
        fi

        while IFS= read -r mount_line; do
            [[ -z "${mount_line}" ]] && continue
            is_system_mount_source "${mount_line}" && continue
            msrc_norm="$(canonicalize_path "${mount_line}")"
            if paths_overlap "${target}" "${msrc_norm}"; then
                die "Data directory '${target}' overlaps bind mount '${msrc_norm}' of container '${cname}'"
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

    local marker_file="${target}/.atinlabel-data"
    if [[ -f "${marker_file}" ]]; then
        local recorded_dir=""
        recorded_dir="$(read_env_value "${marker_file}" "app_dir" || true)"
        if [[ -n "${recorded_dir}" ]]; then
            local recorded_norm=""
            recorded_norm="$(canonicalize_path "${recorded_dir}")"
            if [[ "${recorded_norm}" != "${SCRIPT_DIR}" ]]; then
                die "${target} belongs to a different ATIN Label directory ('${recorded_norm}')"
            fi
        fi
    fi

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
        if [[ "${probe}" == "/" ]]; then
            report_preflight_fail "Cannot determine free disk space for ${label} ('${target}')"
            return 0
        fi
        probe="$(dirname -- "${probe}")"
    done

    local avail_kb=""
    avail_kb="$(printf '%s\n' "${df_out}" | awk 'NR==2 {print $4}')"
    if [[ ! "${avail_kb}" =~ ^[0-9]+$ ]]; then
        report_preflight_fail "Failed to parse df output for ${label} ('${probe}')"
        return 0
    fi

    local avail_gb=""
    avail_gb="$(awk -v kb="${avail_kb}" 'BEGIN {printf "%.1f", kb / 1048576}')"
    if (( avail_kb < MIN_FREE_KB )); then
        report_preflight_fail "Insufficient free disk space on ${label} (${probe}): ${avail_gb} GB free, minimum 30.0 GB required"
    else
        log_ok "Disk space on ${label} (${probe}): ${avail_gb} GB free (>= 30.0 GB)"
    fi
}

ports_publish_port() {
    local ports_str="$1"
    local target_port="$2"
    local -a entries=()
    local entry=""
    local host_part=""
    local host_port=""
    IFS=',' read -r -a entries <<< "${ports_str}"
    for entry in "${entries[@]}"; do
        [[ "${entry}" == *"->"* ]] || continue
        host_part="${entry%%->*}"
        host_part="${host_part#"${host_part%%[![:space:]]*}"}"
        host_part="${host_part%"${host_part##*[![:space:]]}"}"
        if [[ "${host_part}" == *:* ]]; then
            host_port="${host_part##*:}"
        else
            host_port="${host_part}"
        fi
        if [[ "${host_port}" == "${target_port}" ]]; then
            return 0
        fi
    done
    return 1
}

check_host_port_listening() {
    local port="$1"
    if command -v ss >/dev/null 2>&1; then
        local ss_out=""
        if ss_out="$(ss -H -ltn "sport = :${port}" 2>/dev/null)"; then
            if [[ -n "${ss_out}" ]]; then
                return 0
            fi
            return 1
        fi
    fi

    if command -v netstat >/dev/null 2>&1; then
        if netstat -ltn 2>/dev/null | awk -v p=":${port}" '$6 == "LISTEN" && $4 ~ (p "$") {found=1} END{exit !found}'; then
            return 0
        fi
        return 1
    fi

    local port_hex=""
    port_hex="$(printf '%04X' "${port}")"
    local tcp_file=""
    for tcp_file in /proc/net/tcp /proc/net/tcp6; do
        [[ -r "${tcp_file}" ]] || continue
        if awk -v hex=":${port_hex}" 'NR > 1 && $4 == "0A" && toupper($2) ~ (hex "$") {found=1} END{exit !found}' "${tcp_file}"; then
            return 0
        fi
    done
    return 1
}

check_port_available() {
    local port="$1"
    if [[ ! "${port}" =~ ^[0-9]+$ ]] || (( port < 1 || port > 65535 )); then
        report_preflight_fail "Invalid port '${port}' (must be 1..65535)"
        return 0
    fi

    local own_traefik_on_port=0
    local ps_ports=""
    ps_ports="$(docker ps --format '{{.Names}}|{{.Label "com.docker.compose.project"}}|{{.Label "com.docker.compose.project.working_dir"}}|{{.Label "com.docker.compose.service"}}|{{.Ports}}' 2>/dev/null || true)"

    local line=""
    local cname=""
    local cproj=""
    local cwdir=""
    local csvc=""
    local cports=""
    local cwdir_norm=""

    while IFS= read -r line; do
        [[ -z "${line}" ]] && continue
        IFS='|' read -r cname cproj cwdir csvc cports <<< "${line}"
        [[ -n "${cports}" ]] || continue
        if ports_publish_port "${cports}" "${port}"; then
            cwdir_norm=""
            [[ -n "${cwdir}" ]] && cwdir_norm="$(canonicalize_path "${cwdir}")"
            if [[ "${cproj}" == "atinlabel" && "${cwdir_norm}" == "${SCRIPT_DIR}" && "${csvc}" == "traefik" ]]; then
                own_traefik_on_port=1
            else
                report_preflight_fail "Port ${port} is already used by container '${cname}' (project: ${cproj:-none}, dir: ${cwdir_norm:-unknown})"
                return 0
            fi
        fi
    done <<< "${ps_ports}"

    if (( own_traefik_on_port )); then
        log_ok "Port ${port} is held by this deployment's own traefik container (safe for update/rollback)"
        return 0
    fi

    if check_host_port_listening "${port}"; then
        report_preflight_fail "Host TCP port ${port} is already in use by another process"
    else
        log_ok "Host TCP port ${port} is available"
    fi
}

check_gpu_available() {
    if ! command -v nvidia-smi >/dev/null 2>&1; then
        report_preflight_fail "nvidia-smi not found; an NVIDIA GPU and driver are required for ai_engine"
        return 0
    fi

    local smi_out=""
    if ! smi_out="$(nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv,noheader 2>/dev/null)" || [[ -z "${smi_out}" ]]; then
        report_preflight_fail "nvidia-smi failed to detect an NVIDIA GPU"
        return 0
    fi

    local runtimes_out=""
    runtimes_out="$(docker info --format '{{json .Runtimes}}' 2>/dev/null || docker info 2>/dev/null || true)"
    if [[ "${runtimes_out,,}" != *nvidia* ]]; then
        report_preflight_fail "NVIDIA Container Toolkit runtime ('nvidia') is not configured in Docker"
        return 0
    fi

    local first_gpu=""
    first_gpu="$(printf '%s\n' "${smi_out}" | head -n 1)"
    log_ok "GPU & NVIDIA Docker runtime detected (${first_gpu})"
}

resolve_and_validate_config() {
    ENV_EXISTS=0
    ENV_MODE="not created yet"

    if [[ -f "${ENV_FILE}" ]]; then
        ENV_EXISTS=1
        ENV_MODE="$(get_file_mode "${ENV_FILE}")"

        CFG_HOST="$(read_env_value "${ENV_FILE}" "ATINLABEL_HOST" || printf 'localhost')"
        CFG_PORT="$(read_env_value "${ENV_FILE}" "ATINLABEL_PORT" || printf '8088')"
        CFG_VERSION="$(read_env_value "${ENV_FILE}" "ATINLABEL_VERSION" || printf 'dev')"
        CFG_ALLOWED_HOSTS="$(read_env_value "${ENV_FILE}" "ATINLABEL_ALLOWED_HOSTS" || printf '*')"
        CFG_BASE_URL="$(read_env_value "${ENV_FILE}" "ATINLABEL_BASE_URL" || true)"
        CFG_PG_DB="$(read_env_value "${ENV_FILE}" "ATINLABEL_POSTGRES_DB" || printf 'cvat')"
        CFG_PG_USER="$(read_env_value "${ENV_FILE}" "ATINLABEL_POSTGRES_USER" || printf 'atinlabel')"
        local raw_data_dir=""
        raw_data_dir="$(read_env_value "${ENV_FILE}" "ATINLABEL_DATA_DIR" || true)"
        [[ -n "${raw_data_dir}" ]] || die "ATINLABEL_DATA_DIR is missing in ${ENV_FILE}"
        CFG_DATA_DIR="$(validate_safe_dir "${raw_data_dir}" "ATINLABEL_DATA_DIR")"

        local key_name=""
        local secret_val=""
        for key_name in DJANGO_SECRET_KEY ATINLABEL_POSTGRES_PASSWORD MODEL_HUB_API_KEY; do
            secret_val="$(read_env_value "${ENV_FILE}" "${key_name}" || true)"
            if [[ -z "${secret_val}" || "${secret_val}" == replace-with-strong-* ]]; then
                report_preflight_fail "${key_name} in ${ENV_FILE} is empty or still set to a placeholder"
            fi
        done

        if [[ "${ENV_MODE}" != "600" ]]; then
            log_warn "${ENV_FILE} currently has permissions ${ENV_MODE} (mode 600 recommended/enforced on run)"
        else
            log_ok "Existing .env found with mode 600 and required secrets configured"
        fi
    else
        if [[ "${MODE}" == "rollback" || "${MODE}" == "list" ]]; then
            die "Missing ${ENV_FILE}; cannot run --${MODE} without an existing deployment"
        fi

        if [[ -n "${ATINLABEL_HOST:-}" ]]; then
            CFG_HOST="${ATINLABEL_HOST}"
        else
            CFG_HOST="$(detect_primary_ip)"
        fi
        CFG_PORT="${ATINLABEL_PORT:-8088}"
        CFG_VERSION="${ATINLABEL_VERSION:-dev}"
        CFG_ALLOWED_HOSTS="${ATINLABEL_ALLOWED_HOSTS:-*}"
        CFG_BASE_URL="${ATINLABEL_BASE_URL:-}"
        CFG_PG_DB="${ATINLABEL_POSTGRES_DB:-cvat}"
        CFG_PG_USER="${ATINLABEL_POSTGRES_USER:-atinlabel}"

        local raw_default_data="${ATINLABEL_DATA_DIR:-${SCRIPT_DIR}/data}"
        CFG_DATA_DIR="$(validate_safe_dir "${raw_default_data}" "ATINLABEL_DATA_DIR")"
        log_ok "No .env yet; will generate .env (mode 600) with random secrets on deploy"
    fi

    [[ -n "${CFG_HOST}" ]] || CFG_HOST="localhost"
    [[ -n "${CFG_PG_DB}" ]] || CFG_PG_DB="cvat"
    [[ -n "${CFG_PG_USER}" ]] || CFG_PG_USER="atinlabel"
    log_ok "Validated data directory: ${CFG_DATA_DIR}"
}

run_common_preflights() {
    check_own_project_environment
    check_docker_available
    check_no_foreign_atinlabel_project
    resolve_and_validate_config

    check_free_disk_30gb "${CFG_DATA_DIR}" "ATINLABEL_DATA_DIR"
    check_free_disk_30gb "${SCRIPT_DIR}" "repository directory"

    local docker_root=""
    docker_root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
    if [[ -n "${docker_root}" ]]; then
        check_free_disk_30gb "${docker_root}" "Docker storage"
    fi

    check_port_available "${CFG_PORT}"
    check_gpu_available
}

verify_local_images_exist() {
    local tag="$1"
    local img=""
    for img in "atinlabel/server:${tag}" "atinlabel/ui:${tag}" "atinlabel/ai-engine:${tag}"; do
        docker image inspect "${img}" >/dev/null 2>&1 || die "Required Docker image not found locally: ${img}"
    done
}

verify_manifest_images_exist() {
    local s_img="$1"
    local u_img="$2"
    local a_img="$3"
    local img=""
    for img in "${s_img}" "${u_img}" "${a_img}"; do
        docker image inspect "${img}" >/dev/null 2>&1 || die "Required release image not found locally: ${img}"
    done
}

get_migrations_hash() {
    local cid=""
    cid="$(compose ps -q cvat_db 2>/dev/null || true)"
    [[ -n "${cid}" ]] || return 1
    local running=""
    running="$(docker inspect --format '{{.State.Running}}' "${cid}" 2>/dev/null || true)"
    [[ "${running}" == "true" ]] || return 1
    # shellcheck disable=SC2016
    compose exec -T cvat_db sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB" >/dev/null 2>&1' || return 1

    local mig_out=""
    # shellcheck disable=SC2016
    if ! mig_out="$(compose exec -T cvat_db sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -t -A -F ":" -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT app, name FROM django_migrations ORDER BY app, name;"' 2>/dev/null)"; then
        return 1
    fi
    [[ -n "${mig_out}" ]] || return 1

    if command -v sha256sum >/dev/null 2>&1; then
        printf '%s\n' "${mig_out}" | sha256sum | awk '{print $1}'
    else
        printf '%s\n' "${mig_out}" | shasum -a 256 | awk '{print $1}'
    fi
}

check_db_service_ready() {
    local cid=""
    cid="$(compose ps -q cvat_db 2>/dev/null || true)"
    [[ -n "${cid}" ]] || return 1
    local running=""
    running="$(docker inspect --format '{{.State.Running}}' "${cid}" 2>/dev/null || true)"
    [[ "${running}" == "true" ]] || return 1
    # shellcheck disable=SC2016
    compose exec -T cvat_db sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB" >/dev/null 2>&1'
}

wait_for_db_ready() {
    local deadline=$((SECONDS + 90))
    while (( SECONDS < deadline )); do
        if check_db_service_ready; then
            return 0
        fi
        sleep 2
    done
    return 1
}

check_http_endpoint() {
    local path="$1"
    local svc_fallback="$2"
    local internal_url="$3"

    if command -v curl >/dev/null 2>&1; then
        curl -fsS --max-time 5 -H "Host: ${CFG_HOST}" "http://127.0.0.1:${CFG_PORT}${path}" >/dev/null 2>&1 && return 0
    fi

    if [[ "${svc_fallback}" == "cvat_server" ]]; then
        compose exec -T cvat_server curl -fsS --max-time 5 "${internal_url}" >/dev/null 2>&1 && return 0
    elif [[ "${svc_fallback}" == "cvat_ui" ]]; then
        compose exec -T cvat_ui sh -c "command -v curl >/dev/null 2>&1 && curl -fsS --max-time 5 '${internal_url}' >/dev/null 2>&1 || wget -q -O /dev/null '${internal_url}'" >/dev/null 2>&1 && return 0
    fi
    return 1
}

check_ai_engine_health() {
    compose exec -T ai_engine python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8081/health', timeout=5).read()" >/dev/null 2>&1
}

FAILED_SERVICE=""

check_all_services_running() {
    local svc=""
    local cid=""
    local running=""
    for svc in "${EXPECTED_SERVICES[@]}"; do
        FAILED_SERVICE="${svc}"
        cid="$(compose ps -q "${svc}" 2>/dev/null || true)"
        [[ -n "${cid}" ]] || return 1
        running="$(docker inspect --format '{{.State.Running}} {{.State.Restarting}}' "${cid}" 2>/dev/null || true)"
        [[ "${running}" == "true false" ]] || return 1
    done
    FAILED_SERVICE=""
    return 0
}

wait_for_healthy() {
    local deadline=$((SECONDS + HEALTH_TIMEOUT_SECONDS))
    local services_ok=0
    local db_ok=0
    local server_ok=0
    local ui_ok=0
    local ai_ok=0

    log_info "Waiting for ATIN Label services to become healthy (timeout: ${HEALTH_TIMEOUT_SECONDS}s)..."
    while (( SECONDS < deadline )); do
        services_ok=0
        db_ok=0
        server_ok=0
        ui_ok=0
        ai_ok=0

        check_all_services_running && services_ok=1
        check_db_service_ready && db_ok=1
        check_http_endpoint "/api/server/health/?format=json" "cvat_server" "http://127.0.0.1:8080/api/server/health/?format=json" && server_ok=1
        check_http_endpoint "/" "cvat_ui" "http://127.0.0.1:8000/" && ui_ok=1
        check_ai_engine_health && ai_ok=1

        if (( services_ok && db_ok && server_ok && ui_ok && ai_ok )); then
            log_ok "All 11 services are running and health checks passed"
            return 0
        fi
        sleep 5
    done

    if [[ -n "${FAILED_SERVICE}" ]]; then
        log_err "Service '${FAILED_SERVICE}' is not running or keeps restarting. Its last log lines:"
        compose logs --tail=10 --no-log-prefix "${FAILED_SERVICE}" >&2 || true
    fi
    log_err "Health check timed out after ${HEALTH_TIMEOUT_SECONDS}s (services=${services_ok}, db=${db_ok}, server=${server_ok}, ui=${ui_ok}, ai_engine=${ai_ok})"
    log_err "Check status with: docker compose -p atinlabel ps"
    log_err "Check logs with  : docker compose -p atinlabel logs --tail=50"
    log_err "To roll back     : ./deploy.sh --rollback"
    return 1
}

write_release_manifest() {
    local file="$1"
    local rel_id="$2"
    local created_utc="$3"
    local status="$4"
    local prev_rel="$5"
    local backup_dir="$6"
    local prev_mig="$7"
    local post_mig="$8"
    local db_changed="$9"
    local s_img="${10}"
    local u_img="${11}"
    local a_img="${12}"

    (
        umask 077
        cat > "${file}.tmp.$$" <<EOF
RELEASE_ID=${rel_id}
CREATED_UTC=${created_utc}
STATUS=${status}
PREV_RELEASE_ID=${prev_rel}
PRE_DEPLOY_BACKUP_DIR=${backup_dir}
PREV_MIGRATIONS_HASH=${prev_mig}
POST_MIGRATIONS_HASH=${post_mig}
DB_CHANGED=${db_changed}
SERVER_IMAGE=${s_img}
UI_IMAGE=${u_img}
AI_ENGINE_IMAGE=${a_img}
EOF
    )
    mv -- "${file}.tmp.$$" "${file}"
}

create_initial_env_file() {
    local tmp_env="${ENV_FILE}.tmp.$$"
    local django_secret=""
    local pg_password=""
    local hub_api_key=""

    django_secret="$(generate_hex_secret)"
    pg_password="$(generate_hex_secret)"
    hub_api_key="$(generate_hex_secret)"

    (
        umask 077
        cat > "${tmp_env}" <<EOF
# ATIN Label production environment configuration (auto-generated by deploy.sh)

# --- App & Host ---
ATINLABEL_HOST=${CFG_HOST}
ATINLABEL_PORT=${CFG_PORT}
ATINLABEL_VERSION=${CFG_VERSION}
ATINLABEL_ALLOWED_HOSTS=${CFG_ALLOWED_HOSTS}
ATINLABEL_BASE_URL=${CFG_BASE_URL}
ATINLABEL_DATA_DIR=${CFG_DATA_DIR}

# --- Django & Database ---
DJANGO_SECRET_KEY=${django_secret}
ATINLABEL_POSTGRES_DB=${CFG_PG_DB}
ATINLABEL_POSTGRES_USER=${CFG_PG_USER}
ATINLABEL_POSTGRES_PASSWORD=${pg_password}

# --- Build & Runtime ---
COMPOSE_PARALLEL_LIMIT=1

# --- Backend & Workers ---
ATINLABEL_SERVER_NUMPROCS=2
ATINLABEL_WORKER_MAIN_NUMPROCS=2
ATINLABEL_WORKER_CHUNKS_NUMPROCS=2
CVAT_NUM_PROXIES=1
CVAT_ALLOW_STATIC_CACHE=yes
SMOKESCREEN_OPTS=

# --- AI Engine ---
AI_ENGINE_URL=http://ai-engine:8081
MODEL_HUB_API_KEY=${hub_api_key}
MODEL_HUB_ALLOW_NO_KEY=0
MODEL_HUB_DEVICE=0
MODEL_HUB_MAX_MODELS=3
MODEL_HUB_IDLE_UNLOAD_SECONDS=600
MODEL_HUB_VRAM_FRACTION=0.4
MODEL_HUB_LOG_LEVEL=INFO
MODEL_HUB_PRELOAD_MODELS=
MODEL_HUB_BASE_IMAGE=pytorch/pytorch:2.5.1-cuda12.1-cudnn9-runtime
ULTRALYTICS_VERSION=
INSTALL_ONNX=gpu
NVIDIA_VISIBLE_DEVICES=all
EOF
        chmod 600 "${tmp_env}"
    )
    mv -n -- "${tmp_env}" "${ENV_FILE}"
    chmod 600 "${ENV_FILE}"
    log_ok "Generated ${ENV_FILE} with mode 600 (secrets never printed)"
}

ensure_data_directories() {
    local sub=""
    for sub in \
        data \
        keys \
        logs \
        db \
        redis_inmem \
        redis_ondisk \
        ai_engine/models \
        ai_engine/registry \
        ai_engine/outputs \
        ai_engine/logs \
        backups \
        deploy/releases
    do
        mkdir -p -- "${CFG_DATA_DIR}/${sub}"
    done

    local marker_file="${CFG_DATA_DIR}/.atinlabel-data"
    if [[ ! -f "${marker_file}" ]]; then
        cat > "${marker_file}" <<EOF
project=atinlabel
app_dir=${SCRIPT_DIR}
created_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)
EOF
    fi
}

cmd_list_releases() {
    check_own_project_environment
    check_docker_available
    check_no_foreign_atinlabel_project
    resolve_and_validate_config

    local releases_dir="${CFG_DATA_DIR}/deploy/releases"
    local current_file="${CFG_DATA_DIR}/deploy/current"
    local current_rel=""
    if [[ -f "${current_file}" ]]; then
        current_rel="$(tr -d '[:space:]' < "${current_file}")"
    fi

    if [[ ! -d "${releases_dir}" ]]; then
        log_info "No releases directory found at ${releases_dir}"
        return 0
    fi

    local rel_file=""
    local count=0
    printf '%-2s %-28s %-20s %-10s %-10s %-24s\n' "" "RELEASE_ID" "CREATED_UTC" "STATUS" "DB_CHANGED" "PREV_RELEASE_ID"
    for rel_file in "${releases_dir}"/*.env; do
        [[ -f "${rel_file}" ]] || continue
        count=$((count + 1))
        local rid="" created="" st="" dbc="" prev="" mark=""
        rid="$(read_env_value "${rel_file}" "RELEASE_ID" || basename -- "${rel_file}" .env)"
        created="$(read_env_value "${rel_file}" "CREATED_UTC" || printf '-')"
        st="$(read_env_value "${rel_file}" "STATUS" || printf '-')"
        dbc="$(read_env_value "${rel_file}" "DB_CHANGED" || printf '-')"
        prev="$(read_env_value "${rel_file}" "PREV_RELEASE_ID" || printf '-')"
        [[ "${rid}" == "${current_rel}" ]] && mark="*" || mark=" "
        printf '%-2s %-28s %-20s %-10s %-10s %-24s\n' "${mark}" "${rid}" "${created}" "${st}" "${dbc}" "${prev}"
    done

    if (( count == 0 )); then
        log_info "No recorded releases in ${releases_dir}"
    fi
}

cmd_deploy() {
    run_common_preflights

    local existing_db=0
    if [[ -f "${CFG_DATA_DIR}/db/PG_VERSION" ]] \
        || ( (( ENV_EXISTS )) && [[ -n "$(compose ps -q cvat_db 2>/dev/null || true)" ]] ) \
        || [[ -n "$(docker ps -aq --filter "label=com.docker.compose.project=atinlabel" --filter "label=com.docker.compose.service=cvat_db" 2>/dev/null || true)" ]]; then
        existing_db=1
    fi

    local planned_version="${CFG_VERSION}"
    if (( ! NO_BUILD )); then
        local git_short=""
        git_short="$(git -C "${SCRIPT_DIR}" rev-parse --short HEAD 2>/dev/null || true)"
        planned_version="rel-$(date -u +%Y%m%d-%H%M%S)"
        if [[ -n "${git_short}" ]]; then
            planned_version="${planned_version}-${git_short}"
        fi
    fi

    if (( CHECK_ONLY )); then
        local compose_valid="yes"
        if (( ENV_EXISTS )); then
            ATINLABEL_VERSION="${planned_version}" compose config -q || compose_valid="no"
        else
            ATINLABEL_HOST="${CFG_HOST}" \
            ATINLABEL_PORT="${CFG_PORT}" \
            ATINLABEL_VERSION="${planned_version}" \
            ATINLABEL_ALLOWED_HOSTS="${CFG_ALLOWED_HOSTS}" \
            ATINLABEL_BASE_URL="${CFG_BASE_URL}" \
            ATINLABEL_DATA_DIR="${CFG_DATA_DIR}" \
            ATINLABEL_POSTGRES_DB="${CFG_PG_DB}" \
            ATINLABEL_POSTGRES_USER="${CFG_PG_USER}" \
            compose_check_no_env config -q || compose_valid="no"
        fi
        if [[ "${compose_valid}" != "yes" ]]; then
            report_preflight_fail "docker compose config validation failed"
        else
            log_ok "docker compose config -q validated cleanly"
        fi

        printf '\n=== ATIN Label Deploy Plan (--check) ===\n'
        printf 'Project directory : %s\n' "${SCRIPT_DIR}"
        printf 'Compose project   : atinlabel\n'
        printf 'Host / Port       : %s:%s\n' "${CFG_HOST}" "${CFG_PORT}"
        printf 'Data directory    : %s\n' "${CFG_DATA_DIR}"
        printf 'Env file (.env)   : %s\n' "$( (( ENV_EXISTS )) && printf 'exists (mode %s)' "${ENV_MODE}" || printf 'would be created with mode 600 and random secrets' )"
        printf 'Release tag       : %s\n' "${planned_version}"
        printf 'Build images      : %s\n' "$( (( NO_BUILD )) && printf 'skipped (--no-build)' || printf 'cvat_server, cvat_ui, ai_engine sequentially, limited build container' )"
        printf 'Pre-deploy backup : %s\n' "$( (( existing_db )) && printf 'yes (via ./backup.sh)' || printf 'not needed (fresh DB)' )"
        printf 'Start services    : docker compose up -d --no-build (11 services)\n'
        printf 'No files, images, or containers were modified.\n'

        if (( CHECK_FAILURES > 0 )); then
            die "${CHECK_FAILURES} preflight check(s) failed"
        fi
        exit 0
    fi

    if (( ! ENV_EXISTS )); then
        create_initial_env_file
    elif [[ "${ENV_MODE}" != "600" ]]; then
        chmod 600 "${ENV_FILE}"
        log_ok "Tightened ${ENV_FILE} permissions to mode 600"
    fi

    ensure_data_directories

    local releases_dir="${CFG_DATA_DIR}/deploy/releases"
    local current_file="${CFG_DATA_DIR}/deploy/current"
    local new_version="${planned_version}"
    if (( ! NO_BUILD )) && [[ -e "${releases_dir}/${new_version}.env" ]]; then
        new_version="${new_version}-$$"
    fi

    if (( NO_BUILD )); then
        verify_local_images_exist "${new_version}"
        log_ok "Verified local images exist for tag '${new_version}'"
    fi

    local prev_release_id=""
    if [[ -f "${current_file}" ]]; then
        prev_release_id="$(tr -d '[:space:]' < "${current_file}")"
    elif docker image inspect "atinlabel/server:${CFG_VERSION}" >/dev/null 2>&1; then
        local snap_id="pre-${new_version}"
        local snap_created=""
        snap_created="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        docker tag "atinlabel/server:${CFG_VERSION}" "atinlabel/server:${snap_id}"
        local snap_ui="atinlabel/ui:${CFG_VERSION}"
        local snap_ai="atinlabel/ai-engine:${CFG_VERSION}"
        if docker image inspect "${snap_ui}" >/dev/null 2>&1; then
            docker tag "${snap_ui}" "atinlabel/ui:${snap_id}"
            snap_ui="atinlabel/ui:${snap_id}"
        fi
        if docker image inspect "${snap_ai}" >/dev/null 2>&1; then
            docker tag "${snap_ai}" "atinlabel/ai-engine:${snap_id}"
            snap_ai="atinlabel/ai-engine:${snap_id}"
        fi
        write_release_manifest \
            "${releases_dir}/${snap_id}.env" \
            "${snap_id}" \
            "${snap_created}" \
            "healthy" \
            "" \
            "" \
            "" \
            "" \
            "false" \
            "atinlabel/server:${snap_id}" \
            "${snap_ui}" \
            "${snap_ai}"
        prev_release_id="${snap_id}"
        log_info "Snapshotted existing images into release '${snap_id}' for rollback"
    fi
    if [[ "${prev_release_id}" == "${new_version}" && -f "${releases_dir}/${new_version}.env" ]]; then
        prev_release_id="$(read_env_value "${releases_dir}/${new_version}.env" "PREV_RELEASE_ID" || true)"
    fi

    local prev_migrations_hash=""
    prev_migrations_hash="$(get_migrations_hash || true)"

    ATINLABEL_VERSION="${new_version}" compose config -q
    log_ok "docker compose config validated for version '${new_version}'"

    if (( ! NO_BUILD )); then
        export COMPOSE_PARALLEL_LIMIT=1
        export COMPOSE_BAKE=false
        ensure_builder
        local svc=""
        for svc in cvat_server cvat_ui ai_engine; do
            log_info "Building '${svc}' (tag: ${new_version}, COMPOSE_PARALLEL_LIMIT=1)..."
            ATINLABEL_VERSION="${new_version}" compose_build_service "${svc}"
        done
        docker buildx stop "${BUILDER_NAME}" || log_warn "Could not stop the build container"
        verify_local_images_exist "${new_version}"
        log_ok "Built and verified images for version '${new_version}'"
    fi

    local pre_deploy_backup_dir=""
    if (( existing_db )); then
        if ! check_db_service_ready; then
            log_info "Starting cvat_db to run pre-deploy database backup..."
            compose up -d --no-build cvat_db
            wait_for_db_ready || die "cvat_db failed to become ready before backup"
        fi
        log_info "Running pre-deploy backup via ./backup.sh..."
        local backup_out=""
        backup_out="$("${SCRIPT_DIR}/backup.sh" --label "pre-deploy-${new_version}" --keep 0)"
        printf '%s\n' "${backup_out}"
        pre_deploy_backup_dir="$(printf '%s\n' "${backup_out}" | awk '/^BACKUP_PATH=/{val=substr($0,13)} END{print val}')"
        [[ -n "${pre_deploy_backup_dir}" && -f "${pre_deploy_backup_dir}/database.sql.gz" ]] || die "Pre-deploy backup did not produce database.sql.gz"
    fi

    local created_utc=""
    created_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    local manifest_file="${releases_dir}/${new_version}.env"
    write_release_manifest \
        "${manifest_file}" \
        "${new_version}" \
        "${created_utc}" \
        "deploying" \
        "${prev_release_id}" \
        "${pre_deploy_backup_dir}" \
        "${prev_migrations_hash}" \
        "" \
        "unknown" \
        "atinlabel/server:${new_version}" \
        "atinlabel/ui:${new_version}" \
        "atinlabel/ai-engine:${new_version}"

    update_env_key "${ENV_FILE}" "ATINLABEL_VERSION" "${new_version}"
    printf '%s\n' "${new_version}" > "${current_file}"

    log_info "Starting ATIN Label services..."
    compose up -d --no-build

    wait_for_healthy

    local post_migrations_hash=""
    post_migrations_hash="$(get_migrations_hash || true)"
    local db_changed="false"
    if [[ -n "${prev_migrations_hash}" && -n "${post_migrations_hash}" && "${post_migrations_hash}" != "${prev_migrations_hash}" ]]; then
        db_changed="true"
    fi

    write_release_manifest \
        "${manifest_file}" \
        "${new_version}" \
        "${created_utc}" \
        "healthy" \
        "${prev_release_id}" \
        "${pre_deploy_backup_dir}" \
        "${prev_migrations_hash}" \
        "${post_migrations_hash}" \
        "${db_changed}" \
        "atinlabel/server:${new_version}" \
        "atinlabel/ui:${new_version}" \
        "atinlabel/ai-engine:${new_version}"

    printf '%s deploy %s prev=%s db_changed=%s\n' \
        "${created_utc}" "${new_version}" "${prev_release_id:-none}" "${db_changed}" \
        >> "${CFG_DATA_DIR}/deploy/history"

    local superuser_count="0"
    # shellcheck disable=SC2016
    superuser_count="$(compose exec -T cvat_db sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -t -A -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT count(*) FROM auth_user WHERE is_superuser = true;"' 2>/dev/null | tr -d '[:space:]' || printf '0')"

    printf '\n=== ATIN Label Deployment Complete ===\n'
    printf 'URL             : http://%s:%s\n' "${CFG_HOST}" "${CFG_PORT}"
    printf 'Release         : %s\n' "${new_version}"
    printf 'Data directory  : %s\n' "${CFG_DATA_DIR}"
    if [[ "${superuser_count}" == "0" ]]; then
        printf '\nNo admin user exists yet. Create one with:\n'
        printf '  docker compose -p atinlabel exec cvat_server python3 ~/manage.py createsuperuser\n'
    else
        printf 'Admin accounts  : %s superuser(s) present\n' "${superuser_count}"
    fi
}

resolve_backup_for_target() {
    local releases_dir="$1"
    local current_rel="$2"
    local target_rel="$3"

    local cur_manifest="${releases_dir}/${current_rel}.env"
    local cur_prev=""
    local cur_backup=""
    if [[ -f "${cur_manifest}" ]]; then
        cur_prev="$(read_env_value "${cur_manifest}" "PREV_RELEASE_ID" || true)"
        cur_backup="$(read_env_value "${cur_manifest}" "PRE_DEPLOY_BACKUP_DIR" || true)"
        if [[ "${cur_prev}" == "${target_rel}" && -n "${cur_backup}" ]]; then
            printf '%s' "${cur_backup}"
            return 0
        fi
    fi

    # The newest backup that has the schema of the target loses the least data.
    # Release ids start with their time, so the loop goes from old to new.
    local target_hash=""
    target_hash="$(read_env_value "${releases_dir}/${target_rel}.env" "POST_MIGRATIONS_HASH" || true)"
    local rf=""
    local rprev=""
    local rhash=""
    local rbackup=""
    local found=""
    for rf in "${releases_dir}"/*.env; do
        [[ -f "${rf}" ]] || continue
        rprev="$(read_env_value "${rf}" "PREV_RELEASE_ID" || true)"
        rhash="$(read_env_value "${rf}" "PREV_MIGRATIONS_HASH" || true)"
        rbackup="$(read_env_value "${rf}" "PRE_DEPLOY_BACKUP_DIR" || true)"
        [[ -n "${rbackup}" && -f "${rbackup}/database.sql.gz" ]] || continue
        if [[ "${rprev}" == "${target_rel}" || ( -n "${target_hash}" && "${rhash}" == "${target_hash}" ) ]]; then
            found="${rbackup}"
        fi
    done
    if [[ -n "${found}" ]]; then
        printf '%s' "${found}"
        return 0
    fi

    # Any other backup holds the schema of a different release.
    return 1
}

cmd_rollback() {
    run_common_preflights

    local releases_dir="${CFG_DATA_DIR}/deploy/releases"
    local current_file="${CFG_DATA_DIR}/deploy/current"
    local current_rel="${CFG_VERSION}"
    if [[ -f "${current_file}" ]]; then
        current_rel="$(tr -d '[:space:]' < "${current_file}")"
    fi

    local cur_manifest="${releases_dir}/${current_rel}.env"
    local target_rel="${TARGET_RELEASE_ARG}"
    if [[ -z "${target_rel}" ]]; then
        [[ -f "${cur_manifest}" ]] || die "No release manifest found for '${current_rel}'; pass RELEASE_ID explicitly or check --list-releases"
        target_rel="$(read_env_value "${cur_manifest}" "PREV_RELEASE_ID" || true)"
        [[ -n "${target_rel}" ]] || die "Release '${current_rel}' has no previous release recorded for rollback"
    fi

    local target_manifest="${releases_dir}/${target_rel}.env"
    [[ -f "${target_manifest}" ]] || die "Target release manifest not found: ${target_manifest} (see --list-releases)"

    local target_s_img=""
    local target_u_img=""
    local target_a_img=""
    target_s_img="$(read_env_value "${target_manifest}" "SERVER_IMAGE" || printf 'atinlabel/server:%s' "${target_rel}")"
    target_u_img="$(read_env_value "${target_manifest}" "UI_IMAGE" || printf 'atinlabel/ui:%s' "${target_rel}")"
    target_a_img="$(read_env_value "${target_manifest}" "AI_ENGINE_IMAGE" || printf 'atinlabel/ai-engine:%s' "${target_rel}")"
    verify_manifest_images_exist "${target_s_img}" "${target_u_img}" "${target_a_img}"
    log_ok "Verified local rollback images for '${target_rel}'"

    local need_db_restore=0
    local restore_reason="no migration changes detected"
    if (( RESTORE_DB )); then
        need_db_restore=1
        restore_reason="--restore-db requested"
    else
        local db_changed=""
        local prev_mig_hash=""
        local target_post_mig=""
        local live_mig_hash=""
        if [[ -f "${cur_manifest}" ]]; then
            db_changed="$(read_env_value "${cur_manifest}" "DB_CHANGED" || true)"
            prev_mig_hash="$(read_env_value "${cur_manifest}" "PREV_MIGRATIONS_HASH" || true)"
        fi
        target_post_mig="$(read_env_value "${target_manifest}" "POST_MIGRATIONS_HASH" || true)"
        live_mig_hash="$(get_migrations_hash || true)"

        if [[ "${db_changed}" == "true" ]]; then
            need_db_restore=1
            restore_reason="current release changed database migrations"
        elif [[ -n "${target_post_mig}" && -n "${live_mig_hash}" && "${target_post_mig}" != "${live_mig_hash}" ]]; then
            need_db_restore=1
            restore_reason="live database migrations differ from target release"
        elif [[ -n "${prev_mig_hash}" && -n "${live_mig_hash}" && "${prev_mig_hash}" != "${live_mig_hash}" ]]; then
            need_db_restore=1
            restore_reason="live database migrations differ from pre-deploy snapshot"
        fi
    fi

    local restore_backup_dir=""
    if (( need_db_restore )); then
        restore_backup_dir="$(resolve_backup_for_target "${releases_dir}" "${current_rel}" "${target_rel}" || true)"
        [[ -n "${restore_backup_dir}" && -f "${restore_backup_dir}/database.sql.gz" ]] || die "Database restore required (${restore_reason}), but pre-deploy backup archive was not found"
        gzip -t "${restore_backup_dir}/database.sql.gz" || die "Backup archive is corrupt: ${restore_backup_dir}/database.sql.gz"
        log_ok "Verified pre-deploy backup archive: ${restore_backup_dir}/database.sql.gz"
    fi

    if (( CHECK_ONLY )); then
        printf '\n=== ATIN Label Rollback Plan (--check) ===\n'
        printf 'Current release  : %s\n' "${current_rel}"
        printf 'Target release   : %s\n' "${target_rel}"
        printf 'Target images    : %s, %s, %s\n' "${target_s_img}" "${target_u_img}" "${target_a_img}"
        printf 'Restore database : %s (%s)\n' "$( (( need_db_restore )) && printf 'yes' || printf 'no' )" "${restore_reason}"
        if (( need_db_restore )); then
            printf 'Backup archive   : %s/database.sql.gz\n' "${restore_backup_dir}"
        fi
        printf 'No files, images, or containers were modified.\n'
        if (( CHECK_FAILURES > 0 )); then
            die "${CHECK_FAILURES} preflight check(s) failed"
        fi
        exit 0
    fi

    if (( need_db_restore )); then
        if ! check_db_service_ready; then
            compose up -d --no-build cvat_db
            wait_for_db_ready || die "cvat_db failed to become ready before rollback restore"
        fi

        log_info "Taking safety backup before database restore..."
        local pre_rb_out=""
        pre_rb_out="$("${SCRIPT_DIR}/backup.sh" --label "pre-rollback-${target_rel}" --keep 0)"
        printf '%s\n' "${pre_rb_out}"

        log_info "Stopping ATIN Label backend services for consistent DB restore..."
        compose stop cvat_server cvat_worker_main cvat_worker_annotation cvat_worker_chunks

        log_info "Restoring PostgreSQL database from ${restore_backup_dir}/database.sql.gz..."
        # shellcheck disable=SC2016
        compose exec -T cvat_db sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid();"' >/dev/null || true
        # shellcheck disable=SC2016
        # Tables added by the newer release are not in the backup and would block its DROP statements,
        # so start from an empty schema. One transaction: a failed restore leaves the database unchanged.
        { printf 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;\n'; gzip -dc "${restore_backup_dir}/database.sql.gz"; } \
            | compose exec -T cvat_db sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -q -1 -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null
        log_ok "Database restore complete"
    fi

    update_env_key "${ENV_FILE}" "ATINLABEL_VERSION" "${target_rel}"
    compose up -d --no-build
    wait_for_healthy

    printf '%s\n' "${target_rel}" > "${current_file}"
    printf '%s rollback from=%s to=%s db_restored=%s\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${current_rel}" "${target_rel}" "$( (( need_db_restore )) && printf 'true' || printf 'false' )" \
        >> "${CFG_DATA_DIR}/deploy/history"

    log_ok "Rollback to '${target_rel}' completed successfully (URL: http://${CFG_HOST}:${CFG_PORT})"
}

main() {
    parse_args "$@"
    case "${MODE}" in
        deploy)
            cmd_deploy
            ;;
        rollback)
            cmd_rollback
            ;;
        list)
            cmd_list_releases
            ;;
        *)
            die "Unsupported mode '${MODE}'"
            ;;
    esac
}

main "$@"
