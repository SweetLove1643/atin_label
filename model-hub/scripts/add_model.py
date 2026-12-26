"""Annotator-friendly 1-command CLI to standardize, copy, register, and deploy a model."""

from __future__ import annotations

import argparse
import json
import re
import shlex
import shutil
import subprocess
import sys
import unicodedata
import urllib.request
import uuid
from pathlib import Path
from typing import Any

_HUB_ROOT = Path(__file__).resolve().parents[1]
if str(_HUB_ROOT) not in sys.path:
    sys.path.insert(0, str(_HUB_ROOT))

from registry.manager import (  # noqa: E402
    KNOWN_WEIGHT_EXTENSIONS,
    MODELS_DIR,
    SUPPORTED_FRAMEWORKS,
    ImgSize,
    normalize_imgsz,
    parse_labels_spec,
)
from scripts.deploy_cvat_model import _is_container_on_network  # noqa: E402
from service.config import (  # noqa: E402
    DEFAULT_CONTAINER_NAME,
    DEFAULT_CVAT_NETWORK,
    DEFAULT_HUB_PORT,
    DEFAULT_NUCLIO_BIN,
    get_env_int,
    get_env_str,
    load_env_file,
)

MODEL_NAME_PATTERN = re.compile(
    r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*_model_[a-z][a-z0-9]*_[a-z][a-z0-9]*(?:_[a-z0-9]+)*$"
)
RECOMMENDED_MAX_NAME_LEN = 55

_HTTP_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _strip_quotes(raw: str) -> str:
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        return text[1:-1].strip()
    return text


def slugify_token(raw: str, *, allow_underscore: bool = True) -> str:
    """Normalize a Vietnamese/Unicode string into a lowercase ASCII identifier token."""
    text = str(raw).replace("đ", "d").replace("Đ", "d")
    normalized = unicodedata.normalize("NFKD", text)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii").lower()
    if allow_underscore:
        return re.sub(r"[^a-z0-9]+", "_", ascii_only).strip("_")
    return re.sub(r"[^a-z0-9]+", "", ascii_only)


def build_standard_model_name(
    project: str,
    arch: str,
    purpose: str,
) -> str:
    """Build `<project>_model_<arch>_<purpose>` and validate it."""
    proj_tok = slugify_token(project, allow_underscore=True)
    arch_tok = slugify_token(arch, allow_underscore=False)
    purp_tok = slugify_token(purpose, allow_underscore=True)

    if not proj_tok or not proj_tok[0].isalpha():
        raise ValueError(f"Project token '{project}' -> '{proj_tok}' must start with a letter a-z")
    if not arch_tok or not arch_tok[0].isalpha():
        raise ValueError(f"Arch token '{arch}' -> '{arch_tok}' must start with a letter a-z")
    if not purp_tok or not purp_tok[0].isalpha():
        raise ValueError(f"Purpose token '{purpose}' -> '{purp_tok}' must start with a letter a-z")

    name = f"{proj_tok}_model_{arch_tok}_{purp_tok}"
    ok, reason = validate_standard_model_name(name)
    if not ok:
        raise ValueError(reason)
    return name


def validate_standard_model_name(name: str) -> tuple[bool, str]:
    """Validate a model name against `<project>_model_<arch>_<purpose>`."""
    if not isinstance(name, str) or not MODEL_NAME_PATTERN.fullmatch(name):
        return (
            False,
            f"Ten model '{name}' chua dung quy chuan "
            "'<ten_du_an>_model_<loai_model>_<chuc_nang>' "
            "(chi dung chu thuong a-z, so 0-9, dau gach duoi '_', khong dau cach/dau '-'). "
            "Vi du: atin_model_yolo26_person_detection hoac kho_model_yolov8seg_box_seg. "
            "Hoac dung --project / --arch / --purpose de tu dong tao ten chuan "
            "(hoac --allow-custom-name neu muon giu ten cu).",
        )
    return True, ""


def infer_framework_from_path(weights_path: Path) -> str:
    """Infer Model Hub framework from weight file extension."""
    ext = weights_path.suffix.lower()
    if ext == ".pt":
        return "ultralytics"
    if ext == ".onnx":
        return "onnx"
    if ext in (".pth", ".ts", ".torchscript"):
        return "pytorch"
    raise ValueError(
        f"Cannot infer framework from extension '{weights_path.suffix}'. "
        f"Pass --framework ({', '.join(SUPPORTED_FRAMEWORKS)}) explicitly."
    )


def format_imgsz_arg(imgsz: ImgSize) -> str:
    """Format normalized imgsz into CLI string ('1280' or '736x1280')."""
    if isinstance(imgsz, list):
        return f"{imgsz[0]}x{imgsz[1]}"
    return str(imgsz)


def copy_or_move_weight(
    src: Path,
    dst: Path,
    *,
    move: bool = False,
    overwrite: bool = False,
) -> tuple[str, bool]:
    """Atomically copy (or move) a weight file into centralized `models/`."""
    src_resolved = src.expanduser().resolve()
    dst_resolved = dst.expanduser().resolve()

    if not src_resolved.is_file():
        raise FileNotFoundError(f"Weight file not found: {src_resolved}")
    if src_resolved.suffix.lower() not in KNOWN_WEIGHT_EXTENSIONS:
        raise ValueError(
            f"Unsupported weight extension '{src_resolved.suffix}'. "
            f"Supported: {', '.join(KNOWN_WEIGHT_EXTENSIONS)}"
        )

    if src_resolved == dst_resolved:
        return "in_place", True

    existed_before = dst_resolved.exists()
    if existed_before and not overwrite:
        raise FileExistsError(
            f"Destination weight already exists: {dst_resolved}. "
            "Pass --overwrite to replace it or choose another --purpose."
        )

    dst_resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst_resolved.with_name(f".{dst_resolved.name}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copy2(src_resolved, tmp_path)
        tmp_path.replace(dst_resolved)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    if move:
        src_resolved.unlink()
        return "moved", existed_before
    return "copied", existed_before


def _resolve_execution_mode(mode: str, container_name: str, network: str) -> str:
    if mode in ("docker", "local"):
        return mode
    if _is_container_on_network(container_name, network):
        return "docker"
    return "local"


def _check_docker_ready(container_name: str) -> tuple[bool, str]:
    """Verify container /app/registry bind mount & Python imports before touching weights."""
    cmd = [
        "docker",
        "exec",
        "-w",
        "/app",
        "-e",
        "PYTHONPATH=/app",
        container_name,
        "python",
        "-c",
        "import registry.manager, scripts.register_model; assert registry.manager.MODELS_DIR.is_dir(), 'missing /app/models'",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
    except Exception as exc:
        return False, str(exc)
    if proc.returncode == 0:
        return True, ""
    detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
    return False, detail


def _reload_hub_cache(model_name: str) -> tuple[bool, str]:
    port = get_env_int("MODEL_HUB_PORT", DEFAULT_HUB_PORT)
    api_key = get_env_str("MODEL_HUB_API_KEY", "")
    url = f"http://127.0.0.1:{port}/v1/models/reload"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    req = urllib.request.Request(
        url,
        data=json.dumps({"model": model_name}).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with _HTTP_OPENER.open(req, timeout=5) as resp:
            return True, f"HTTP {resp.status}"
    except Exception as exc:
        return False, str(exc)


def _strip_surrogates(text: str) -> tuple[str, bool]:
    """Strip surrogateescape bytes (0xDC80..0xDCFF) and report whether any existed."""
    has_bad = any(0xDC80 <= ord(ch) <= 0xDCFF for ch in text)
    if not has_bad:
        return text, False
    return "".join(ch for ch in text if not (0xDC80 <= ord(ch) <= 0xDCFF)), True


def _configure_interactive_stdin() -> None:
    """Make interactive input resilient to broken UTF-8 bytes (e.g. Telex + Backspace over SSH)."""
    reconfigure = getattr(sys.stdin, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(errors="surrogateescape")
        except Exception:
            pass
    try:
        if sys.stdin.isatty():
            import readline  # noqa: F401
    except Exception:
        pass


def _prompt(label: str, default: str | None = None, *, required: bool = False) -> str:
    cur_default = default
    while True:
        suffix = f" [{cur_default}]" if cur_default is not None and cur_default != "" else ""
        try:
            raw = input(f"{label}{suffix}: ")
        except UnicodeDecodeError:
            print(
                "  -> [WARN] Phat hien ky tu UTF-8 bi loi (thuong do go Telex/UniKey + Backspace qua SSH). "
                "Vui long tat bo go tieng Viet roi nhap lai."
            )
            continue

        cleaned_raw, has_bad = _strip_surrogates(raw)
        val = cleaned_raw.strip()
        if has_bad:
            if val:
                print(
                    "  -> [WARN] Phat hien byte UTF-8 loi (thuong do UniKey/EVKey Telex + Backspace qua SSH). "
                    f"Nhan Enter de dung '{val}' hoac nhap lai (nen tat bo go tieng Viet)."
                )
                cur_default = val
                continue
            print("  -> [WARN] Phat hien ky tu UTF-8 loi. Vui long tat bo go tieng Viet roi nhap lai.")
            continue

        if not val and cur_default is not None:
            val = cur_default
        if val or not required:
            return val
        print("  -> Truong nay bat buoc, vui long nhap gia tri.")


def _prompt_interactive(args: argparse.Namespace) -> argparse.Namespace:
    _configure_interactive_stdin()
    print("\n=== THEM MODEL MOI VAO CVAT MODEL HUB (CHE DO TUONG TAC) ===")
    step = 1

    if not args.weights:
        while True:
            raw_w = _strip_quotes(
                _prompt(f"{step}. Duong dan file weight (.pt / .onnx / .pth)", required=True)
            )
            if Path(raw_w).expanduser().resolve().is_file():
                args.weights = raw_w
                break
            print(f"  -> Khong tim thay file: {raw_w}")
        step += 1

    if not args.name and not (args.project and args.arch and args.purpose):
        print("\nQuy chuan dat ten: <ten_du_an>_model_<loai_model>_<chuc_nang>")
        print("Vi du: atin_model_yolo26_person_detection")
        while True:
            proj = _prompt(f"{step}. Ten du an (project)", default=args.project, required=True)
            arch = _prompt(
                f"{step + 1}. Loai model (arch, vd yolo26, yolov8seg, onnx, rtdetr)",
                default=args.arch,
                required=True,
            )
            purp = _prompt(
                f"{step + 2}. Chuc nang (purpose, vd person_detection, car_seg)",
                default=args.purpose,
                required=True,
            )
            try:
                preview_name = build_standard_model_name(proj, arch, purp)
            except ValueError as exc:
                print(f"  -> Loi dat ten: {exc}")
                continue
            args.project = proj
            args.arch = arch
            args.purpose = purp
            print(f"  -> Ten model chuan: {preview_name}")
            break
        step += 3

    if args.imgsz is None:
        while True:
            raw_sz = _prompt(
                f"{step}. Kich thuoc anh predict (--imgsz, vd 640, 1280, 736x1280)",
                default="640",
            )
            try:
                args.imgsz = normalize_imgsz(raw_sz)
                break
            except ValueError as exc:
                print(f"  -> {exc}")
        step += 1

    if args.conf is None:
        while True:
            raw_conf = _prompt(f"{step}. Nguong confidence mac dinh (--conf)", default="0.35")
            try:
                conf_val = float(raw_conf)
            except ValueError:
                conf_val = -1.0
            if 0.0 <= conf_val <= 1.0:
                args.conf = conf_val
                break
            print("  -> Nguong conf phai la so trong khoang [0.0, 1.0] (vd 0.35).")
        step += 1

    if args.device is None:
        raw_dev = _prompt(f"{step}. Device mac dinh (0 cho GPU, cpu cho CPU)", default="0")
        args.device = raw_dev or None
        step += 1

    ext = Path(_strip_quotes(args.weights)).suffix.lower()
    if ext in (".onnx", ".pth", ".ts", ".torchscript") and not args.labels:
        raw_labels = _prompt(
            f"{step}. Danh sach nhan (cach nhau dau phay, vd person,car) hoac file .txt/.json",
            default="",
        )
        args.labels = _strip_quotes(raw_labels) or None
        step += 1

    if not args.display_name:
        args.display_name = _prompt(f"{step}. Ten hien thi tren CVAT (Enter de dung ten model)", default="") or None
        step += 1

    if not args.move:
        move_ans = _prompt(f"{step}. Di chuyen file weight thay vi copy? (y/N)", default="n").lower()
        if move_ans in ("y", "yes"):
            args.move = True

    return args


def _resolve_model_name(args: argparse.Namespace, src_path: Path) -> str:
    if args.project or args.arch or args.purpose:
        if not (args.project and args.arch and args.purpose):
            raise ValueError(
                "Khi dung che do tu dong tao ten, can nhap du ca 3 tham so: "
                "--project, --arch, --purpose"
            )
        if args.name:
            raise ValueError("Chi chon --name HOAC bo ba --project/--arch/--purpose, khong truyen ca hai.")
        return build_standard_model_name(args.project, args.arch, args.purpose)

    candidate = args.name or src_path.stem
    if not args.allow_custom_name:
        ok, reason = validate_standard_model_name(candidate)
        if not ok:
            raise ValueError(reason)
    return candidate


def _prepare_inline_labels(raw_labels: str | None) -> str | None:
    if not raw_labels:
        return None
    parsed = parse_labels_spec(raw_labels)
    return json.dumps(parsed, ensure_ascii=False)


def _prepare_inline_loader_config(raw_cfg: str | None) -> str | None:
    if not raw_cfg:
        return None
    path = Path(raw_cfg)
    content = path.read_text(encoding="utf-8") if path.is_file() else raw_cfg
    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        raise ValueError("--loader-config must be a JSON object")
    return json.dumps(parsed, ensure_ascii=False)


def run_add_model(
    args: argparse.Namespace,
    *,
    models_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Execute standard naming, weight transfer, registration, reload, and CVAT deploy."""
    load_env_file()

    if not args.weights:
        raise ValueError("Missing --weights path (or run with -i for interactive mode)")
    if args.conf is not None and not (0.0 <= args.conf <= 1.0):
        raise ValueError(f"--conf must be in [0.0, 1.0], got {args.conf}")
    if args.iou is not None and not (0.0 <= args.iou <= 1.0):
        raise ValueError(f"--iou must be in [0.0, 1.0], got {args.iou}")

    src_path = Path(_strip_quotes(args.weights)).expanduser().resolve()
    if not src_path.is_file():
        raise FileNotFoundError(f"Weight file not found: {src_path}")

    model_name = _resolve_model_name(args, src_path)
    if len(model_name) > RECOMMENDED_MAX_NAME_LEN:
        print(
            f"[WARN] Ten model dai {len(model_name)} ky tu (> {RECOMMENDED_MAX_NAME_LEN}); "
            "nen dat ngan gon hon de hien thi dep tren UI CVAT."
        )

    framework = (
        infer_framework_from_path(src_path)
        if args.framework == "auto"
        else str(args.framework)
    )

    resolved_models_dir = Path(models_dir).resolve() if models_dir is not None else MODELS_DIR.resolve()
    dst_path = resolved_models_dir / f"{model_name}{src_path.suffix.lower()}"

    inline_labels = _prepare_inline_labels(args.labels)
    inline_loader_cfg = _prepare_inline_loader_config(args.loader_config)

    container_name = args.container_name or get_env_str(
        "MODEL_HUB_CONTAINER_NAME", DEFAULT_CONTAINER_NAME
    )
    network = get_env_str("CVAT_NETWORK", DEFAULT_CVAT_NETWORK)
    exec_mode = _resolve_execution_mode(args.mode, container_name, network)

    register_flags: list[str] = [
        "--name",
        model_name,
        "--weights",
        dst_path.name,
        "--framework",
        framework,
        "--task",
        args.task,
    ]
    if args.display_name:
        register_flags.extend(["--display-name", args.display_name])
    if args.description:
        register_flags.extend(["--description", args.description])
    if inline_labels is not None:
        register_flags.extend(["--labels", inline_labels])
    if args.conf is not None:
        register_flags.extend(["--conf", str(args.conf)])
    if args.iou is not None:
        register_flags.extend(["--iou", str(args.iou)])
    if args.imgsz is not None:
        register_flags.extend(["--imgsz", format_imgsz_arg(args.imgsz)])
    if args.device is not None:
        register_flags.extend(["--device", str(args.device)])
    if args.preset:
        register_flags.extend(["--preset", args.preset])
    if args.plugin:
        register_flags.extend(["--plugin", args.plugin])
    if inline_loader_cfg is not None:
        register_flags.extend(["--loader-config", inline_loader_cfg])
    if args.overwrite:
        register_flags.append("--overwrite")
    if args.skip_inspect:
        register_flags.append("--skip-inspect")

    if exec_mode == "docker":
        register_cmd = [
            "docker",
            "exec",
            "-w",
            "/app",
            "-e",
            "PYTHONPATH=/app",
            container_name,
            "python",
            "-m",
            "scripts.register_model",
            *register_flags,
        ]
    else:
        register_cmd = [
            sys.executable,
            "-m",
            "scripts.register_model",
            *register_flags,
        ]

    deploy_cmd = [
        sys.executable,
        "-m",
        "scripts.deploy_cvat_model",
        "--model",
        model_name,
        "--output-type",
        args.output_type,
    ]
    if args.container_name:
        deploy_cmd.extend(["--container-name", args.container_name])

    if args.dry_run:
        print("[DRY-RUN] Chuan bi them model:")
        print(f"  Model name  : {model_name}")
        print(f"  Framework   : {framework}")
        print(f"  Source      : {src_path}")
        print(f"  Destination : {dst_path} ({'move' if args.move else 'copy'})")
        print(f"  Mode        : {exec_mode}")
        print("$ " + shlex.join(register_cmd))
        if not args.no_deploy:
            print("$ " + shlex.join(deploy_cmd))
        return {
            "dry_run": True,
            "name": model_name,
            "framework": framework,
            "destination": str(dst_path),
            "register_cmd": register_cmd,
            "deploy_cmd": None if args.no_deploy else deploy_cmd,
        }

    if exec_mode == "docker":
        ready, detail = _check_docker_ready(container_name)
        if not ready:
            print(
                f"\n[ERROR] Container '{container_name}' chua san sang de register model (file weight goc chua bi di chuyen):\n"
                f"  {detail}\n\n"
                "Nguyen nhan thuong gap: thu muc registry/ tren host bi xoa/tao lai trong luc container dang chay "
                "khien Docker bind-mount bi lech inode.\n"
                "Cach sua nhanh (chay 1 lan):\n"
                f"  cd {_HUB_ROOT}\n"
                f"  docker exec {container_name} ls -la /app/registry\n"
                "  docker compose up -d --force-recreate"
            )
            raise SystemExit(1)

    action, existed_before = copy_or_move_weight(
        src_path,
        dst_path,
        move=args.move,
        overwrite=args.overwrite,
    )
    print(f"[{action.upper()}] {src_path} -> {dst_path}")

    print("$ " + shlex.join(register_cmd))
    reg_proc = subprocess.run(register_cmd, cwd=str(_HUB_ROOT), check=False)
    if reg_proc.returncode != 0:
        if action == "copied" and not existed_before and dst_path.is_file():
            dst_path.unlink(missing_ok=True)
            print(f"[ROLLBACK] Da xoa file copy {dst_path} vi buoc register_model that bai.")
        elif action == "moved":
            print(
                f"[WARN] register_model that bai; file da duoc di chuyen toi {dst_path} (giu nguyen de tranh mat file)."
            )
        raise SystemExit(reg_proc.returncode)

    reloaded_status = "skipped"
    if args.overwrite and not args.no_reload:
        ok_reload, msg_reload = _reload_hub_cache(model_name)
        reloaded_status = f"ok ({msg_reload})" if ok_reload else f"warn ({msg_reload})"
        if not ok_reload:
            print(
                f"[WARN] Chua goi duoc reload cache API ({msg_reload}). "
                "Neu server dang chay, chay thu cong POST /v1/models/reload."
            )

    deploy_status = "skipped (--no-deploy)"
    if not args.no_deploy:
        nuctl_bin = get_env_str("NUCLIO_BIN", DEFAULT_NUCLIO_BIN)
        if shutil.which(nuctl_bin) is None:
            deploy_status = f"pending ('{nuctl_bin}' not found on PATH)"
            print(
                f"\n[NOTICE] Da copy & dang ky model thanh cong, nhung khong tim thay '{nuctl_bin}' tren may nay.\n"
                f"Tren server CVAT, chay lenh sau de dua len giao dien:\n"
                f"  python3 {_HUB_ROOT / 'scripts' / 'deploy_cvat_model.py'} --model {model_name}"
            )
        else:
            print("$ " + shlex.join(deploy_cmd))
            dep_proc = subprocess.run(deploy_cmd, cwd=str(_HUB_ROOT), check=False)
            if dep_proc.returncode != 0:
                raise SystemExit(dep_proc.returncode)
            deploy_status = "deployed"

    print("\n===== ADD MODEL SUMMARY =====")
    print(f"Model Name  : {model_name}")
    print(f"File        : {dst_path}")
    print(f"Framework   : {framework} (mode={exec_mode})")
    if args.imgsz is not None:
        print(f"imgsz       : {args.imgsz}")
    if args.conf is not None:
        print(f"conf        : {args.conf}")
    if args.device is not None:
        print(f"device      : {args.device}")
    if args.overwrite:
        print(f"CacheReload : {reloaded_status}")
    print(f"CVAT Deploy : {deploy_status}")
    print("Next Step   : F5 lai trinh duyet Web CVAT de su dung model trong AI Tools / Automatic annotation.")

    return {
        "dry_run": False,
        "name": model_name,
        "framework": framework,
        "destination": str(dst_path),
        "action": action,
        "deploy_status": deploy_status,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Copy/move weight into models/, standardize name, register, and deploy to CVAT"
    )
    parser.add_argument("--weights", default=None, help="Path to source weight file (.pt, .onnx, .pth)")
    parser.add_argument("--project", default=None, help="Project token (e.g. atin, kho, giaothong)")
    parser.add_argument("--arch", default=None, help="Model arch token (e.g. yolo26, yolov8seg, onnx, rtdetr)")
    parser.add_argument("--purpose", default=None, help="Purpose token (e.g. person_detection, box_seg)")
    parser.add_argument("--name", default=None, help="Explicit model name (must match standard unless --allow-custom-name)")
    parser.add_argument("--allow-custom-name", action="store_true", help="Allow legacy/custom names outside standard")
    parser.add_argument("--display-name", default=None, help="Human-friendly display name in CVAT UI")
    parser.add_argument("--description", default=None)

    parser.add_argument("--framework", default="auto", choices=["auto", *SUPPORTED_FRAMEWORKS])
    parser.add_argument("--task", default="auto", help="auto, detection, segmentation, pose, classification")
    parser.add_argument("--labels", default=None, help="Comma-separated labels or .json/.txt path")
    parser.add_argument(
        "--imgsz",
        type=normalize_imgsz,
        default=None,
        help="Default predict image size: int (e.g. 640, 1280) or HxW / H,W (e.g. 736x1280)",
    )
    parser.add_argument("--conf", type=float, default=None, help="Default confidence threshold")
    parser.add_argument("--iou", type=float, default=None, help="Default IoU threshold")
    parser.add_argument("--device", default=None, help="Default device (e.g. 0 or cpu)")
    parser.add_argument("--preset", default=None, help="ONNX/PyTorch preset (e.g. yolo_e2e, torchvision_det, custom)")
    parser.add_argument("--plugin", default=None, help="Custom plugin dotted module path")
    parser.add_argument("--loader-config", default=None, help="JSON string or path to JSON loader config")
    parser.add_argument("--skip-inspect", action="store_true", help="Skip inspecting weights during registration")

    parser.add_argument("--move", action="store_true", help="Move weight file instead of copying")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing weight & metadata")
    parser.add_argument("--mode", default="auto", choices=["auto", "docker", "local"])
    parser.add_argument("--container-name", default=None, help="Model Hub Docker container name")
    parser.add_argument("--output-type", default="auto", choices=["auto", "rectangle", "polygon"])
    parser.add_argument("--no-deploy", action="store_true", help="Only copy & register, skip Nuclio deploy")
    parser.add_argument("--no-reload", action="store_true", help="Skip /v1/models/reload call on --overwrite")
    parser.add_argument("--dry-run", action="store_true", help="Preview resolved name and commands without changing files")
    parser.add_argument("-i", "--interactive", action="store_true", help="Interactive prompt wizard in Vietnamese")
    return parser


def main() -> None:
    load_env_file()
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.interactive:
            args = _prompt_interactive(args)
        run_add_model(args)
    except (KeyboardInterrupt, EOFError):
        print("\nDa huy thao tac.")
        raise SystemExit(130)
    except (ValueError, FileNotFoundError, FileExistsError) as exc:
        print(f"[ERROR] {exc}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
