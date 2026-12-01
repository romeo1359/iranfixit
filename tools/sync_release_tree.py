#!/usr/bin/env python3
"""Synchronize release code without deleting production runtime data."""
from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path


PROTECTED_PREFIXES = {
    Path(".env"), Path("media"), Path("backups"), Path("imports"),
    Path("diagnostics"), Path("server-backups"), Path("staticfiles"),
    Path("runtime-snapshot"),
    Path("vapid"), Path("logs"), Path("tmp"), Path("run"),
    Path("db.sqlite3"), Path(".git"),
    # Local Docker overlays may bind-mount the developer checkout, publish
    # localhost ports, and point at disposable local volumes. They must never
    # overwrite or be introduced into a production Compose project.
    Path("docker-compose.override.yml"), Path("docker-compose.local.yml"),
    Path("docker-compose.local-backup.yml"),
    Path(".local_migration_input"), Path("artifacts"),
    Path(".venv"), Path("venv"), Path(".pytest_cache"),
}

PROTECTED_FILE_SUFFIXES = {
    ".sqlite", ".sqlite3", ".dump", ".bak", ".backup", ".log",
    ".sql", ".zip", ".tar", ".gz", ".tgz", ".7z",
}


def is_protected(rel: Path) -> bool:
    return (
        any(rel == prefix or prefix in rel.parents for prefix in PROTECTED_PREFIXES)
        or (rel.name != ".env.example" and rel.suffix.lower() in PROTECTED_FILE_SUFFIXES)
    )


def source_entries(root: Path) -> set[Path]:
    entries: set[Path] = set()
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if is_protected(rel) or "__pycache__" in rel.parts or path.name == ".DS_Store":
            continue
        entries.add(rel)
    return entries


def sync(source: Path, target: Path) -> tuple[int, int]:
    source_set = source_entries(source)
    copied = removed = 0
    target.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.rglob("*"), key=lambda item: (len(item.parts), str(item))):
        rel = path.relative_to(source)
        if rel not in source_set:
            continue
        destination = target / rel
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            if destination.exists() or destination.is_symlink():
                destination.unlink()
            destination.symlink_to(os.readlink(path))
        else:
            shutil.copy2(path, destination)
        copied += 1
    for path in sorted(target.rglob("*"), key=lambda item: (len(item.parts), str(item)), reverse=True):
        rel = path.relative_to(target)
        if is_protected(rel) or "__pycache__" in rel.parts or rel in source_set:
            continue
        if path.is_dir():
            try:
                path.rmdir()
            except OSError:
                pass
        else:
            path.unlink(missing_ok=True)
            removed += 1
    return copied, removed


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    source, target = args.source.resolve(), args.target.resolve()
    if source == target:
        raise SystemExit("source and target must be different")
    if not (source / "manage.py").is_file():
        raise SystemExit(f"invalid release source: {source}")
    copied, removed = sync(source, target)
    print(f"Release synchronization completed: copied={copied}, removed_stale={removed}")


if __name__ == "__main__":
    main()
