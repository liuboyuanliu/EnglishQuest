"""Acquire or import verified translation models, inspect CUDA and run inference probes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

from language_engine.local_models import (
    HY_MT2,
    MODEL_FILES,
    QWEN_GGUF,
    SAKURA,
    LocalModelError,
    LocalModels,
    inspect_gguf_header,
    model_path,
    runtime_path,
    verify_weight,
)
from language_engine.schema import TranslationContext
from locations import environment, workspace

CUDA_ARCHIVES = {
    "b12774": {
        "llama-b12774-bin-win-cuda-12.4-x64.zip": (
            357985904,
            "7c2f8e99f7ffe244e5cba92e6c2b65f1d04fbabe8d4eb304d3fa200778ccf8f3",
        ),
        "cudart-llama-bin-win-cuda-12.4-x64.zip": (
            391443627,
            "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
        ),
    },
    "b12678": {
        "llama-b12678-bin-win-cuda-12.4-x64.zip": (
            358327057,
            "bb6cda142f1178883af49a8ba7ecb95d5f90ce06d24364a146aa137b6e64069d",
        ),
        "cudart-llama-bin-win-cuda-12.4-x64.zip": (
            391443627,
            "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
        ),
    },
}


def download_weight(root: Path, model_id: str, target: Path) -> dict:
    model = MODEL_FILES[model_id]
    partial = target.with_suffix(target.suffix + ".part")
    log = root / "logs" / "local-models-download.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as output:
        for retry in range(3):
            start = partial.stat().st_size if partial.is_file() else 0
            print(
                f"{datetime.now().astimezone().isoformat()} {model_id} retry={retry} bytes={start} {partial}",
                file=output,
                flush=True,
            )
            run = subprocess.run(
                [
                    "curl.exe",
                    "-q",
                    "--fail",
                    "--location",
                    "--silent",
                    "--show-error",
                    "--proto",
                    "=https",
                    "--proto-redir",
                    "=https",
                    "--connect-timeout",
                    "18",
                    "--max-time",
                    "1800",
                    "--speed-limit",
                    "10240",
                    "--speed-time",
                    "75",
                    "--continue-at",
                    "-",
                    "--output",
                    str(partial),
                    "--write-out",
                    "\nHTTP=%{http_code} bytes=%{size_download} speed=%{speed_download}\n",
                    model.url + "?download=true",
                ],
                env=environment(root),
                check=False,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
            if run.returncode == 0:
                info = verify_weight(partial, model.sha256)
                partial.rename(target)
                return info
            if run.returncode not in (18, 28, 35, 52, 56) or retry == 2:
                raise OSError(f"{model_id} 下载中断（curl {run.returncode}），已保留断点。详见 {log}")
            time.sleep(3 * (retry + 1))
    raise AssertionError("unreachable")


def install_weight(root: Path, model_id: str, source: Path | None = None) -> dict:
    target = model_path(root, model_id)
    model = MODEL_FILES[model_id]
    if target.exists():
        return {"path": str(target), "reused": True, **verify_weight(target, model.accepted_hashes)}
    target.parent.mkdir(parents=True, exist_ok=True)
    if source is None:
        return {"path": str(target), "reused": False, **download_weight(root, model_id, target)}
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        pending = Path(work) / "download.part"
        shutil.copyfile(source, pending)
        info = verify_weight(pending, model.accepted_hashes)
        # On Windows rename is atomic and raises if another installer has published this path.
        pending.rename(target)
    return {"path": str(target), "reused": False, **info}


def inspect_runtime(binary: Path, root: Path) -> dict:
    def run(arg: str) -> str:
        output = subprocess.run(
            [str(binary), arg],
            cwd=binary.parent,
            capture_output=True,
            check=True,
            timeout=15,
            env=environment(root),
        )
        return (output.stdout + output.stderr).decode("utf-8", "replace")

    version, devices = run("--version"), run("--list-devices")
    return {
        "version": version.strip(),
        "devices": devices.strip(),
        "cuda_detected": any(line.lstrip().startswith("CUDA") for line in devices.splitlines()),
    }


def import_runtime(root: Path, source: Path) -> dict:
    target = runtime_path(root)
    if target.parent.exists():
        raise ValueError(f"目标运行时目录已存在：{target.parent}")
    details = inspect_runtime(source / target.name, root)
    if not details["cuda_detected"]:
        raise ValueError("来源运行时未检测到 CUDA 设备。")
    target.parent.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent.parent) as work:
        staged = Path(work) / "runtime"
        staged.mkdir()
        for asset in source.iterdir():
            if asset.is_file() and (asset.suffix.lower() == ".dll" or asset.name in (target.name, "LICENSE")):
                shutil.copyfile(asset, staged / asset.name)
        details = inspect_runtime(staged / target.name, root)
        if not details["cuda_detected"]:
            raise ValueError("复制后的运行时未检测到 CUDA 设备。")
        (staged / "deployment.json").write_text(json.dumps(details, ensure_ascii=False, indent=2), encoding="utf-8")
        staged.rename(target.parent)
    return details


def import_cuda_archives(root: Path, source: Path) -> dict:
    selected_set = None
    for build_tag, archive_map in CUDA_ARCHIVES.items():
        if all((source / name).is_file() for name in archive_map):
            selected_set = (build_tag, archive_map)
            break
    if selected_set is None:
        raise ValueError(f"在 {source} 中未找到成套的官方 llama.cpp CUDA 12.4 压缩包。")
    _, archive_map = selected_set
    verified = []
    for name, (size, digest) in archive_map.items():
        path = source / name
        if path.stat().st_size != size:
            raise ValueError(f"CUDA 文件大小与官方发行记录不符：{path}")
        with path.open("rb") as archive:
            if hashlib.file_digest(archive, "sha256").hexdigest() != digest:
                raise ValueError(f"CUDA 文件 SHA-256 校验失败：{path}")
        verified.append(path)
    runtime_parent = runtime_path(root).parent.parent
    runtime_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=runtime_parent) as work:
        staged = Path(work)
        for filepath in verified:
            with zipfile.ZipFile(filepath) as archive:
                for item in archive.infolist():
                    name = Path(item.filename).name
                    if item.is_dir() or (
                        name.lower() not in {"llama-server.exe", "license"} and not name.lower().endswith(".dll")
                    ):
                        continue
                    target = staged / name
                    if name.lower() == "license" and target.exists():
                        continue
                    with archive.open(item) as inp, target.open("xb") as out:
                        shutil.copyfileobj(inp, out)
        return import_runtime(root, staged)


def ollama_inventory(root: Path) -> list[dict]:
    directory = root / "models" / "ollama"
    result = []
    for manifest in sorted((directory / "manifests" / "registry.ollama.ai" / "library").glob("*/*")):
        with manifest.open(encoding="utf-8") as source:
            metadata = json.load(source)
        entries = [metadata["config"], *metadata["layers"]]
        missing = []
        for entry in entries:
            blob = directory / "blobs" / entry["digest"].replace(":", "-")
            if not blob.is_file() or blob.stat().st_size != entry["size"]:
                missing.append(entry["digest"])
        result.append({"model": f"{manifest.parent.name}:{manifest.name}", "missing_or_short_blobs": missing})
    return result


def write_model_manifest(root: Path) -> dict:
    models_out = {}
    for mid, spec in MODEL_FILES.items():
        p = model_path(root, mid)
        if not p.is_file():
            continue
        info = verify_weight(p, spec.accepted_hashes)
        header = inspect_gguf_header(p)
        repo = spec.repository
        for fname, h, alt_repo in spec.alt_files:
            if info["sha256"].lower() == h.lower() or p.name == fname:
                repo = alt_repo
                break
        models_out[mid] = {
            "id": mid,
            "name": spec.name,
            "role": spec.role,
            "repository": repo,
            "path": str(p),
            "bytes": info["bytes"],
            "sha256": info["sha256"],
            "quantization": spec.quantization,
            "license": spec.license,
            "gguf_metadata": header,
            "verified": True,
            "verified_at": datetime.now().astimezone().isoformat(),
        }
    rt = runtime_path(root)
    rt_info = inspect_runtime(rt, root) if rt.is_file() else {}
    manifest = {
        "schema_version": 1,
        "updated_at": datetime.now().astimezone().isoformat(),
        "runtime": {"path": str(rt), "present": rt.is_file(), **rt_info},
        "models": models_out,
    }
    mpath = root / "models" / "model-manifest.json"
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--download-hy-mt2", action="store_true")
    actions.add_argument("--download", choices=MODEL_FILES)
    actions.add_argument("--import-model", nargs=2, metavar=("MODEL", "GGUF"))
    actions.add_argument("--import-runtime", type=Path, metavar="CUDA_RUNTIME_DIRECTORY")
    actions.add_argument("--import-cuda-archives", type=Path, metavar="CUDA_ARCHIVES_DIRECTORY")
    actions.add_argument("--write-manifest", action="store_true")
    actions.add_argument("--probe", choices=MODEL_FILES)
    parser.add_argument("--probe-language", choices=("en", "ja"))
    args = parser.parse_args()
    root = workspace()
    os.environ.update(environment(root))
    local = LocalModels(root)
    try:
        if args.download_hy_mt2 or args.download:
            result = install_weight(root, args.download or HY_MT2)
        elif args.import_model:
            model_id, path = args.import_model
            if model_id not in MODEL_FILES:
                parser.error("未知模型 ID")
            result = install_weight(root, model_id, Path(path))
        elif args.import_runtime:
            result = import_runtime(root, args.import_runtime.resolve())
        elif args.import_cuda_archives:
            result = import_cuda_archives(root, args.import_cuda_archives.resolve())
        elif args.write_manifest:
            result = write_model_manifest(root)
        elif args.probe:
            weight = verify_weight(model_path(root, args.probe), MODEL_FILES[args.probe].accepted_hashes)
            language = args.probe_language or ("ja" if args.probe == SAKURA else "en")
            text = "雨がやむまで、ここで待とう。" if language == "ja" else "Let's wait here until the rain stops."
            context = TranslationContext(text, language=language)
            if args.probe == QWEN_GGUF:
                started = time.monotonic()
                analysis = local.analyze(context, "在这里等雨停吧。")
                if not analysis:
                    raise LocalModelError("未取得通过结构校验的 Qwen3 分析")
                result = {
                    "source": text,
                    "analysis": analysis,
                    "latency_ms": round((time.monotonic() - started) * 1000),
                    **weight,
                }
            else:
                translation, metrics = local.infer(args.probe, context)
                result = {"source": text, "translation": translation, **weight, **metrics}
        else:
            result = {**local.status(), "ollama": ollama_inventory(root)}
            runtime = runtime_path(root)
            if runtime.is_file():
                result["runtime_probe"] = inspect_runtime(runtime, root)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, LocalModelError, subprocess.SubprocessError) as exc:
        print(f"部署检查失败：{exc}", file=sys.stderr)
        return 1
    finally:
        local.close()


if __name__ == "__main__":
    raise SystemExit(main())
