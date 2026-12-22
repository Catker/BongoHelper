"""Verify default collection without importing any selected test modules."""
import configparser
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent.parent
OWN_TESTS = {
    "tools/test_core.py", "tools/test_engine.py", "tools/test_worker.py",
    "tools/test_pipe.py", "tools/test_cli.py", "tools/test_timing.py",
    "tools/test_autopick.py", "tools/test_collection.py", "tools/test_version.py",
    "tools/test_steam.py", "tools/test_tokens.py", "tools/test_matchmaking.py",
    "tools/test_exchange.py", "tools/test_arrange.py", "tools/test_chat.py",
    "tools/test_consumable.py", "tools/test_pawpass.py",
}


class CollectionTests(unittest.TestCase):
    def test_testpaths_are_existing_explicit_owned_files(self):
        config = configparser.ConfigParser()
        config.read(ROOT / "pytest.ini", encoding="utf-8")
        paths = config["pytest"]["testpaths"].split()
        self.assertEqual(set(paths), OWN_TESTS)
        self.assertEqual(len(paths), len(OWN_TESTS))
        for name in paths:
            self.assertTrue((ROOT / name).is_file(), name)
        third_party = ROOT / "tools" / "ida-pro-mcp"
        self.assertTrue(any(third_party.rglob("test_*.py")))
        self.assertFalse(any(name.startswith("tools/ida-pro-mcp/") for name in paths))

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is optional for unittest")
    def test_pytest_default_selection_excludes_third_party_without_importing_modules(self):
        import pytest

        selected = []

        class EmptyModule(pytest.Module):
            def collect(self):
                selected.append(self.path.resolve().relative_to(ROOT).as_posix())
                return []

        class Probe:
            @pytest.hookimpl(tryfirst=True)
            def pytest_pycollect_makemodule(self, module_path, parent):
                return EmptyModule.from_parent(parent, path=module_path)

        before = set(sys.modules)
        cwd = Path.cwd()
        # Run from the project root with no CLI paths, as users invoke pytest.
        # EmptyModule intercepts every module before it can import any tests.
        with patch.dict(os.environ, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": ""}):
            try:
                os.chdir(ROOT)
                status = pytest.main(["-c", str(ROOT / "pytest.ini"), "--collect-only",
                                      "--noconftest", "-p", "no:cacheprovider",
                                      "-p", "no:capture", "-p", "no:terminal"], plugins=[Probe()])
            finally:
                os.chdir(cwd)
        self.assertEqual(status, pytest.ExitCode.NO_TESTS_COLLECTED)
        self.assertEqual(set(selected), OWN_TESTS)
        self.assertEqual(len(selected), len(OWN_TESTS))
        imported_third_party = []
        for name in set(sys.modules) - before:
            filename = getattr(sys.modules.get(name), "__file__", None)
            if filename and "ida-pro-mcp" in str(filename).lower():
                imported_third_party.append(name)
        self.assertEqual(imported_third_party, [])


if __name__ == "__main__":
    unittest.main()
