"""Compile the managed consumable-lock companion against the installed game."""
import argparse
import hashlib
import os
from pathlib import Path

from build_matchmaking import DEFAULT_MANAGED, HERE, build


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--managed-dir", type=Path, default=DEFAULT_MANAGED)
    parser.add_argument("--output", type=Path, default=HERE / "BongoConsumable.dll")
    parser.add_argument("--compiler", type=Path, default=Path(
        os.environ.get("WINDIR", r"C:\Windows")) /
        "Microsoft.NET/Framework64/v4.0.30319/csc.exe")
    args = parser.parse_args()
    output = build(
        args.managed_dir.resolve(), args.output.resolve(), args.compiler.resolve(),
        source=HERE / "BongoConsumable.cs",
        reference_names=("mscorlib.dll", "Assembly-CSharp.dll",
                         "UnityEngine.CoreModule.dll", "UnityEngine.UI.dll",
                         "UnityEngine.UIModule.dll", "Unity.TextMeshPro.dll",
                         "Heathen.Steamworks.dll",
                         "com.rlabrecque.steamworks.net.dll"),
    )
    print(f"{hashlib.sha256(output.read_bytes()).hexdigest()}  {output}")


if __name__ == "__main__":
    main()
