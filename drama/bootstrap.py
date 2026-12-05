"""Fetch checksum-verified assets and the pinned, patched speech.cpp source."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".runtime" / "drama"
PINS = json.loads(Path(__file__).with_name("pins.json").read_text(encoding="utf-8"))


def sha256(path):
    digest = hashlib.sha256()
    size = Path(path).stat().st_size
    processed, reported = 0, time.monotonic()
    print(f"Verifying SHA-256: {Path(path).name} ({size / 1e9:.2f} GB)", flush=True)
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(block)
            processed += len(block)
            if time.monotonic() - reported >= 5:
                print(f"  Verified {processed / 1e9:.2f}/{size / 1e9:.2f} GB", flush=True)
                reported = time.monotonic()
    return digest.hexdigest()


def identity(path, asset):
    stat = path.stat()
    return {
        "revision": PINS["pack_revision"],
        "sha256": asset["sha256"],
        "bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "ctime_ns": stat.st_ctime_ns,
        "inode": stat.st_ino,
    }


def receipt_path(path):
    return path.with_name(path.name + ".verified.json")


def remember(path, asset):
    receipt = receipt_path(path)
    pending = receipt.with_suffix(".tmp")
    pending.write_text(json.dumps(identity(path, asset)), encoding="utf-8")
    pending.replace(receipt)


def verify_existing(path, asset, force=False):
    before = identity(path, asset)
    if before["bytes"] != asset["bytes"]:
        raise RuntimeError(f"Size mismatch: {path}. Move this file aside and rerun.")
    if not force:
        try:
            if json.loads(receipt_path(path).read_text(encoding="utf-8")) == before:
                print(f"Reusing verified asset: {path.name}", flush=True)
                return
        except (OSError, ValueError):
            pass
    if sha256(path) != asset["sha256"] or identity(path, asset) != before:
        raise RuntimeError(
            f"Checksum mismatch or file changed: {path}. Move this file aside and rerun."
        )
    remember(path, asset)


def run(*args, cwd=None):
    subprocess.run(list(args), cwd=cwd, check=True)


def transfer(url, partial, parallel=False):
    control = partial.with_name(partial.name + ".aria2")
    if parallel and shutil.which("aria2c"):
        connections = int(os.environ.get("DRAMA_DOWNLOAD_CONNECTIONS", "8"))
        if not 1 <= connections <= 16:
            raise ValueError("DRAMA_DOWNLOAD_CONNECTIONS must be between 1 and 16.")
        print(
            f"Parallel download: up to {connections} connections; existing progress is preserved.",
            flush=True,
        )
        run(
            "aria2c",
            "--no-conf",
            "--continue=true",
            "--always-resume=true",
            "--auto-file-renaming=false",
            "--allow-overwrite=false",
            "--file-allocation=none",
            f"--split={connections}",
            f"--max-connection-per-server={connections}",
            "--min-split-size=16M",
            "--max-tries=5",
            "--retry-wait=2",
            "--connect-timeout=20",
            "--timeout=60",
            "--auto-save-interval=1",
            "--summary-interval=5",
            "--enable-color=false",
            "--console-log-level=warn",
            "--dir",
            str(partial.parent),
            "--out",
            partial.name,
            url,
        )
    else:
        if control.exists():
            raise RuntimeError(
                "An aria2 download is incomplete. Install aria2 before resuming; keep the .aria2 file."
            )
        run("curl", "-fL", "--retry", "3", "--retry-delay", "2", "-C", "-", "-o", str(partial), url)


def download(asset, force_verify=False):
    target = STATE / "assets" / asset["name"]
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        verify_existing(target, asset, force=force_verify)
        return target
    partial = target.with_name(target.name + ".part")
    allocated = 0
    if partial.exists():
        stat = partial.stat()
        # Parallel downloads may have holes: their apparent length is not completed progress.
        allocated = min(stat.st_size, stat.st_blocks * 512) if hasattr(stat, "st_blocks") else 0
    remaining = max(0, asset["bytes"] - allocated)
    if shutil.disk_usage(target.parent).free < remaining + 2 * 1024**3:
        raise RuntimeError(
            "Not enough free storage for the download. Increase the /workspace volume."
        )
    url = f"https://huggingface.co/{PINS['pack_repo']}/resolve/{PINS['pack_revision']}/{asset['name']}"
    print(f"Downloading {asset['name']}", flush=True)
    transfer(url, partial, parallel=asset["name"].endswith(".gguf"))
    if partial.stat().st_size != asset["bytes"] or sha256(partial) != asset["sha256"]:
        partial.unlink()
        raise RuntimeError(
            f"Downloaded checksum mismatch: {asset['name']}. Rerun to download again."
        )
    partial.replace(target)
    remember(target, asset)
    return target


def prepare(source_only=False, force_verify=False):
    for asset in PINS["assets"]:
        if not (source_only and asset["name"].endswith(".gguf")):
            download(asset, force_verify=force_verify)
    source = STATE / "speech.cpp"
    if not source.exists():
        source.mkdir(parents=True)
        run("git", "init", str(source))
        run("git", "-C", str(source), "remote", "add", "origin", PINS["speech_repo"])
    if not (source / ".git").is_dir():
        raise RuntimeError(f"Expected an owned git checkout at {source}")
    actual = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True, text=True
    )
    if actual.returncode:
        run("git", "-C", str(source), "fetch", "--depth", "1", "origin", PINS["speech_revision"])
        run("git", "-C", str(source), "checkout", "--detach", PINS["speech_revision"])
    elif actual.stdout.strip() != PINS["speech_revision"]:
        raise RuntimeError(
            "speech.cpp is at a different revision. Preserve it elsewhere before reinstalling."
        )
    run("git", "-C", str(source), "submodule", "update", "--init", "--recursive", "--depth", "1")
    ggml = subprocess.check_output(
        ["git", "-C", str(source / "ggml"), "rev-parse", "HEAD"], text=True
    ).strip()
    if ggml != PINS["ggml_revision"]:
        raise RuntimeError("Unexpected ggml revision.")
    patch = STATE / "assets" / "drama3-speechcpp-fast.patch"
    already = subprocess.run(
        ["git", "-C", str(source), "apply", "--reverse", "--check", str(patch)], capture_output=True
    )
    if already.returncode:
        run("git", "-C", str(source), "apply", "--check", str(patch))
        run("git", "-C", str(source), "apply", str(patch))
    print("Pinned source and patch are ready.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--source-only", action="store_true", help="Skip model weights for build checks."
    )
    parser.add_argument(
        "--verify-assets",
        action="store_true",
        help="Rehash even unchanged, previously verified assets.",
    )
    args = parser.parse_args()
    prepare(args.source_only, args.verify_assets or os.environ.get("DRAMA_VERIFY_ASSETS") == "1")
