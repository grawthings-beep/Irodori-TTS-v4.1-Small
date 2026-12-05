from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from drama import bootstrap, build_resources


class AssetVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        self.target = self.state / "assets" / "model.gguf"
        self.target.parent.mkdir()
        self.payload = b"verified test model"
        self.target.write_bytes(self.payload)
        self.asset = {
            "name": self.target.name,
            "bytes": len(self.payload),
            "sha256": hashlib.sha256(self.payload).hexdigest(),
        }
        self.state_patch = patch.object(bootstrap, "STATE", self.state)
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)

    def test_first_check_hashes_and_next_start_does_not_read_model(self):
        with patch.object(bootstrap, "sha256", wraps=bootstrap.sha256) as digest:
            bootstrap.download(self.asset)
            digest.assert_called_once_with(self.target)
        with patch.object(
            bootstrap, "sha256", side_effect=AssertionError("must reuse unchanged asset")
        ):
            self.assertEqual(bootstrap.download(self.asset), self.target)

    def test_explicit_full_verification_bypasses_receipt(self):
        bootstrap.download(self.asset)
        with patch.object(bootstrap, "sha256", wraps=bootstrap.sha256) as digest:
            bootstrap.download(self.asset, force_verify=True)
            digest.assert_called_once_with(self.target)

    def test_changed_file_is_not_trusted_even_at_the_same_size(self):
        bootstrap.download(self.asset)
        previous = self.target.stat()
        self.target.write_bytes(b"X" * len(self.payload))
        os.utime(self.target, ns=(previous.st_atime_ns, previous.st_mtime_ns + 1_000_000_000))
        with self.assertRaisesRegex(RuntimeError, "Checksum"):
            bootstrap.download(self.asset)

    def test_missing_or_corrupt_receipt_is_rebuilt_only_after_hashing(self):
        bootstrap.receipt_path(self.target).write_text("{broken", encoding="utf-8")
        with patch.object(bootstrap, "sha256", wraps=bootstrap.sha256) as digest:
            bootstrap.download(self.asset)
            digest.assert_called_once()
        self.assertEqual(
            json.loads(bootstrap.receipt_path(self.target).read_text())["sha256"],
            self.asset["sha256"],
        )

    def test_new_download_is_verified_once_then_reused(self):
        self.target.unlink()

        def download_fixture(url, partial, parallel):
            partial.write_bytes(self.payload)

        with (
            patch.object(bootstrap, "transfer", side_effect=download_fixture),
            patch.object(bootstrap, "sha256", wraps=bootstrap.sha256) as digest,
        ):
            bootstrap.download(self.asset)
            bootstrap.download(self.asset)
            self.assertEqual(digest.call_count, 1)

    def test_changed_expected_digest_invalidates_receipt(self):
        bootstrap.download(self.asset)
        with self.assertRaisesRegex(RuntimeError, "Checksum"):
            bootstrap.download({**self.asset, "sha256": "0" * 64})

    def test_interrupted_parallel_download_cannot_fall_back_to_sequential_append(self):
        partial = self.target.with_suffix(".part")
        partial.with_name(partial.name + ".aria2").write_bytes(b"control fixture")
        with (
            patch.object(bootstrap.shutil, "which", return_value=None),
            patch.object(bootstrap, "run") as run,
        ):
            with self.assertRaisesRegex(RuntimeError, "aria2"):
                bootstrap.transfer("https://example.invalid/model", partial, parallel=True)
            run.assert_not_called()


class BuildResourceTests(unittest.TestCase):
    def test_jobs_respect_memory_cpu_and_unknown_memory(self):
        gib = build_resources.GIB
        for cpus, memory, expected in (
            (16, 32 * gib, 8),
            (4, 16 * gib, 4),
            (16, 7 * gib, 2),
            (16, 2 * gib, 1),
            (1, 64 * gib, 1),
            (32, None, 2),
        ):
            with self.subTest(cpus=cpus, memory=memory):
                self.assertEqual(build_resources.choose_jobs(cpus, memory), expected)

    def test_container_limits_take_precedence_over_host_resources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "meminfo").write_text("MemAvailable: 134217728 kB\n")
            (root / "memory.max").write_text(str(8 * build_resources.GIB))
            (root / "memory.current").write_text(str(2 * build_resources.GIB))
            (root / "cpu.max").write_text("400000 100000")
            with patch.object(
                build_resources.os, "sched_getaffinity", return_value=set(range(32)), create=True
            ):
                cpus = build_resources.available_cpus(root)
            memory = build_resources.available_memory(root, root)
            self.assertEqual(cpus, 4)
            self.assertEqual(memory, 6 * build_resources.GIB)
            self.assertEqual(build_resources.choose_jobs(cpus, memory), 1)

    def test_download_page_cache_is_reclaimable_within_container_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "meminfo").write_text("MemAvailable: 134217728 kB\n")
            (root / "memory.max").write_text(str(16 * build_resources.GIB))
            (root / "memory.current").write_text(str(14 * build_resources.GIB))
            (root / "memory.stat").write_text(f"inactive_file {10 * build_resources.GIB}\n")
            memory = build_resources.available_memory(root, root)
            self.assertEqual(memory, 12 * build_resources.GIB)
            self.assertEqual(build_resources.choose_jobs(8, memory), 3)


if __name__ == "__main__":
    unittest.main()
