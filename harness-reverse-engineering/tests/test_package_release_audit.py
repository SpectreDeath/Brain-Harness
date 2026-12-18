"""Synthetic and adversarial tests for package_audit, release_diff, and package_release_audit CLI."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import struct
import sys
import tarfile
from types import ModuleType
import uuid
import zipfile

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = HARNESS_ROOT / ".agents" / "skills"
sys.path.insert(0, str(HARNESS_ROOT / "_tools"))

from re_core import package_audit as pa_mod  # noqa: E402
from re_core import release_diff as rd_mod  # noqa: E402
from re_core.io_guard import BudgetExceededError, Budgets, TargetFailure, find_machine_paths  # noqa: E402


def _load_cli(skill: str, name: str) -> ModuleType:
    script = SKILLS_DIR / skill / "scripts" / name
    spec = importlib.util.spec_from_file_location(script.stem, script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[script.stem] = mod
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ synthetic package builders


def _build_oci_dir(root: Path, *, tamper_blob: bool = False) -> Path:
    blobs = root / "blobs" / "sha256"
    blobs.mkdir(parents=True)
    layer_bytes = b"synthetic-layer-tar-bytes"
    layer_sha = hashlib.sha256(layer_bytes).hexdigest()
    (blobs / layer_sha).write_bytes(b"TAMPERED!" if tamper_blob else layer_bytes)

    cfg_bytes = json.dumps({"architecture": "amd64", "os": "linux", "config": {"Entrypoint": ["/app"]}}).encode("utf-8")
    cfg_sha = hashlib.sha256(cfg_bytes).hexdigest()
    (blobs / cfg_sha).write_bytes(cfg_bytes)

    manifest_bytes = json.dumps({
        "schemaVersion": 2,
        "config": {"mediaType": "application/vnd.oci.image.config.v1+json", "digest": f"sha256:{cfg_sha}", "size": len(cfg_bytes)},
        "layers": [{"mediaType": "application/vnd.oci.image.layer.v1.tar", "digest": f"sha256:{layer_sha}", "size": len(layer_bytes)}],
    }).encode("utf-8")
    man_sha = hashlib.sha256(manifest_bytes).hexdigest()
    (blobs / man_sha).write_bytes(manifest_bytes)

    (root / "oci-layout").write_text(json.dumps({"imageLayoutVersion": "1.0.0"}), encoding="utf-8")
    (root / "index.json").write_text(json.dumps({"schemaVersion": 2, "manifests": [{"digest": f"sha256:{man_sha}", "size": len(manifest_bytes)}]}), encoding="utf-8")
    return root


def _build_vsix(path: Path, *, include_xxe: bool = False) -> Path:
    manifest = (
        '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "boom">]><PackageManifest/>'
        if include_xxe
        else '<?xml version="1.0"?><PackageManifest Version="2.0.0"><Metadata><Identity Id="demo-ext" Version="1.2.3" Publisher="acme"/></Metadata></PackageManifest>'
    )
    pkg = json.dumps({"name": "demo-ext", "publisher": "acme", "version": "1.2.3", "engines": {"vscode": "^1.90.0"}, "activationEvents": ["onStartupFinished"], "contributes": {"commands": []}})
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("extension.vsixmanifest", manifest)
        zf.writestr("extension/package.json", pkg)
        zf.writestr("extension/bin/native.node", b"\x7fELF")
        zf.writestr("extension/wasm/helper.wasm", b"\x00asm\x01\x00\x00\x00")
    return path


def _build_nupkg(path: Path) -> Path:
    nuspec = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://schemas.microsoft.com/packaging/2013/05/nuspec.xsd">'
        '<metadata><id>Acme.Demo</id><version>2.0.1</version><authors>Acme</authors>'
        '<license type="expression">MIT</license><repository type="git" url="https://example.test/acme"/>'
        '<dependencies><group targetFramework="net8.0"><dependency id="Serilog" version="4.0.0"/></group></dependencies>'
        '</metadata></package>'
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Acme.Demo.nuspec", nuspec)
        zf.writestr("lib/net8.0/Acme.Demo.dll", b"MZ")
    return path


def _ar_entry(name_field: bytes, body: bytes) -> bytes:
    hdr = name_field.ljust(16, b" ")[:16] + b"0           0     0     100644  " + f"{len(body):<10}".encode("ascii") + b"`\n"
    pad = b"\n" if (len(body) & 1) else b""
    return hdr + body + pad


def _build_deb(path: Path) -> Path:
    ctrl_buf = io.BytesIO()
    with tarfile.open(fileobj=ctrl_buf, mode="w:gz") as tf:
        for fname, content in (
            ("control", b"Package: demo-pkg\nVersion: 1.0\nArchitecture: amd64\nDescription: Demo package\n"),
            ("postinst", b"#!/bin/sh\necho hi\n"),
        ):
            ti = tarfile.TarInfo(fname)
            ti.size = len(content)
            tf.addfile(ti, io.BytesIO(content))
    data_buf = io.BytesIO()
    with tarfile.open(fileobj=data_buf, mode="w:gz") as tf:
        payload = b"hello"
        ti = tarfile.TarInfo("usr/bin/demo")
        ti.size = len(payload)
        tf.addfile(ti, io.BytesIO(payload))
    blob = (
        b"!<arch>\n"
        + _ar_entry(b"debian-binary/", b"2.0\n")
        + _ar_entry(b"control.tar.gz/", ctrl_buf.getvalue())
        + _ar_entry(b"data.tar.gz/", data_buf.getvalue())
    )
    path.write_bytes(blob)
    return path


def _build_ar_gnu_and_bsd(path: Path) -> Path:
    long_tbl = b"very_long_gnu_member_name.txt/\n"
    bsd_name = b"very_long_bsd_member_name.txt\x00"
    bsd_body = b"bsd-odd"  # 7 bytes (odd padding)
    blob = (
        b"!<arch>\n"
        + _ar_entry(b"//", long_tbl)
        + _ar_entry(b"/0", b"gnu123")
        + _ar_entry(f"#1/{len(bsd_name)}".encode("ascii"), bsd_name + bsd_body)
    )
    path.write_bytes(blob)
    return path


def _build_pyinstaller(path: Path, *, v21: bool = True) -> Path:
    entry_name = b"main_entry\x00"
    # pad entry_len to multiple of 4 (18 + len(entry_name))
    raw_len = 18 + len(entry_name)
    entry_len = (raw_len + 3) & ~3
    toc_entry = struct.pack(">IIIIBB", entry_len, 0, 10, 10, 0, ord("s")) + entry_name.ljust(entry_len - 18, b"\x00")
    payload = b"print(42)\n"
    toc_offset = len(payload)
    cookie_magic = b"MEI\x0c\x0b\x0a\x0b\x0e"
    if v21:
        pkg_len = len(payload) + len(toc_entry) + 88
        cookie = struct.pack(">8sIIII", cookie_magic, pkg_len, toc_offset, len(toc_entry), 313) + b"libpython3.13.so.1.0".ljust(64, b"\x00")
    else:
        pkg_len = len(payload) + len(toc_entry) + 24
        cookie = struct.pack(">8sIIII", cookie_magic, pkg_len, toc_offset, len(toc_entry), 310)
    path.write_bytes(payload + toc_entry + cookie)
    return path


def _build_lnk(path: Path) -> Path:
    hdr = bytearray(76)
    struct.pack_into("<I", hdr, 0, 0x4C)
    hdr[4:20] = bytes.fromhex("0114020000000000c000000000000046")
    # HasArguments (0x20) | HasWorkingDir (0x10) | IsUnicode (0x80)
    flags = 0x10 | 0x20 | 0x80
    struct.pack_into("<II", hdr, 20, flags, 0x20)
    struct.pack_into("<QQQ", hdr, 28, 133000000000000000, 133000000000000000, 133000000000000000)
    struct.pack_into("<I", hdr, 52, 4096)

    def ustr(s: str) -> bytes:
        enc = s.encode("utf-16-le")
        return struct.pack("<H", len(s)) + enc

    sdata = ustr("C:\\work") + ustr("--passive --safe")
    tracker = bytearray(96)
    struct.pack_into("<II", tracker, 0, 96, 0xA0000003)
    tracker[16:32] = b"WORKSTATION01\x00\x00\x00"
    u1 = uuid.UUID("11111111-2222-3333-4444-555555555555").bytes_le
    u2 = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee").bytes_le
    tracker[32:48], tracker[48:64], tracker[64:80], tracker[80:96] = u1, u2, u1, u2
    path.write_bytes(bytes(hdr) + sdata + bytes(tracker) + struct.pack("<I", 0))
    return path


def _build_apk_v2_flutter(path: Path) -> Path:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("AndroidManifest.xml", b"<manifest/>")
        zf.writestr("META-INF/CERT.RSA", b"FAKECERT")
        zf.writestr("lib/arm64-v8a/libflutter.so", b"FLUTTER_ENGINE")
        zf.writestr("lib/arm64-v8a/libapp.so", b"DART_APP")
        zf.writestr("assets/flutter_assets/kernel_blob.bin", b"BLOB")
    raw_zip = buf.getvalue()
    # Inject APK Signing Block 42 right before Central Directory
    eocd = raw_zip.rfind(b"PK\x05\x06")
    cd_off, = struct.unpack_from("<I", raw_zip, eocd + 16)
    pair_v2 = struct.pack("<QI", 8, 0x7109871A) + b"SIGV2"[:4]
    # Wait: size_of_block excludes the first 8-byte size field, includes pairs + 8-byte footer size + 16-byte magic
    size_val = len(pair_v2) + 8 + 16
    sig_block = struct.pack("<Q", size_val) + pair_v2 + struct.pack("<Q", size_val) + b"APK Sig Block 42"

    new_eocd = bytearray(raw_zip[eocd:])
    struct.pack_into("<I", new_eocd, 16, cd_off + len(sig_block))
    out = raw_zip[:cd_off] + sig_block + raw_zip[cd_off:eocd] + bytes(new_eocd)
    path.write_bytes(out)
    return path


# ------------------------------------------------------------------ tests


def test_oci_layout_valid_and_tampered(tmp_path: Path) -> None:
    oci_ok = _build_oci_dir(tmp_path / "oci_ok")
    env = pa_mod.inspect_package(oci_ok)
    d = env["facets"]["oci_layout"]["data"]
    assert env["artifact"]["detected_kind"] == "oci_layout"
    assert d["integrity_valid"] is True and d["verified_blobs"] == 3 and not d["missing_blobs"]

    oci_bad = _build_oci_dir(tmp_path / "oci_bad", tamper_blob=True)
    d_bad = pa_mod.inspect_package(oci_bad)["facets"]["oci_layout"]["data"]
    assert d_bad["integrity_valid"] is False and d_bad["integrity_errors"]


def test_vsix_nupkg_deb_and_ar_packages(tmp_path: Path) -> None:
    vsix = _build_vsix(tmp_path / "ext.vsix")
    vd = pa_mod.inspect_package(vsix)["facets"]["vsix_package"]["data"]
    assert vd["package_json"]["publisher"] == "acme"
    assert sorted(vd["native_or_wasm_members"]) == ["extension/bin/native.node", "extension/wasm/helper.wasm"]

    nupkg = _build_nupkg(tmp_path / "Acme.Demo.2.0.1.nupkg")
    nd = pa_mod.inspect_package(nupkg)["facets"]["nuget_package"]["data"]
    assert nd["nuspec"]["id"] == "Acme.Demo" and "net8.0" in nd["nuspec"]["dependencies"]

    deb = _build_deb(tmp_path / "demo.deb")
    deb_env = pa_mod.inspect_package(deb)
    assert deb_env["facets"]["deb_control"]["data"]["fields"]["Package"] == "demo-pkg"
    assert deb_env["facets"]["deb_control"]["data"]["maintainer_scripts"] == ["postinst"]
    assert deb_env["facets"]["deb_data"]["data"]["member_count"] == 1

    ar = _build_ar_gnu_and_bsd(tmp_path / "lib.a")
    ar_d = pa_mod.inspect_package(ar)["facets"]["ar_archive"]["data"]
    assert [m["name"] for m in ar_d["members"]] == ["very_long_gnu_member_name.txt", "very_long_bsd_member_name.txt"]


def test_pyinstaller_lnk_and_apk_flutter(tmp_path: Path) -> None:
    for ver_flag, fname, expect_ver in ((True, "app21.exe", "2.1+"), (False, "app20.exe", "2.0")):
        pyi = _build_pyinstaller(tmp_path / fname, v21=ver_flag)
        pd = pa_mod.inspect_package(pyi)["facets"]["pyinstaller_carchive"]["data"]
        assert pd["cookie_version"] == expect_ver and pd["entry_scripts"] == ["main_entry"]

    lnk = _build_lnk(tmp_path / "shortcut.lnk")
    ld = pa_mod.inspect_package(lnk)["facets"]["windows_shortcut"]["data"]
    assert ld["arguments"] == "--passive --safe" and ld["working_dir"] == "C:\\work"
    assert ld["tracker"]["machine_id"] == "WORKSTATION01"

    apk = _build_apk_v2_flutter(tmp_path / "app.apk")
    a_env = pa_mod.inspect_package(apk)
    assert sorted(a_env["facets"]["apk_signatures"]["data"]["schemes"]) == ["v1", "v2"]
    fl = a_env["facets"]["flutter_app"]["data"]
    assert fl["is_flutter"] is True
    assert fl["abi_digests"]["arm64-v8a"]["libflutter.so"] == hashlib.sha256(b"FLUTTER_ENGINE").hexdigest()


def _verify_report_invariants(rep: dict) -> list[str]:
    errs: list[str] = []
    if rep.get("overall_status") not in {"unchanged", "changed", "unknown"}:
        errs.append("invalid overall_status")
    dims = rep.get("dimensions") or []
    if not dims:
        errs.append("empty dimensions")
    for dim in dims:
        if dim.get("status") == "unknown" and (
            dim.get("left_digest") is not None or dim.get("right_digest") is not None
        ):
            errs.append(f"unknown dimension {dim.get('dimension')} has non-null digest")
    return errs


def test_dir_digest_diff_dirs_and_facet_verifier_invariants(tmp_path: Path) -> None:
    left = tmp_path / "left"
    right = tmp_path / "right"
    (left / "sub").mkdir(parents=True)
    (left / "sub" / "a.txt").write_text("v1", encoding="utf-8")
    (left / "keep.txt").write_text("same", encoding="utf-8")
    shutil.copytree(left, right)

    # Identical trees -> unchanged
    rep_same = rd_mod.diff_directories(left, right)
    assert rep_same["overall_status"] == "unchanged"
    assert _verify_report_invariants(rep_same) == []

    # Mutate right: add, remove, modify, kind change
    (right / "sub" / "a.txt").write_text("v2", encoding="utf-8")
    (right / "added.txt").write_text("new", encoding="utf-8")
    (right / "keep.txt").unlink()
    (right / "keep.txt").mkdir()  # regular file -> directory (kind_changed)

    rep_diff = rd_mod.diff_directories(left, right)
    assert rep_diff["overall_status"] == "changed"
    assert _verify_report_invariants(rep_diff) == []
    assert rep_diff["member_changes"]["added"] == ["added.txt"]
    assert rep_diff["member_changes"]["modified"] == ["sub/a.txt"]
    assert rep_diff["member_changes"]["kind_changed"] == [{"path": "keep.txt", "left_kind": "file", "right_kind": "directory"}]

    # Partial walk via --max-members 2 -> dimension unknown with null digests/counts & valid invariants
    cli_mod = _load_cli("rea-reverse-engineering", "package_release_audit.py")
    runner = CliRunner()
    res = runner.invoke(cli_mod.cli, ["diff-dirs", str(left), str(right), "--max-members", "2"])
    assert res.exit_code == 0, res.output
    partial_rep = json.loads(res.output)
    assert partial_rep["overall_status"] == "unknown"
    assert _verify_report_invariants(partial_rep) == []
    assert all(d["left_digest"] is None and d["right_digest"] is None for d in partial_rep["dimensions"])


def test_audit_exposure_redacts_secrets_and_flags_leaks(tmp_path: Path) -> None:
    rel = tmp_path / "dist"
    (rel / ".git").mkdir(parents=True)
    raw_aws = "AKIAIOSFODNN7EXAMPLE"
    raw_ghp = "ghp_1234567890abcdefghijklmnop"
    raw_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    (rel / "app.js.map").write_text('{"mappings": ""}', encoding="utf-8")
    (rel / ".env.prod").write_text(f"AWS_ACCESS_KEY_ID={raw_aws}\nGH={raw_ghp}\nJWT={raw_jwt}\n", encoding="utf-8")
    (rel / "key.pem").write_text("-----BEGIN PRIVATE KEY-----\nMIIE...\n", encoding="utf-8")

    env = rd_mod.audit_release_exposure(rel)
    serialized = json.dumps(env)
    for raw_secret in (raw_aws, raw_ghp, raw_jwt):
        assert raw_secret not in serialized
    rules = {f["rule_id"] for f in env["facets"]["release_exposure"]["data"]["findings"]}
    assert {"source_map_shipped", "dotenv_shipped", "git_metadata_shipped", "aws_access_key", "github_pat", "jwt_token", "private_key_pem"} <= rules
    assert find_machine_paths(serialized) == []


def test_adversarial_zip_slip_xxe_budgets_and_corruption(tmp_path: Path) -> None:
    # Zip-Slip entries flagged, never joined to disk
    slip = tmp_path / "slip.vsix"
    with zipfile.ZipFile(slip, "w") as zf:
        zf.writestr("../evil.txt", "x")
        zf.writestr("/abs/evil.txt", "x")
        zf.writestr("C:/win/evil.txt", "x")
        zi = zipfile.ZipInfo("placeholder")
        zi.filename = r"a\..\b.txt"
        zf.writestr(zi, "x")
        zf.writestr("extension/package.json", '{"name": "ok"}')
    res_slip = pa_mod.inspect_package(slip)["facets"]["vsix_package"]["data"]
    assert set(res_slip["unsafe_paths"]) == {"../evil.txt", "/abs/evil.txt", "C:/win/evil.txt", "a/../b.txt"}
    assert pa_mod.pa.is_unsafe_archive_path(r"a\..\b.txt") is True
    assert pa_mod.pa.is_unsafe_archive_path(r"\abs\evil.txt") is True

    # XXE rejected as malformed
    xxe = _build_vsix(tmp_path / "xxe.vsix", include_xxe=True)
    with pytest.raises(TargetFailure) as exc_xxe:
        pa_mod.inspect_package(xxe)
    assert exc_xxe.value.failure_kind == "malformed"

    # Member budget: default -> partial coverage; strict_budgets -> BudgetExceededError
    many = tmp_path / "many.vsix"
    with zipfile.ZipFile(many, "w") as zf:
        zf.writestr("extension/package.json", '{"name": "many"}')
        for i in range(6):
            zf.writestr(f"f{i}.txt", "x")
    partial_env = pa_mod.inspect_package(many, budgets=Budgets(max_members=2))
    cov = partial_env["facets"]["vsix_package"]["coverage"]
    assert cov["status"] == "partial" and cov["truncated"] is True and cov["absence_claimable"] is False

    cli_mod = _load_cli("rea-reverse-engineering", "package_release_audit.py")
    runner = CliRunner()
    strict_res = runner.invoke(cli_mod.cli, ["inspect", str(many), "--max-members", "2", "--strict-budgets"])
    assert strict_res.exit_code == 1
    err = json.loads(strict_res.stderr or strict_res.output)["error"]
    assert err["code"] == "resource_constraint" and err["details"]["limit"]["required_value"] == 7

    # Corrupted / truncated containers & fuzz byte flips
    for name, builder in (("c.deb", _build_deb), ("c.lnk", _build_lnk), ("c.pyi", _build_pyinstaller)):
        p = builder(tmp_path / name)
        raw = p.read_bytes()
        for cut in (4, len(raw) // 2):
            bad = tmp_path / f"cut_{cut}_{name}"
            bad.write_bytes(raw[:cut])
            try:
                out = pa_mod.inspect_package(bad)
                assert out["evidence_id"].startswith("ev:")
            except (TargetFailure, BudgetExceededError):
                pass
        for pos in range(0, min(len(raw), 96), 8):
            mut = bytearray(raw)
            mut[pos] ^= 0xFF
            fuzzed = tmp_path / f"mut_{pos}_{name}"
            fuzzed.write_bytes(bytes(mut))
            try:
                out = pa_mod.inspect_package(fuzzed)
                assert out["evidence_id"].startswith("ev:")
            except (TargetFailure, BudgetExceededError):
                pass
