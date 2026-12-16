"""F-M6-16. Synthetic filesystem tests without a toolchain or target checkout."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from holon import trace


class TestTraceListings(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.pkg = self.root / "pkg"
        self.pkg.mkdir()
        (self.pkg / "source.py").write_bytes(b"x = 1\n")
        # Only the filesystem varies between snapshots.
        env = patch.object(trace, "env_of", return_value={"argv": []})
        env.start()
        self.addCleanup(env.stop)

    def record(self, directory):
        t = trace.Tracer(self.root, [])
        t.on_list(directory)
        data = t.snapshot()
        self.assertIn(directory.relative_to(self.root).as_posix(), data["listings"])
        return dict(data, version=trace.VERSION)

    def test_cache_creation_and_removal(self):
        for parent in (self.root, self.pkg):
            with self.subTest(parent=parent):
                cold = self.record(parent)
                cache = parent / "__pycache__"
                cache.mkdir()
                bytecode = parent / "source.pyc"
                bytecode.touch()
                self.assertIsNone(trace.check(self.root, cold))
                warm = self.record(parent)
                self.assertEqual(warm["listings"], cold["listings"])
                cache.rmdir()
                bytecode.unlink()
                self.assertIsNone(trace.check(self.root, warm))

    def test_ordinary_entries_in_both_directions(self):
        for name in ("extra.py", "__pycache__old", ".gitignore", "source.pyc.bak", "build", "traces"):
            with self.subTest(name=name):
                old = self.record(self.pkg)
                entry = self.pkg / name
                entry.touch()
                self.assertEqual(trace.check(self.root, old), "listing of pkg changed")
                new = self.record(self.pkg)
                entry.unlink()
                self.assertEqual(trace.check(self.root, new), "listing of pkg changed")

    def test_real_rename_amid_cache_churn(self):
        old = self.record(self.pkg)
        (self.pkg / "__pycache__").mkdir()
        (self.pkg / "source.py").rename(self.pkg / "other.py")
        self.assertEqual(trace.check(self.root, old), "listing of pkg changed")

    def test_missing_is_distinct_from_empty(self):
        directory = self.pkg / "empty"
        absent = self.record(directory)
        directory.mkdir()
        self.assertEqual(trace.check(self.root, absent), "listing of pkg/empty changed")
        empty = self.record(directory)
        directory.rmdir()
        self.assertEqual(trace.check(self.root, empty), "listing of pkg/empty changed")

    def test_child_paths_use_repository_relative_exclusions(self):
        # build/ is reserved at the repository root only.
        for directory in (self.root / "build", self.pkg / "build"):
            directory.mkdir()
            old = self.record(directory)
            (directory / "new.txt").touch()
            reason = trace.check(self.root, old)
            self.assertEqual(reason, None if directory.parent == self.root else "listing of pkg/build changed")

    def test_old_format_requires_a_fresh_recording(self):
        data = self.record(self.pkg)
        data["version"] = 2
        self.assertEqual(trace.check(self.root, data), "trace version")

    def test_round_trip_through_reusable(self):
        # Go through the writer and the public reuse check, not just the digest helper.
        lid = "L_synthetic"
        registry = self.root / "laws/T1/REGISTRY.json"
        record = self.root / ("results/T1/" + lid + ".json")
        for path in (registry, record):
            path.parent.mkdir(parents=True)
        registry.write_text(json.dumps({"statements": {lid: "abc"}}), encoding="utf-8")
        t = trace.Tracer(self.root, [])
        t.on_list(self.pkg)
        t.wrote(t.rel(record))
        record.write_text(json.dumps({"statement_hash": "abc"}), encoding="utf-8")
        self.assertEqual(t.flush(), 1)
        (self.pkg / "__pycache__").mkdir()
        self.assertEqual(trace.reusable(self.root, "T1", [lid]), {})
        (self.pkg / "more").mkdir()
        self.assertEqual(trace.reusable(self.root, "T1", [lid]), {lid: "listing of pkg changed"})
