"""Compile the managed room-chat listener companion against the installed game."""
import argparse
import hashlib
import os
from pathlib import Path

from build_matchmaking import DEFAULT_MANAGED, HERE, build


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--managed-dir", type=Path, default=DEFAULT_MANAGED)
    parser.add_argument("--output", type=Path, default=HERE / "BongoChatV2.dll")
    parser.add_argument("--compiler", type=Path, default=Path(
        os.environ.get("WINDIR", r"C:\Windows")) /
        "Microsoft.NET/Framework64/v4.0.30319/csc.exe")
    args = parser.parse_args()
    output = build(
        args.managed_dir.resolve(), args.output.resolve(), args.compiler.resolve(),
        source=HERE / "BongoChat.cs",
        reference_names=("mscorlib.dll", "UnityEngine.CoreModule.dll",
                         "UnityEngine.JSONSerializeModule.dll",
                         "Heathen.Steamworks.dll",
                         "com.rlabrecque.steamworks.net.dll"),
    )
    print(f"{hashlib.sha256(output.read_bytes()).hexdigest()}  {output}")


if __name__ == "__main__":
    main()
