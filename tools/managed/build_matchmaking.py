"""Compile the small Mono matchmaking companion without starting the game."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess


HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
DEFAULT_MANAGED = Path(
    r"D:\Program Files (x86)\Steam\steamapps\common\BongoCat\BongoCat_Data\Managed"
)


def _portable_path(path: Path, *, managed_dir: Path | None = None,
                   compiler: Path | None = None) -> str:
    resolved = path.resolve()
    if compiler is not None and resolved == compiler.resolve():
        return f"<NETFX64>/{resolved.name}"
    if managed_dir is not None:
        try:
            rel = resolved.relative_to(managed_dir.resolve())
            return f"<BongoCat_Managed>/{rel.as_posix()}"
        except ValueError:
            pass
    try:
        return resolved.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return resolved.name


def build(managed_dir: Path, output: Path, compiler: Path, *,
          source: Path | None = None, reference_names=None) -> Path:
    source = source or HERE / "BongoMatchmaking.cs"
    references = [managed_dir / name for name in (
        reference_names or ("mscorlib.dll", "com.rlabrecque.steamworks.net.dll"))]
    for path in [compiler, source, *references]:
        if not path.is_file():
            raise FileNotFoundError(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(compiler), "/nologo", "/target:library", "/optimize+", "/langversion:5",
        "/nostdlib+", "/define:BONGO_STRIPPED_CORELIB", f"/out:{output}",
        *[f"/reference:{path}" for path in references],
        str(source),
    ]
    subprocess.run(command, check=True)
    files = {"source": source, "assembly": output}
    portable_args = [
        "/nologo", "/target:library", "/optimize+", "/langversion:5",
        "/nostdlib+", "/define:BONGO_STRIPPED_CORELIB",
        f"/out:{_portable_path(output)}",
        *[f"/reference:{_portable_path(path, managed_dir=managed_dir)}" for path in references],
        _portable_path(source),
    ]
    metadata = {
        "files": {
            name: {
                "path": _portable_path(path),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for name, path in files.items()
        },
        "references": [
            {
                "path": _portable_path(path, managed_dir=managed_dir),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for path in references
        ],
        "compiler": {
            "path": _portable_path(compiler, compiler=compiler),
            "sha256": hashlib.sha256(compiler.read_bytes()).hexdigest(),
        },
        "arguments": portable_args,
    }
    output.with_suffix(".build.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8",
    )
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--managed-dir", type=Path, default=DEFAULT_MANAGED)
    parser.add_argument("--output", type=Path, default=HERE / "BongoMatchmaking.dll")
    parser.add_argument(
        "--compiler", type=Path,
        default=Path(os.environ.get("WINDIR", r"C:\Windows"))
        / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe",
    )
    arguments = parser.parse_args()
    result = build(
        arguments.managed_dir.resolve(), arguments.output.resolve(),
        arguments.compiler.resolve(),
    )
    print(f"{hashlib.sha256(result.read_bytes()).hexdigest()}  {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
