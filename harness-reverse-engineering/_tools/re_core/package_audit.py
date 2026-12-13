"""Deep, stdlib-only package, container, and packaged-runtime audit seam.

Public interface:
  inspect_package(path, *, operation="inspect", budgets=None, strict_budgets=False)
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
import zipfile

from . import _pkg_archives as pa
from . import _pkg_iso9660 as piso
from . import _pkg_runtimes as pr
from .envelope import build_envelope, make_artifact, make_signature
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, sha256_file

PLUGIN = "re_core.package_audit"


def _detect_package_kind(p: Path, max_bytes: int) -> str:
    if p.is_dir():
        if (p / "oci-layout").is_file() and (p / "index.json").is_file():
            return "oci_layout"
        raise TargetFailure("unrecognized", "directory is not a recognized OCI image layout", format="directory", path=p)

    suffix = p.suffix.lower()
    raw_bytes = bounded_read_bytes(p, max_bytes, operation="detect-package")
    raw_head = raw_bytes[:36864]
    if piso.has_iso9660_magic(raw_head) or suffix == ".iso":
        return "iso9660"
    if raw_head[:3] in (b"FWS", b"CWS", b"ZWS") or suffix == ".swf":
        return "swf"
    if raw_head.startswith(b"!<arch>\n"):
        return "deb" if suffix == ".deb" else "ar"
    if len(raw_head) >= 20 and raw_head[:4] == b"\x4c\x00\x00\x00" and raw_head[4:20] == pr.LNK_CLSID:
        return "lnk"
    if suffix in (".tar", ".tgz") or p.name.lower().endswith(".tar.gz") or raw_head[:2] == b"\x1f\x8b":
        return "tar"
    if suffix == ".vsix":
        return "vsix"
    if suffix == ".nupkg":
        return "nupkg"
    if suffix == ".apk":
        return "apk"
    if raw_head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(p, "r") as zf:
                names = set(zf.namelist()[:200])
        except zipfile.BadZipFile as exc:
            raise TargetFailure("malformed", f"corrupt ZIP container: {exc}", format="zip", path=p) from exc
        if "extension.vsixmanifest" in names or "extension/package.json" in names:
            return "vsix"
        if any(n.lower().endswith(".nuspec") for n in names):
            return "nupkg"
        if "AndroidManifest.xml" in names or "classes.dex" in names or any(n.startswith("lib/") for n in names):
            return "apk"
        lower_names = {n.lower() for n in names}
        if (
            suffix in (".hap", ".hsp")
            or "module.json" in lower_names
            or "pack.info" in lower_names
            or ("config.json" in lower_names and any(n.startswith(("ets/", "libs/")) or n.endswith(".abc") for n in lower_names))
        ):
            return "harmony"
    # Check PyInstaller cookie near EOF
    if pr.PYI_COOKIE in raw_bytes[-8192:] or pr.PYI_COOKIE in raw_bytes:
        return "pyinstaller"
    raise TargetFailure(
        "unrecognized",
        "target is not a recognized OCI layout, VSIX, NuGet, deb, ar, PyInstaller, .lnk, or APK package",
        format="package",
        path=p,
        related_operations=["inspect", "audit-exposure"],
    )


def inspect_package(
    path: str | os.PathLike[str],
    *,
    operation: str = "inspect",
    budgets: Budgets | None = None,
    strict_budgets: bool = False,
) -> dict[str, Any]:
    """Passively inspect an OCI layout, VSIX, NuGet, deb, ar, PyInstaller, .lnk, or APK."""
    b = budgets or Budgets()
    p = Path(path)
    if not p.exists():
        raise TargetFailure("selection", "target does not exist", operation=operation, path=p)

    kind = _detect_package_kind(p, b.max_bytes)

    if kind == "oci_layout":
        res = pa.inspect_oci_layout(p, b, strict_budgets=strict_budgets)
        sha = "directory"
        size_bytes = 0
    else:
        sha = sha256_file(p, b.max_bytes, operation=operation)
        size_bytes = p.stat().st_size
        if kind == "vsix":
            res = pa.inspect_vsix(p, b, strict_budgets=strict_budgets)
        elif kind == "nupkg":
            res = pa.inspect_nupkg(p, b, strict_budgets=strict_budgets)
        elif kind in ("ar", "deb"):
            res = pa.inspect_ar_or_deb(p, b, strict_budgets=strict_budgets)
        elif kind == "pyinstaller":
            res = pr.inspect_pyinstaller(p, b, strict_budgets=strict_budgets)
        elif kind == "lnk":
            res = pr.inspect_lnk(p, b)
        elif kind == "apk":
            res = pr.inspect_apk(p, b, strict_budgets=strict_budgets)
        elif kind == "harmony":
            res = pr.inspect_harmony_package(p, b, strict_budgets=strict_budgets)
        elif kind == "swf":
            res = pa.inspect_swf(p, b, strict_budgets=strict_budgets)
        elif kind == "iso9660":
            res = piso.inspect_iso9660(p, b, strict_budgets=strict_budgets)
        elif kind == "tar":
            res = pa.inspect_tar_archive(p, b, strict_budgets=strict_budgets)
        else:
            raise TargetFailure("unsupported", f"unsupported package kind {kind}", operation=operation, path=p)

    sigs: list[dict[str, Any]] = [make_signature("package_kind", res["kind"], {"summary": res["summary"]})]
    artifact = make_artifact(str(p), sha, size_bytes, res["kind"], res["summary"])
    return build_envelope(artifact=artifact, facets=res["facets"], signatures=sigs, tool=f"package_{res['kind']}", plugin=PLUGIN, budgets=b)
