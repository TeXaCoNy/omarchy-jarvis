"""Run with python3 -I tests/test_install.py. No network or live desktop required."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class InstallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        spec = importlib.util.spec_from_file_location(
            "installer", Path(__file__).resolve().parents[1] / "scripts/install.py")
        self.i = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, HOME=tmp.name, XDG_DATA_HOME=""):
            spec.loader.exec_module(self.i)
        self.i.ROOT = self.home / "repo"
        for file in ("build/jarvis", "pkgbuild/jarvis.svg", "scripts/tts_worker.py",
                     "scripts/mic_worker.py", "scripts/jarvis-hook"):
            path = self.i.ROOT / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture")
        self.i.STATE.mkdir(parents=True)
        self.stage = self.home / "stage"
        self.stage.mkdir()
        self.lua = self.home / ".config/hypr/hyprland.lua"
        self.lua.parent.mkdir(parents=True)
        self.lua.write_text("original")
        self.hooks = self.home / ".gemini/config/hooks.json"
        self.hooks.parent.mkdir(parents=True)
        self.binary = self.home / ".local/bin/jarvis"

    def test_restore_and_edit_guard(self):
        self.i.install(self.stage, False, True, True)
        folder = next(self.i.STATE.glob("backup-*"))
        self.assertIn("jarvis-companion", self.hooks.read_text())
        installed = self.lua.read_text()
        self.lua.write_text("later edit")
        with self.assertRaises(ValueError):
            self.i.restore(folder)
        self.assertTrue(self.binary.exists())
        self.lua.write_text(installed)
        self.i.restore(folder)
        self.assertEqual(self.lua.read_text(), "original")
        self.assertFalse(self.hooks.exists())
        self.assertFalse(self.binary.exists())

    def test_failed_publish(self):
        publish = self.i.publish
        def fail(source, target):
            if target == self.hooks:
                raise OSError("simulated write failure")
            publish(source, target)
        with patch.object(self.i, "publish", fail), self.assertRaises(OSError):
            self.i.install(self.stage, False, True, True)
        self.assertEqual(self.lua.read_text(), "original")
        self.assertFalse(self.binary.exists())

    def test_invalid_hooks(self):
        self.hooks.write_text("{")
        with self.assertRaises(ValueError):
            self.i.install(self.stage, False, True, True)
        self.assertFalse(self.binary.exists())

    def test_bad_download(self):
        name = next(iter(self.i.MODELS))
        self.i.VOICES.mkdir()
        cached = self.i.VOICES / name
        cached.write_text("bad cache")
        (self.stage / name).write_text("bad download")
        with patch.object(self.i.subprocess, "run"), self.assertRaisesRegex(ValueError, "SHA-256"):
            self.i.install(self.stage, True, True, True)
        self.assertEqual(cached.read_text(), "bad cache")
        self.assertFalse(self.binary.exists())


if __name__ == "__main__":
    unittest.main()
