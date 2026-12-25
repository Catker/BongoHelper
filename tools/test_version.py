"""Version, argparse and build-resource checks without game or host I/O."""
import ast
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

import bongo_version as V


ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"


def load_script(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


with patch.object(sys, "path", [str(ROOT), *sys.path]):
    B = load_script("_version_build", ROOT / "build_exe.py")


def resource_metadata(text):
    """Inspect the resource syntax without importing PyInstaller or Win32."""
    calls = [node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Call)]
    fixed = next(node for node in calls if node.func.id == "FixedFileInfo")
    fields = {keyword.arg: ast.literal_eval(keyword.value) for keyword in fixed.keywords}
    strings = {ast.literal_eval(node.args[0]): ast.literal_eval(node.args[1])
               for node in calls if node.func.id == "StringStruct"}
    return fields, strings


def isolated_cli(filename):
    """Load just argparse code with every runtime dependency replaced."""
    modules, guards = {}, []
    for module_name, attributes in (
            ("bongo_engine", ("Bridge",)),
            ("bongo_pipe", ("TapPipe",)),
            ("bongo_proc", ("find_pid",)),
            ("bongo_timing", ("TapRhythm", "chest_name", "wait_text"))):
        module = types.ModuleType(module_name)
        for name in attributes:
            guard = Mock(name=name, side_effect=AssertionError(f"{name} must not run"))
            setattr(module, name, guard)
            guards.append(guard)
        modules[module_name] = module
    with patch.dict(sys.modules, modules):
        cli = load_script(f"_version_{filename}", TOOLS / f"{filename}.py")
    return cli, guards


class VersionTests(unittest.TestCase):
    def test_release_and_windows_version_match(self):
        self.assertEqual(V.__version__, "1.4.1")
        self.assertEqual(V.VERSION_INFO, (1, 4, 1, 0))
        self.assertEqual(".".join(map(str, V.VERSION_INFO[:3])), V.__version__)
        self.assertTrue(all(type(part) is int for part in V.VERSION_INFO))

    def test_version_module_needs_no_runtime_dependencies(self):
        forbidden = {name: None for name in (
            "keystone", "tkinter", "bongo_engine", "bongo_pipe", "bongo_proc",
            "bongo_core", "win32file", "win32pipe", "PyInstaller",
        )}
        with patch.dict(sys.modules, forbidden):
            version = load_script("_isolated_version", TOOLS / "bongo_version.py")
        self.assertEqual(version.__version__, V.__version__)
        self.assertEqual(version.VERSION_INFO, V.VERSION_INFO)

    def test_gui_title_uses_shared_version_without_importing_gui(self):
        tree = ast.parse((TOOLS / "bongo_gui.py").read_text(encoding="utf-8"))
        imported_names = {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == "bongo_version"
            for alias in node.names if alias.name == "__version__"
        }
        self.assertTrue(imported_names, "GUI must import the shared version")
        titles = [node.args[0] for node in ast.walk(tree)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and node.func.attr == "title" and node.args]
        version_titles = [title for title in titles
                          if any(isinstance(node, ast.Name) and node.id in imported_names
                                 for node in ast.walk(title))]
        self.assertTrue(version_titles, "GUI title must interpolate the shared version")
        self.assertTrue(any(isinstance(title, ast.JoinedStr) for title in version_titles))

    def test_root_resource_is_current_gui_mirror(self):
        text = (ROOT / "version_info.txt").read_text(encoding="utf-8")
        self.assertEqual(text, B.version_resource("gui"))
        fixed, strings = resource_metadata(text)
        self.assertEqual(fixed["filevers"], V.VERSION_INFO)
        self.assertEqual(strings["OriginalFilename"], f"bongo-gui-v{V.__version__}.exe")
        self.assertEqual(strings["CompanyName"], "Lvv")
        self.assertEqual(strings["LegalCopyright"], "By Lvv")


class CliVersionTests(unittest.TestCase):
    ENTRYPOINTS = (
        ("bongo_auto", "bongo-auto", "find_pid", "run"),
        ("bongo_autopick", "bongo-autopick", "game_running", "serve"),
    )

    def test_version_exits_successfully_before_lookup_and_runtime(self):
        for filename, prog, lookup_name, run_name in self.ENTRYPOINTS:
            with self.subTest(entrypoint=filename):
                cli, guards = isolated_cli(filename)
                output = io.StringIO()
                errors = io.StringIO()
                with patch.object(sys, "argv", [prog, "--version"]), \
                        patch.object(cli, lookup_name) as lookup, \
                        patch.object(cli, run_name) as run, \
                        contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), \
                        self.assertRaises(SystemExit) as exc:
                    cli.main()
                self.assertEqual(exc.exception.code, 0)
                self.assertEqual(output.getvalue(), f"{prog} {V.__version__}\n")
                self.assertEqual(errors.getvalue(), "")
                lookup.assert_not_called()
                run.assert_not_called()
                for guard in guards:
                    guard.assert_not_called()

    def test_help_describes_version_and_simulation_without_runtime(self):
        for filename, prog, lookup_name, run_name in self.ENTRYPOINTS:
            with self.subTest(entrypoint=filename):
                cli, guards = isolated_cli(filename)
                output = io.StringIO()
                with patch.object(sys, "argv", [prog, "--help"]), \
                        patch.object(cli, lookup_name) as lookup, \
                        patch.object(cli, run_name) as run, \
                        contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as exc:
                    cli.main()
                self.assertEqual(exc.exception.code, 0)
                help_text = " ".join(output.getvalue().split())
                self.assertIn("--version", help_text)
                self.assertIn("--simulate", help_text)
                self.assertIn("长期平均", help_text)
                self.assertIn("停顿", help_text)
                if filename == "bongo_autopick":
                    self.assertIn("--once 时立即发送", help_text)
                lookup.assert_not_called()
                run.assert_not_called()
                for guard in guards:
                    guard.assert_not_called()


class BuildVersionTests(unittest.TestCase):
    def test_all_generates_target_resources_and_versioned_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            review = root / "dist" / "review-2026-10-24"
            review.mkdir(parents=True)
            for name in ("bongo-auto.exe", "bongo-gui.exe"):
                (review / name).write_bytes(b"old review package")
            legacy_resource = root / "version_info.txt"
            legacy_resource.write_text("legacy resource", encoding="utf-8")
            with patch.object(B, "ROOT", root), \
                    patch.object(B, "verify_matchmaking"), \
                    patch.object(sys, "argv", ["build_exe.py", "all"]), \
                    patch.object(B.subprocess, "call", return_value=0) as call, \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(B.main(), 0)
            self.assertEqual(call.call_count, 2)
            resources = set()
            for key, invocation in zip(("cli", "gui"), call.call_args_list):
                with self.subTest(target=key):
                    command = invocation.args[0]
                    options = lambda flag: command[command.index(flag) + 1]
                    stem = "bongo-auto" if key == "cli" else "bongo-gui"
                    name = f"{stem}-v{V.__version__}"
                    build_dir = root / "build" / f"v{V.__version__}"
                    self.assertEqual(command[:3], [sys.executable, "-m", "PyInstaller"])
                    self.assertEqual(options("--name"), name)
                    self.assertEqual(Path(options("--distpath")), root / "dist" / f"v{V.__version__}")
                    self.assertEqual(Path(options("--workpath")), build_dir / "work")
                    self.assertEqual(Path(options("--specpath")), build_dir)
                    self.assertEqual(Path(options("--paths")), root / "tools")
                    self.assertIn("--onefile", command)
                    self.assertIn("--noconfirm", command)
                    self.assertIn("--clean", command)
                    self.assertIn("--console" if key == "cli" else "--windowed", command)
                    self.assertNotIn("--windowed" if key == "cli" else "--console", command)
                    self.assertEqual(Path(command[-1]), B.TARGETS[key]["entry"])
                    self.assertEqual(invocation.kwargs, {"cwd": root})
                    self.assertEqual(options("--collect-all"), "keystone")
                    self.assertEqual(Path(options("--icon")),
                                     root / "tools" / "assets" / "bongo_helper.ico")
                    expected_data = [str(root / "tools" / "managed" / name) + ";managed"
                                     for name in ("BongoMatchmaking.dll",
                                                  "BongoExchangeV5.dll",
                                                  "BongoArrange.dll",
                                                  "BongoChatV2.dll",
                                                  "BongoConsumable.dll",
                                                  "BongoPawPass.dll")]
                    if key == "gui":
                        expected_data.extend([
                            str(root / "tools" / "assets" / "bongo_helper.ico") + ";assets",
                            str(root / "tools" / "assets" / "bongo_helper_24.png") + ";assets",
                        ])
                    self.assertEqual([command[i + 1] for i, item in enumerate(command)
                                      if item == "--add-data"], expected_data)
                    self.assertEqual([command[i + 1] for i, item in enumerate(command)
                                      if item == "--hidden-import"],
                                     ["win32file", "win32pipe", "win32timezone"])
                    resource = Path(options("--version-file"))
                    resources.add(resource)
                    self.assertEqual(resource, build_dir / "version_info" / f"{name}.txt")
                    fixed, strings = resource_metadata(resource.read_text(encoding="utf-8"))
                    self.assertEqual(fixed["filevers"], V.VERSION_INFO)
                    self.assertEqual(fixed["prodvers"], V.VERSION_INFO)
                    windows_version = ".".join(map(str, V.VERSION_INFO))
                    self.assertEqual(strings["FileVersion"], windows_version)
                    self.assertEqual(strings["ProductVersion"], windows_version)
                    self.assertEqual(strings["InternalName"], name)
                    self.assertEqual(strings["OriginalFilename"], f"{name}.exe")
                    self.assertEqual(strings["CompanyName"], "Lvv")
                    self.assertEqual(strings["LegalCopyright"], "By Lvv")
                    self.assertIn("control panel" if key == "gui" else "client",
                                  strings["FileDescription"])
                    self.assertEqual(strings["ProductName"],
                                     "BongoCat Control Panel" if key == "gui" else "BongoCat Auto Client")
            self.assertEqual(len(resources), 2)
            self.assertEqual(legacy_resource.read_text(encoding="utf-8"), "legacy resource")
            for name in ("bongo-auto.exe", "bongo-gui.exe"):
                self.assertEqual((review / name).read_bytes(), b"old review package")

    def test_build_outputs_follow_shared_release_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(B, "ROOT", root), patch.object(B, "__version__", "2.3.4"), \
                    patch.object(B, "verify_matchmaking"), \
                    patch.object(B, "VERSION_INFO", (2, 3, 4, 0)), \
                    patch.object(B.subprocess, "call", return_value=5) as call, \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(B.build("gui"), 5)
            command = call.call_args.args[0]
            self.assertEqual(command[command.index("--name") + 1], "bongo-gui-v2.3.4")
            self.assertEqual(Path(command[command.index("--distpath") + 1]), root / "dist" / "v2.3.4")
            resource = Path(command[command.index("--version-file") + 1])
            fixed, strings = resource_metadata(resource.read_text(encoding="utf-8"))
            self.assertEqual(fixed["filevers"], (2, 3, 4, 0))
            self.assertEqual(fixed["prodvers"], (2, 3, 4, 0))
            self.assertEqual(strings["FileVersion"], "2.3.4.0")
            self.assertEqual(strings["OriginalFilename"], "bongo-gui-v2.3.4.exe")

    def test_default_builds_all_and_preserves_failure_status(self):
        with patch.object(sys, "argv", ["build_exe.py"]), \
                patch.object(B, "build", side_effect=[2, 1]) as build:
            self.assertEqual(B.main(), 3)
        self.assertEqual([invocation.args for invocation in build.call_args_list], [("cli",), ("gui",)])

    def test_single_target_does_not_build_other_target(self):
        for key in ("cli", "gui"):
            with self.subTest(target=key), patch.object(sys, "argv", ["build_exe.py", key]), \
                    patch.object(B, "build", return_value=0) as build:
                self.assertEqual(B.main(), 0)
            build.assert_called_once_with(key)


if __name__ == "__main__":
    unittest.main()
