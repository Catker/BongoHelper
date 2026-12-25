"""Verify packaged v1.4.1 executables, companions, versions, and published checksums without game access."""
import argparse
import hashlib
import json
import marshal
from pathlib import Path
import struct
import subprocess
import sys
import types

from PyInstaller.archive.readers import CArchiveReader
import win32api
import win32con

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from bongo_version import VERSION_INFO, __version__


def code_shape(code):
    return (code.co_code, code.co_names, code.co_varnames, code.co_freevars,
            code.co_cellvars, code.co_argcount, code.co_posonlyargcount,
            code.co_kwonlyargcount, code.co_flags, code.co_exceptiontable,
            tuple(code_shape(value) if isinstance(value, types.CodeType) else value
                  for value in code.co_consts))


def verify_package(entry):
    stem = "bongo-gui" if entry == "bongo_gui" else "bongo-auto"
    path = ROOT / "dist" / f"v{__version__}" / f"{stem}-v{__version__}.exe"
    archive = CArchiveReader(str(path))
    pyz = archive.open_embedded_archive("PYZ.pyz")
    modules = ["bongo_core", "bongo_engine", "bongo_steam", "bongo_open",
               "bongo_pipe", "bongo_proc", "bongo_timing", "bongo_version",
               "bongo_matchmaking", "bongo_exchange", "bongo_arrange", "bongo_chat",
               "bongo_consumable", "bongo_pawpass"]
    if entry == "bongo_gui":
        modules.extend(("bongo_tokens", "bongo_log"))
    for name in modules + [entry]:
        source = ROOT / "tools" / f"{name}.py"
        expected = compile(source.read_text(encoding="utf-8"), str(source), "exec")
        actual = (marshal.loads(archive.extract(entry)) if name == entry
                  else pyz.extract(name))
        assert code_shape(actual) == code_shape(expected), f"stale code: {name}"
    for module, source_name in (
            ("BongoMatchmaking", "BongoMatchmaking.cs"),
            ("BongoExchangeV5", "BongoExchange.cs"),
            ("BongoArrange", "BongoArrange.cs"),
            ("BongoChatV2", "BongoChat.cs"),
            ("BongoConsumable", "BongoConsumable.cs"),
            ("BongoPawPass", "BongoPawPass.cs")):
        companions = [name for name in archive.toc
                      if name.replace("\\", "/") == "managed/" + module + ".dll"]
        assert len(companions) == 1, module + " companion missing"
        companion = archive.extract(companions[0])
        assert companion == (ROOT / "tools/managed" / (module + ".dll")).read_bytes()
        provenance = json.loads((ROOT / "tools/managed" / (module + ".build.json")).read_text())
        assert hashlib.sha256(companion).hexdigest() == provenance["files"]["assembly"]["sha256"]
        source_bytes = (ROOT / "tools/managed" / source_name).read_bytes()
        assert hashlib.sha256(source_bytes).hexdigest() == provenance["files"]["source"]["sha256"], (
            f"{module} C# source changed since build: {source_name}"
        )
    filenames = {name.replace("\\", "/").rsplit("/", 1)[-1] for name in archive.toc}
    assert {"win32security.pyd", "win32api.pyd"} <= filenames
    version = win32api.GetFileVersionInfo(str(path), "\\")
    ms, ls = version["FileVersionMS"], version["FileVersionLS"]
    assert (ms >> 16, ms & 65535, ls >> 16, ls & 65535) == VERSION_INFO
    ico_bytes = (ROOT / "tools/assets/bongo_helper.ico").read_bytes()
    ico_count = struct.unpack_from("<H", ico_bytes, 4)[0]
    ico_entries = [
        ico_bytes[off:off + size]
        for size, off in (struct.unpack_from("<II", ico_bytes, 6 + i * 16 + 8)
                          for i in range(ico_count))
    ]
    hmod = win32api.LoadLibraryEx(str(path), 0, win32con.LOAD_LIBRARY_AS_DATAFILE)
    try:
        icon_groups = win32api.EnumResourceNames(hmod, win32con.RT_GROUP_ICON)
        assert icon_groups, f"missing RT_GROUP_ICON resource in {path.name}"
        icon_ids = win32api.EnumResourceNames(hmod, win32con.RT_ICON)
        embedded_icons = {win32api.LoadResource(hmod, win32con.RT_ICON, rid) for rid in icon_ids}
    finally:
        win32api.FreeLibrary(hmod)
    assert all(frame in embedded_icons for frame in ico_entries), (
        f"embedded EXE icon in {path.name} does not match tools/assets/bongo_helper.ico"
    )
    if entry == "bongo_gui":
        assert {"_tkinter.pyd", "tcl86t.dll", "tk86t.dll"} <= filenames
        assert "tkinter" in pyz.toc
        assert any(name.startswith("_tcl_data") for name in archive.toc)
        assert any(name.startswith("_tk_data") for name in archive.toc)
        for asset in ("bongo_helper.ico", "bongo_helper_24.png"):
            matches = [name for name in archive.toc
                       if name.replace("\\", "/") == "assets/" + asset]
            assert len(matches) == 1, f"{asset} asset missing from GUI bundle"
            assert archive.extract(matches[0]) == (ROOT / "tools/assets" / asset).read_bytes()
    else:
        for argument, expected in (("--version", __version__.encode("ascii")),
                                   ("--help", b"--no-cooldown")):
            result = subprocess.run(
                [str(path), argument], cwd=ROOT, capture_output=True, timeout=30,
                creationflags=subprocess.CREATE_NO_WINDOW)
            assert result.returncode == 0, result.stderr
            assert expected in result.stdout
    return {"file": path.name, "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "windows_version": list(VERSION_INFO),
            "code_matches_source": modules + [entry], "dependencies": "passed",
            "cli_version_and_help": "passed" if entry == "bongo_auto" else "not applicable"}


def parse_checksums(path: Path) -> dict[str, str]:
    entries = {}
    for line in path.read_text(encoding="ascii").splitlines():
        line = line.strip()
        if not line:
            continue
        digest, name = line.split(None, 1)
        entries[name.strip()] = digest.lower()
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true",
                        help="Regenerate dist/v<ver>/SHA256SUMS.txt and build/v<ver>/verification.json")
    args = parser.parse_args()

    packages = [verify_package(entry) for entry in ("bongo_auto", "bongo_gui")]
    report = {"version": __version__, "game_access": False, "executables": packages}
    release = ROOT / "dist" / f"v{__version__}"
    sums_path = release / "SHA256SUMS.txt"
    report_path = Path(__file__).with_name("verification.json")

    if args.write:
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        sums_path.write_text(
            "".join(f"{item['sha256']}  {item['file']}\n" for item in packages),
            encoding="ascii")
    else:
        assert sums_path.is_file(), f"Missing checksum manifest: {sums_path}"
        assert report_path.is_file(), f"Missing verification report: {report_path}"
        expected = parse_checksums(sums_path)
        actual = {item["file"]: item["sha256"] for item in packages}
        assert expected == actual, f"Checksum mismatch: expected {expected}, got {actual}"
        recorded = json.loads(report_path.read_text(encoding="utf-8"))
        assert recorded == report, "verification.json does not match current verification report"
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
