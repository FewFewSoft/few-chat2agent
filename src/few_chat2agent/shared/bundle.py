"""Locate the explicitly prepared editable checkout and its Python environment."""

import base64
import hashlib
import json
import os
import sys
import tomllib
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path


def bundle_root():
    source = Path(__file__).resolve().parents[3]
    if (source / "convention/FOUNDATION.md").is_file() and (
        source / "pyproject.toml"
    ).is_file():
        return source
    raise ValueError(
        "Editable application checkout not found; run uv tool install --editable . "
        "from the intended checkout"
    )


def application_fingerprint():
    """Identify the editable source running at service startup."""
    package = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for path in sorted(package.rglob("*")):
        if path.suffix in (".py", ".sh"):
            digest.update(os.fsencode(path.relative_to(package)) + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def public_command(*args):
    root = bundle_root()
    executable = Path(sys.prefix).resolve() / "bin/few-chat2agent"
    if (
        sys.prefix == sys.base_prefix
        or executable.resolve() != executable
        or not executable.is_file()
        or not os.access(executable, os.X_OK)
        or not os.access(executable.with_name("python"), os.X_OK)
    ):
        raise ValueError(
            f"Invalid prepared CLI path: {executable}. "
            f"Run uv tool install --editable . explicitly in {root}"
        )
    try:
        installed = distribution("few-chat2agent")
        origin = json.loads(installed.read_text("direct_url.json") or "{}")
        if (
            origin.get("url") != root.as_uri()
            or origin.get("dir_info", {}).get("editable") is not True
        ):
            raise ValueError("Installed distribution does not identify this checkout")
    except (PackageNotFoundError, ValueError, TypeError, AttributeError) as error:
        raise ValueError(
            f"Application environment invalid ({error}). "
            f"Run uv tool install --editable . explicitly in {root}"
        ) from error
    entry = next(
        (
            file
            for file in installed.files or ()
            if isinstance(location := installed.locate_file(file), Path)
            and location.resolve() == executable
        ),
        None,
    )
    if (
        entry is None
        or entry.hash is None
        or entry.hash.mode != "sha256"
        or (
            base64.urlsafe_b64encode(hashlib.sha256(executable.read_bytes()).digest())
            .decode("ascii")
            .rstrip("=")
            != entry.hash.value
        )
    ):
        raise ValueError(
            f"Invalid prepared CLI path: {executable}. "
            f"Run uv tool install --editable . explicitly in {root}"
        )
    return [str(executable), *args]


def tool_directory():
    executable = Path(public_command()[0])
    receipt = Path(sys.prefix) / "uv-receipt.toml"
    try:
        tool = tomllib.loads(receipt.read_text())["tool"]
        entry = next(
            item for item in tool["entrypoints"] if item["name"] == executable.name
        )
        installed = Path(entry["install-path"])
        if not any(
            item["name"] == "few-chat2agent"
            and Path(item.get("editable", "")).resolve() == bundle_root()
            for item in tool["requirements"]
        ):
            raise ValueError("Tool receipt does not identify this editable checkout")
        directory = Path(os.environ.get("UV_TOOL_BIN_DIR") or installed.parent)
        if (
            not directory.is_absolute()
            or ":" in str(directory)
            or directory / executable.name != installed
            or installed.resolve(strict=True) != executable
            or not os.access(installed, os.X_OK)
        ):
            raise ValueError(
                "Tool command is missing or belongs to a different environment"
            )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RuntimeError,
        StopIteration,
    ) as error:
        raise ValueError(
            f"Invalid uv tool installation ({error}). "
            f"Run uv tool install --editable . explicitly in {bundle_root()}"
        ) from error
    return directory
