"""Owner 1-command CLI to undeploy and remove a model safely from CVAT & Model Hub."""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

_HUB_ROOT = Path(__file__).resolve().parents[1]
if str(_HUB_ROOT) not in sys.path:
    sys.path.insert(0, str(_HUB_ROOT))

from adapters.cvat.nuclio_generator import slugify_nuclio_name  # noqa: E402
from registry.manager import (  # noqa: E402
    MODELS_DIR,
    REGISTRY_FILE,
    get_model,
    list_models,
    unregister_model,
)
from service.config import (  # noqa: E402
    DEFAULT_HUB_PORT,
    DEFAULT_NUCLIO_BIN,
    get_env_int,
    get_env_str,
    load_env_file,
)

DEFAULT_NUCLIO_ROOT = _HUB_ROOT / "adapters" / "cvat" / "nuclio_functions"
_HTTP_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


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


def _delete_nuclio_function(nuctl_bin: str, slug: str, namespace: str) -> str:
    if shutil.which(nuctl_bin) is None:
        return f"skipped ('{nuctl_bin}' not found on PATH)"

    namespaces = ["nuclio", "cvat"] if namespace == "auto" else [namespace]
    last_rc = 1
    for ns in namespaces:
        cmd = [
            nuctl_bin,
            "delete",
            "function",
            slug,
            "--namespace",
            ns,
            "--platform",
            "local",
        ]
        print("$ " + shlex.join(cmd))
        proc = subprocess.run(cmd, cwd=str(_HUB_ROOT), capture_output=True, text=True, check=False)
        last_rc = proc.returncode
        if last_rc == 0:
            return f"deleted (namespace={ns})"

    print(
        f"[WARN] nuctl delete function '{slug}' exited with {last_rc} "
        f"(co the function chua duoc deploy hoac da xoa truoc do)."
    )
    return f"not found / exit {last_rc}"


def _delete_proxy_image(image_name: str) -> str:
    if shutil.which("docker") is None:
        return "skipped ('docker' not found on PATH)"
    cmd = ["docker", "rmi", image_name]
    print("$ " + shlex.join(cmd))
    proc = subprocess.run(cmd, cwd=str(_HUB_ROOT), capture_output=True, text=True, check=False)
    if proc.returncode == 0:
        return f"removed ({image_name})"
    return f"not found / skipped ({image_name})"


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


def _safe_input(prompt: str) -> str:
    cur_default: str | None = None
    while True:
        effective_prompt = (
            f"{prompt} [Enter = '{cur_default}']: " if cur_default is not None else prompt
        )
        try:
            raw = input(effective_prompt)
        except UnicodeDecodeError:
            print(
                "  -> [WARN] Phat hien ky tu UTF-8 bi loi (thuong do UniKey/EVKey Telex + Backspace qua SSH). "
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
            return cur_default
        return val


def _prompt_interactive(
    args: argparse.Namespace,
    *,
    registry_file: Path | str | None = None,
) -> argparse.Namespace:
    _configure_interactive_stdin()
    models = list_models(registry_file=registry_file)
    if not models:
        raise SystemExit("Khong co model nao dang ky trong registry/models.json.")

    print("\n=== DANH SACH MODEL HIEN CO ===")
    for idx, m in enumerate(models, start=1):
        print(
            f"  [{idx}] {m['name']}  ({m['framework']}/{m['task']}, weights={m['weights']})"
        )

    if not args.model:
        while True:
            choice = _safe_input("\nChon so thu tu hoac nhap ten model muon xoa: ")
            if choice.isdigit():
                idx = int(choice)
                if 1 <= idx <= len(models):
                    args.model = models[idx - 1]["name"]
                    break
            elif any(m["name"] == choice for m in models):
                args.model = choice
                break
            print("  -> Lua chon khong hop le, vui long thu lai.")
    elif not any(m["name"] == args.model for m in models):
        raise SystemExit(f"[ERROR] Model '{args.model}' khong co trong registry/models.json.")

    print(f"\nDa chon model: {args.model}")
    if not args.keep_registry:
        only_ui = _safe_input(
            "Chi go khoi CVAT UI (giu lai trong registry/models.json)? [y/N]: "
        ).lower()
        if only_ui in ("y", "yes"):
            args.keep_registry = True

    if not args.keep_registry and not args.delete_weights:
        del_w = _safe_input(
            "Co XOA VINH VIEN file weight (.pt/.onnx/.pth) trong models/ khong? [y/N]: "
        ).lower()
        if del_w in ("y", "yes"):
            confirm = _safe_input(
                f"Nhap lai ten model '{args.model}' de xac nhan xoa file weight: "
            )
            if confirm != args.model:
                raise SystemExit("Ten xac nhan khong khop; da huy thao tac.")
            args.delete_weights = True
            args.yes = True

    if not args.yes:
        ok = _safe_input(f"Xac nhan thuc hien go/xoa '{args.model}'? [y/N]: ").lower()
        if ok not in ("y", "yes"):
            raise SystemExit("Da huy thao tac.")
        args.yes = True

    return args


def run_remove_model(
    args: argparse.Namespace,
    *,
    registry_file: Path | str | None = None,
    models_dir: Path | str | None = None,
    nuclio_root: Path | str | None = None,
) -> dict[str, Any]:
    """Safely undeploy Nuclio stub, remove proxy image, reload cache, and unregister model."""
    load_env_file()

    if not args.model:
        raise ValueError("Missing --model <name> (or run with -i for interactive mode)")

    if args.delete_weights and not args.keep_registry and not args.yes and not args.dry_run:
        raise SystemExit(
            "Refusing to delete weights without --yes confirmation. "
            "Omit --delete-weights to remove metadata & CVAT function only."
        )

    model_name = str(args.model).strip()
    resolved_registry = (
        registry_file if registry_file is not None else getattr(args, "registry_file", None)
    )
    reg_target = Path(resolved_registry) if resolved_registry is not None else REGISTRY_FILE
    models_target = Path(models_dir) if models_dir is not None else MODELS_DIR
    bundle_root = Path(nuclio_root) if nuclio_root is not None else DEFAULT_NUCLIO_ROOT

    record = get_model(model_name, registry_file=reg_target)
    slug = slugify_nuclio_name(model_name)
    image_name = f"cvat.modelhub.{slug}:latest"
    bundle_dir = bundle_root / slug
    weights_path = (models_target / str(record.get("weights", ""))).resolve()
    nuctl_bin = args.nuctl or get_env_str("NUCLIO_BIN", DEFAULT_NUCLIO_BIN)

    if args.dry_run:
        print("[DRY-RUN] Chuan bi go/xoa model:")
        print(f"  Model         : {model_name}")
        print(f"  Nuclio slug   : {slug} (namespace={args.namespace})")
        print(f"  Proxy image   : {image_name} ({'keep' if args.keep_image else 'remove'})")
        print(f"  Bundle dir    : {bundle_dir} ({'keep' if args.keep_files else 'remove'})")
        print(f"  Registry      : {'keep' if args.keep_registry else 'remove'}")
        print(
            f"  Weight file   : {weights_path} "
            f"({'DELETE' if (args.delete_weights and not args.keep_registry) else 'keep'})"
        )
        return {
            "dry_run": True,
            "model": model_name,
            "slug": slug,
            "image_name": image_name,
            "delete_weights": bool(args.delete_weights and not args.keep_registry),
        }

    nuclio_status = _delete_nuclio_function(nuctl_bin, slug, args.namespace)
    image_status = "kept (--keep-image)" if args.keep_image else _delete_proxy_image(image_name)

    if args.keep_files:
        bundle_status = "kept (--keep-files)"
    elif bundle_dir.exists():
        shutil.rmtree(bundle_dir)
        bundle_status = f"removed ({bundle_dir})"
    else:
        bundle_status = "not found"

    if args.keep_registry:
        registry_status = "kept (--keep-registry)"
        weights_status = f"kept ({weights_path})"
    else:
        unregister_model(
            model_name,
            delete_weights=bool(args.delete_weights),
            registry_file=reg_target,
            models_dir=models_target,
        )
        registry_status = "removed"
        weights_status = (
            f"DELETED ({weights_path})"
            if args.delete_weights
            else f"kept ({weights_path})"
        )

    ok_reload, msg_reload = _reload_hub_cache(model_name)
    cache_status = f"unloaded ({msg_reload})" if ok_reload else f"skipped ({msg_reload})"

    print("\n===== REMOVE MODEL SUMMARY =====")
    print(f"Model       : {model_name}")
    print(f"Nuclio      : {nuclio_status}")
    print(f"Proxy Image : {image_status}")
    print(f"Bundle Dir  : {bundle_status}")
    print(f"GPU Cache   : {cache_status}")
    print(f"Registry    : {registry_status}")
    print(f"Weight File : {weights_status}")
    print("Next Step   : F5 lai trinh duyet Web CVAT de cap nhat danh sach AI Models.")

    return {
        "dry_run": False,
        "model": model_name,
        "slug": slug,
        "nuclio_status": nuclio_status,
        "image_status": image_status,
        "bundle_status": bundle_status,
        "cache_status": cache_status,
        "registry_status": registry_status,
        "weights_status": weights_status,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Safely undeploy and remove a model from CVAT & Model Hub"
    )
    parser.add_argument("--model", default=None, help="Registered model name to remove")
    parser.add_argument(
        "--delete-weights",
        action="store_true",
        help="Also delete the weight file inside models/ (requires --yes)",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Confirm non-interactive deletion (required with --delete-weights)",
    )
    parser.add_argument("--keep-image", action="store_true", help="Keep Docker proxy image")
    parser.add_argument("--keep-files", action="store_true", help="Keep generated Nuclio bundle dir")
    parser.add_argument(
        "--keep-registry",
        action="store_true",
        help="Only undeploy from CVAT UI; keep registry entry and weights",
    )
    parser.add_argument(
        "--namespace",
        default="auto",
        help="Nuclio namespace (default auto: tries 'nuclio' then 'cvat')",
    )
    parser.add_argument("--nuctl", default=None, help="Path to nuctl binary")
    parser.add_argument(
        "--registry-file",
        default=None,
        help="Path to registry JSON file (default: registry/models.json)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview actions without deleting anything")
    parser.add_argument("-i", "--interactive", action="store_true", help="Interactive deletion wizard")
    return parser


def main() -> None:
    load_env_file()
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.interactive:
            args = _prompt_interactive(args, registry_file=args.registry_file)
        run_remove_model(args, registry_file=args.registry_file)
    except (KeyboardInterrupt, EOFError):
        print("\nDa huy thao tac.")
        raise SystemExit(130)
    except (KeyError, ValueError) as exc:
        print(f"[ERROR] {exc}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
