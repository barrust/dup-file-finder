"""
Tests for deduper core functionality.
"""

import io
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest import mock

from dup_file_finder import cli, utils
from dup_file_finder.core import DuplicateFileFinder, DuplicateGroup


class TestDuplicateFileFinder(unittest.TestCase):
    """Test cases for DuplicateFileFinder class."""

    def setUp(self):
        """Set up test fixtures."""
        tmp = tempfile.mkdtemp()
        # The library stores resolved paths; resolve here too (macOS /var -> /private/var, Windows 8.3 names)
        self.test_dir = Path(tmp).resolve()
        self.scan_dir = self.test_dir / "scan"
        os.makedirs(self.scan_dir, exist_ok=True)
        self.db_path = os.path.join(self.test_dir, "test.db")
        self.finder = DuplicateFileFinder(db_path=self.db_path)

    def tearDown(self):
        """Clean up test fixtures."""
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_init_database(self):
        """Test database initialization."""
        self.assertTrue(os.path.exists(self.db_path))

    def test_calculate_file_hash(self):
        """Test file hash calculation."""
        # Create a test file
        test_file = os.path.join(self.test_dir, "test.txt")
        with open(test_file, "w") as f:
            f.write("Hello, World!")

        # Calculate hash
        hash_val = utils.calculate_hash(test_file)

        # Hash should be non-empty and consistent
        self.assertTrue(len(hash_val) > 0)
        hash_val2 = utils.calculate_hash(test_file)
        self.assertEqual(hash_val, hash_val2)

    def test_scan_directory(self):
        """Test directory scanning."""
        # Create test files in a subdirectory to avoid scanning the db
        test_file1 = self.scan_dir / "file1.txt"
        test_file2 = self.scan_dir / "file2.txt"

        with open(test_file1, "w") as f:
            f.write("Content 1")
        with open(test_file2, "w") as f:
            f.write("Content 2")

        # Scan directory
        count = self.finder.scan_directory(self.scan_dir, recursive=False)

        # Should have scanned both files
        self.assertEqual(count, 2)

    def test_find_no_duplicates(self):
        """Test finding duplicates when none exist."""
        # Create unique files
        test_file1 = self.scan_dir / "file1.txt"
        test_file2 = self.scan_dir / "file2.txt"

        with open(test_file1, "w") as f:
            f.write("Content 1")
        with open(test_file2, "w") as f:
            f.write("Content 2")

        self.finder.scan_directory(self.scan_dir, recursive=False)
        duplicates = self.finder.find_duplicates()

        self.assertEqual(len(duplicates), 0)

    def test_find_duplicates(self):
        """Test finding duplicate files."""
        # Create duplicate files
        test_file1 = self.scan_dir / "file1.txt"
        test_file2 = self.scan_dir / "file2.txt"

        content = "Duplicate content"
        with open(test_file1, "w") as f:
            f.write(content)
        with open(test_file2, "w") as f:
            f.write(content)

        self.finder.scan_directory(self.scan_dir, recursive=False)
        duplicates = self.finder.find_duplicates()

        # Should find one group of duplicates
        self.assertEqual(len(duplicates), 1)

        # Should have both files in the group
        for _, files in duplicates.items():
            self.assertEqual(len(files), 2)

    def test_delete_duplicates_dry_run(self):
        """Test deleting duplicates in dry run mode."""
        # Create duplicate files
        test_file1 = self.scan_dir / "file1.txt"
        test_file2 = self.scan_dir / "file2.txt"

        content = "Duplicate content"
        with open(test_file1, "w") as f:
            f.write(content)
        with open(test_file2, "w") as f:
            f.write(content)

        self.finder.scan_directory(self.scan_dir, recursive=False)
        deleted = self.finder.delete_duplicates(keep_first=True, dry_run=True)

        # Should report one file to delete
        self.assertEqual(len(deleted), 1)

        # Both files should still exist
        self.assertTrue(os.path.exists(test_file1))
        self.assertTrue(os.path.exists(test_file2))

    def test_delete_duplicates_for_real(self):
        """Test actually deleting duplicate files."""
        # Create duplicate files
        test_file1 = self.scan_dir / "file1.txt"
        test_file2 = self.scan_dir / "file2.txt"

        content = "Duplicate content"
        with open(test_file1, "w") as f:
            f.write(content)
        with open(test_file2, "w") as f:
            f.write(content)

        self.finder.scan_directory(self.scan_dir, recursive=False)
        deleted = self.finder.delete_duplicates(keep_first=True, dry_run=False)

        # Should delete one file
        self.assertEqual(len(deleted), 1)

        # One file should be deleted, one should remain
        files_exist = [os.path.exists(test_file1), os.path.exists(test_file2)]
        self.assertEqual(sum(files_exist), 1)

    def test_get_statistics(self):
        """Test statistics gathering."""
        # Create test files in a subdirectory to avoid scanning the db
        test_file1 = self.scan_dir / "file1.txt"
        test_file2 = self.scan_dir / "file2.txt"
        test_file3 = self.scan_dir / "file3.txt"

        with open(test_file1, "w") as f:
            f.write("Content 1")
        with open(test_file2, "w") as f:
            f.write("Content 1")  # Duplicate of file1
        with open(test_file3, "w") as f:
            f.write("Content 2")

        self.finder.scan_directory(self.scan_dir, recursive=False)
        stats = self.finder.get_statistics()

        self.assertEqual(stats["total_files"], 3)
        self.assertEqual(stats["duplicate_files"], 2)
        self.assertEqual(stats["unique_files"], 1)
        self.assertEqual(stats["duplicate_groups"], 1)

    def test_recursive_scan(self):
        """Test recursive directory scanning."""
        # Create nested directory structure in a subdirectory to avoid scanning the db
        subdir = self.scan_dir / "subdir"
        os.makedirs(subdir)

        test_file1 = self.scan_dir / "file1.txt"
        test_file2 = subdir / "file2.txt"

        with open(test_file1, "w") as f:
            f.write("Content")
        with open(test_file2, "w") as f:
            f.write("Content")

        count = self.finder.scan_directory(self.scan_dir, recursive=True)

        # Should scan both files
        self.assertEqual(count, 2)

    def test_clear_database(self):
        """Test clearing the database."""
        # Create and scan files
        test_file = self.scan_dir / "file.txt"
        with open(test_file, "w") as f:
            f.write("Content")

        self.finder.scan_directory(self.scan_dir, recursive=False)
        stats_before = self.finder.get_statistics()
        self.assertGreater(stats_before["total_files"], 0)

        # Clear database
        self.finder.clear_database()
        stats_after = self.finder.get_statistics()
        self.assertEqual(stats_after["total_files"], 0)

    def test_file_extension_storage(self):
        """Test that file extensions are stored correctly."""
        # Create test files with different extensions
        test_file1 = self.scan_dir / "doc.txt"
        test_file2 = self.scan_dir / "image.jpg"
        test_file3 = self.scan_dir / "noext"

        with open(test_file1, "w") as f:
            f.write("text")
        with open(test_file2, "w") as f:
            f.write("img")
        with open(test_file3, "w") as f:
            f.write("data")

        self.finder.scan_directory(self.scan_dir, recursive=False)

        # Get statistics by extension
        ext_stats = self.finder.get_statistics_by_extension()

        # Should have 3 different extensions (including empty for noext)
        self.assertGreaterEqual(len(ext_stats), 2)

        # Check that .txt and .jpg are present
        self.assertIn(".txt", ext_stats)
        self.assertIn(".jpg", ext_stats)

        # Check counts
        self.assertEqual(ext_stats[".txt"]["count"], 1)
        self.assertEqual(ext_stats[".jpg"]["count"], 1)

    def test_recursive_scan_finds_subdir_files(self):
        """Test recursive scan finds files in subdirectories."""
        root = self.scan_dir / "root"
        sub = root / "subdir"
        os.makedirs(sub)
        file1 = root / "file1.txt"
        file2 = sub / "file2.txt"
        with open(file1, "w") as f:
            f.write("hello")
        with open(file2, "w") as f:
            f.write("world")

        res = self.finder.scan_directory(root, recursive=True)
        self.assertEqual(res, 2)
        scanned_files = self.finder.get_scanned_files()
        self.assertTrue(
            any(str(sub) in path for path in scanned_files),
            "Recursive scan should find files in subdirectories",
        )

    def test_non_recursive_scan_excludes_subdir_files(self):
        """Test non-recursive scan does not find files in subdirectories."""
        root = self.scan_dir / "root"
        sub = root / "subdir"
        os.makedirs(sub)
        file1 = root / "file1.txt"
        file2 = sub / "file2.txt"
        with open(file1, "w") as f:
            f.write("hello")
        with open(file2, "w") as f:
            f.write("world")

        res = self.finder.scan_directory(root, recursive=False)
        self.assertEqual(res, 1)
        scanned_files = self.finder.get_scanned_files()
        self.assertTrue(
            all(str(sub) not in path for path in scanned_files),
            "Non-recursive scan should not find files in subdirectories",
        )

    def test_scan_directory_with_extensions(self):
        """Test scanning directory with specific extensions."""
        # Create files with different extensions
        (self.scan_dir / "file1.txt").write_text("hello")
        (self.scan_dir / "file2.jpg").write_text("world")
        (self.scan_dir / "file3.txt").write_text("foo")
        (self.scan_dir / "file4.png").write_text("bar")
        (self.scan_dir / "file5.md").write_text("baz")
        # Only scan for .txt and .md files
        scanned = self.finder.scan_directory(self.scan_dir, extensions=[".txt", ".md"])
        # Should only count files with .txt or .md extension
        self.assertEqual(scanned, 3)  # All files are scanned, but only .txt/.md are stored

        scanned_files = set(self.finder.get_scanned_files())
        expected = {str(self.scan_dir / "file1.txt"), str(self.scan_dir / "file3.txt"), str(self.scan_dir / "file5.md")}
        self.assertEqual(scanned_files, expected)

    def test_scan_directory_ignore_hidden(self):
        # Create visible and hidden files
        (self.scan_dir / "visible1.txt").write_text("a")
        (self.scan_dir / ".hidden1.txt").write_text("b")
        (self.scan_dir / "visible2.txt").write_text("c")
        (self.scan_dir / ".hidden2.txt").write_text("d")

        finder = DuplicateFileFinder(db_path=self.test_dir / "test_ignore_hidden.db", ignore_hidden=True)
        scanned = finder.scan_directory(self.scan_dir)
        # Only visible files should be scanned
        self.assertEqual(scanned, 2)

        scanned_files = set(finder.get_scanned_files())
        expected = {str(self.scan_dir / "visible1.txt"), str(self.scan_dir / "visible2.txt")}
        self.assertEqual(scanned_files, expected)

    def test_scan_directory_include_hidden(self):
        # Create visible and hidden files
        (self.scan_dir / "visible1.txt").write_text("a")
        (self.scan_dir / ".hidden1.txt").write_text("b")

        finder = DuplicateFileFinder(db_path=self.test_dir / "test_include_hidden.db", ignore_hidden=False)
        scanned = finder.scan_directory(self.scan_dir)
        # Both visible and hidden files should be scanned
        self.assertEqual(scanned, 2)

        scanned_files = set(finder.get_scanned_files())
        expected = {str(self.scan_dir / "visible1.txt"), str(self.scan_dir / ".hidden1.txt")}
        self.assertEqual(scanned_files, expected)


class TestDuplicateGroup(unittest.TestCase):
    """Test cases for DuplicateGroup class."""

    def setUp(self):
        # Create three temp files with the same content
        self.temp_dir = tempfile.mkdtemp()
        self.file_paths = []
        self.content = b"duplicate content"
        for i in range(3):
            file_path = os.path.join(self.temp_dir, f"file{i}.txt")
            with open(file_path, "wb") as f:
                f.write(self.content)
            self.file_paths.append(file_path)
        self.file_size = len(self.content)
        self.addCleanup(lambda: shutil.rmtree(self.temp_dir, ignore_errors=True))

    def tearDown(self):
        # Remove any files that may still exist
        for path in self.file_paths:
            if os.path.exists(path):
                os.remove(path)

    def test_len_and_iter(self):
        group = DuplicateGroup(hash_="dummyhash", file_size=self.file_size, file_paths=self.file_paths)
        self.assertEqual(len(group), 3)
        self.assertEqual(list(group), self.file_paths)

    def test_total_and_wasted_size(self):
        group = DuplicateGroup(hash_="dummyhash", file_size=self.file_size, file_paths=self.file_paths)
        self.assertEqual(group.total_size(), self.file_size * 3)
        self.assertEqual(group.wasted_space(), self.file_size * 2)

    def test_delete_duplicates_dry_run(self):
        group = DuplicateGroup(hash_="dummyhash", file_size=self.file_size, file_paths=self.file_paths)
        keep_path = self.file_paths[0]
        deleted = group.delete_duplicates(keep_path, dry_run=True)
        self.assertEqual(set(deleted), set(self.file_paths) - {keep_path})
        # Files should still exist
        for path in self.file_paths:
            self.assertTrue(os.path.exists(path))

    def test_delete_duplicates_real(self):
        group = DuplicateGroup(hash_="dummyhash", file_size=self.file_size, file_paths=self.file_paths)
        keep_path = self.file_paths[0]
        deleted = group.delete_duplicates(keep_path, dry_run=False)
        self.assertEqual(set(deleted), set(self.file_paths) - {keep_path})
        # Only keep_path should exist
        for path in self.file_paths:
            if path == keep_path:
                self.assertTrue(os.path.exists(path))
            else:
                self.assertFalse(os.path.exists(path))

    def test_delete_duplicates_by_idx(self):
        group = DuplicateGroup(hash_="dummyhash", file_size=self.file_size, file_paths=self.file_paths)
        deleted = group.delete_duplicates_alt(1, dry_run=True)
        self.assertEqual(set(deleted), set(self.file_paths) - {self.file_paths[1]})

    def test_delete_all_duplicates(self):
        group = DuplicateGroup(hash_="dummyhash", file_size=self.file_size, file_paths=self.file_paths)
        deleted = group.delete_duplicates(keep_path=None, dry_run=True)
        self.assertEqual(set(deleted), set(self.file_paths))
        # Real delete
        deleted_real = group.delete_duplicates(keep_path=None, dry_run=False)
        self.assertEqual(set(deleted_real), set(self.file_paths))
        for path in self.file_paths:
            self.assertFalse(os.path.exists(path))

    def test_delete_duplicates_unknown_keep_path(self):
        group = DuplicateGroup(hash_="dummyhash", file_size=self.file_size, file_paths=self.file_paths)
        for keep_path in (0, os.path.join(self.temp_dir, "other.txt")):
            with self.assertRaises(ValueError):
                group.delete_duplicates(keep_path, dry_run=False)
        for path in self.file_paths:
            self.assertTrue(os.path.exists(path))

    def test_repr_and_getitem(self):
        group = DuplicateGroup(hash_="dummyhash", file_size=self.file_size, file_paths=self.file_paths)
        self.assertIn("DuplicateGroup", repr(group))
        self.assertEqual(group[0], self.file_paths[0])
        self.assertEqual(group[1], self.file_paths[1])

    def test_immutable_attributes(self):
        group = DuplicateGroup(hash_="dummyhash", file_size=self.file_size, file_paths=self.file_paths)
        with self.assertRaises(FrozenInstanceError):
            group.hash_ = "newhash"
        with self.assertRaises(FrozenInstanceError):
            group.file_size = 1234
        with self.assertRaises(FrozenInstanceError):
            group.file_paths = []
        with self.assertRaises(FrozenInstanceError):
            group.file_paths = sorted(self.file_paths)
        with self.assertRaises(AttributeError):
            group.file_paths.append("newfile.txt")


class TestUtils(unittest.TestCase):
    """Test cases for utility functions."""

    def setUp(self):
        """Set up test fixtures."""
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        """Clean up test fixtures."""
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_format_size(self):
        self.assertEqual(utils.format_size(500), "500.00 B")
        self.assertEqual(utils.format_size(2048), "2.00 KB")
        self.assertEqual(utils.format_size(5 * 1024**2), "5.00 MB")
        self.assertEqual(utils.format_size(3 * 1024**3), "3.00 GB")
        self.assertEqual(utils.format_size(7 * 1024**4), "7.00 TB")

    def test_calculate_hash(self):
        # Create a test file
        test_file = os.path.join(self.test_dir, "test.txt")
        content = b"Hello, World! " * 1000  # Large enough content
        self.assertEqual(len(content), 14000)
        with open(test_file, "wb") as f:
            f.write(content)

        md5_hash = utils.calculate_hash(test_file, algorithm="md5")
        sha256_hash = utils.calculate_hash(test_file, algorithm="sha256")

        expected_md5 = "9764d617387e33b0a3fd00610d2655b7"
        expected_sha256 = "8b7d116691afca5fc487dcf2959825c88a7b18b1fe560c5ca8b2729acb5ca67a"

        self.assertEqual(md5_hash, expected_md5)
        self.assertEqual(sha256_hash, expected_sha256)

    def test_calculate_partial_hash(self):
        # Create a test file
        test_file = os.path.join(self.test_dir, "test.txt")
        content = b"Hello, World! " * 1000  # Large enough content
        self.assertEqual(len(content), 14000)
        with open(test_file, "wb") as f:
            f.write(content)

        partial_md5 = utils.calculate_partial_hash(test_file, algorithm="md5", num_bytes=8192)
        partial_sha256 = utils.calculate_partial_hash(test_file, algorithm="sha256", num_bytes=8192)

        expected_partial_md5 = "c5474eaa2ffba4b52988f6032f97cf96"
        expected_partial_sha256 = "2cc7cc023318cd1cb4e356dcc13354e1c60bf474e7a4a380bc94db520569c10b"
        self.assertEqual(partial_md5, expected_partial_md5)
        self.assertEqual(partial_sha256, expected_partial_sha256)

    def test_safe_remove(self):
        # Create a test file
        test_file = os.path.join(self.test_dir, "test.txt")
        with open(test_file, "w") as f:
            f.write("To be deleted")

        # File should exist
        self.assertTrue(os.path.exists(test_file))

        # Remove the file
        result = utils.safe_remove(test_file)
        self.assertTrue(result)
        self.assertFalse(os.path.exists(test_file))

        # Try removing a non-existent file
        result_nonexistent = utils.safe_remove(test_file)
        self.assertFalse(result_nonexistent)


class _TrackedConnection:
    """Wraps a sqlite3 connection and records whether it was closed."""

    def __init__(self, conn):
        self._conn = conn
        self.closed = False
        self.commits = 0

    def close(self):
        self.closed = True
        self._conn.close()

    def commit(self):
        self.commits += 1
        self._conn.commit()

    def __getattr__(self, name):
        return getattr(self._conn, name)


class TestConnectionsClosed(unittest.TestCase):
    """Database connections are closed even when an operation stops early."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)
        self.scan_dir = self.test_dir / "scan"
        self.scan_dir.mkdir()
        for name in ("a.txt", "b.txt"):
            (self.scan_dir / name).write_text("same")
        self.finder = DuplicateFileFinder(db_path=self.test_dir / "test.db")
        self.finder.scan_directory(self.scan_dir)

        self.connections = []
        real_connect = sqlite3.connect

        def tracked_connect(*args, **kwargs):
            conn = _TrackedConnection(real_connect(*args, **kwargs))
            self.connections.append(conn)
            return conn

        patcher = mock.patch("dup_file_finder.core.sqlite3.connect", side_effect=tracked_connect)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_all_closed(self):
        self.assertTrue(self.connections)
        self.assertTrue(all(c.closed for c in self.connections))

    def test_scan_directory_error(self):
        with (
            mock.patch("dup_file_finder.core.calculate_partial_hash", side_effect=RuntimeError("boom")),
            self.assertRaises(RuntimeError),
        ):
            self.finder.scan_directory(self.scan_dir)
        self.assert_all_closed()

    def test_get_scanned_files_not_exhausted(self):
        files = self.finder.get_scanned_files()
        next(files)
        files.close()
        self.assert_all_closed()


class TestHashSettings(unittest.TestCase):
    """The configured algorithm and partial hash size are used and stay consistent per database."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)
        self.scan_dir = self.test_dir / "scan"
        self.scan_dir.mkdir()
        self.db_path = self.test_dir / "test.db"

    def test_algorithm_is_used(self):
        for name in ("a.txt", "b.txt"):
            (self.scan_dir / name).write_text("same")
        finder = DuplicateFileFinder(db_path=self.db_path, algorithm="md5")
        finder.scan_directory(self.scan_dir)
        hashes = list(finder.find_duplicates())
        self.assertEqual(hashes, [utils.calculate_hash(self.scan_dir / "a.txt", algorithm="md5")])
        self.assertEqual(len(hashes[0]), 32)

    def test_partial_hash_size_is_used(self):
        # Same size and same first 4 bytes, different afterwards: only a 4-byte partial hash collides
        (self.scan_dir / "a.txt").write_text("samea")
        (self.scan_dir / "b.txt").write_text("sameb")
        finder = DuplicateFileFinder(db_path=self.db_path, partial_hash_size=4)
        finder.scan_directory(self.scan_dir)
        with closing(sqlite3.connect(self.db_path)) as conn:
            full_hashes = conn.execute("SELECT COUNT(*) FROM files WHERE hash IS NOT NULL").fetchone()[0]
        self.assertEqual(full_hashes, 2)
        self.assertEqual(finder.find_duplicates(), {})

    def test_reopen_with_different_settings(self):
        DuplicateFileFinder(db_path=self.db_path)
        with self.assertRaisesRegex(ValueError, "algorithm"):
            DuplicateFileFinder(db_path=self.db_path, algorithm="md5")
        with self.assertRaisesRegex(ValueError, "partial_hash_size"):
            DuplicateFileFinder(db_path=self.db_path, partial_hash_size=4)
        DuplicateFileFinder(db_path=self.db_path)  # same settings are fine

    def test_database_without_settings_assumes_old_defaults(self):
        # Databases from older versions have files but no settings; they were always hashed with sha256 / 8 KB
        (self.scan_dir / "a.txt").write_text("a")
        DuplicateFileFinder(db_path=self.db_path).scan_directory(self.scan_dir)
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("DROP TABLE settings")
            conn.commit()
        with self.assertRaisesRegex(ValueError, "algorithm"):
            DuplicateFileFinder(db_path=self.db_path, algorithm="md5")

    def test_unknown_algorithm(self):
        with self.assertRaisesRegex(ValueError, "sha1"):
            DuplicateFileFinder(db_path=self.db_path, algorithm="sha1")

    def test_none_uses_database_settings(self):
        DuplicateFileFinder(db_path=self.db_path, algorithm="md5", partial_hash_size=4)
        finder = DuplicateFileFinder(db_path=self.db_path, algorithm=None, partial_hash_size=None)
        self.assertEqual((finder.algorithm, finder.partial_hash_size), ("md5", 4))

    def test_none_on_new_database_uses_defaults(self):
        finder = DuplicateFileFinder(db_path=self.db_path, algorithm=None, partial_hash_size=None)
        self.assertEqual((finder.algorithm, finder.partial_hash_size), ("sha256", 8192))
        # and they are stored, so a later explicit md5 is a mismatch
        with self.assertRaisesRegex(ValueError, "algorithm"):
            DuplicateFileFinder(db_path=self.db_path, algorithm="md5")

    def test_none_mixed_with_explicit(self):
        DuplicateFileFinder(db_path=self.db_path, algorithm="md5", partial_hash_size=4)
        finder = DuplicateFileFinder(db_path=self.db_path, algorithm="md5", partial_hash_size=None)
        self.assertEqual(finder.partial_hash_size, 4)
        with self.assertRaisesRegex(ValueError, "algorithm"):
            DuplicateFileFinder(db_path=self.db_path, algorithm="sha256", partial_hash_size=None)


class TestFullHashErrors(unittest.TestCase):
    """Errors while computing full hashes are recorded, not hidden."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)
        self.scan_dir = self.test_dir / "scan"
        self.scan_dir.mkdir()
        for name in ("a.txt", "b.txt"):
            (self.scan_dir / name).write_text("same")
        self.db_path = self.test_dir / "test.db"
        self.finder = DuplicateFileFinder(db_path=self.db_path)
        self.unreadable = self.scan_dir / "b.txt"
        real_hash = utils.calculate_hash

        def fail_for_b(file_path, *args, **kwargs):
            if Path(file_path) == self.unreadable:
                raise self.error
            return real_hash(file_path, *args, **kwargs)

        patcher = mock.patch("dup_file_finder.core.calculate_hash", side_effect=fail_for_b)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_os_error_is_logged(self):
        self.error = PermissionError("denied")
        self.finder.scan_directory(self.scan_dir)
        with closing(sqlite3.connect(self.db_path)) as conn:
            rows = conn.execute("SELECT path, error_type FROM unreadable_files").fetchall()
        self.assertEqual(rows, [(str(self.unreadable), "PermissionError")])
        self.assertEqual(self.finder.find_duplicates(), {})

    def test_other_errors_propagate(self):
        self.error = RuntimeError("bug")
        with self.assertRaises(RuntimeError):
            self.finder.scan_directory(self.scan_dir)


class TestScanInputs(unittest.TestCase):
    """scan_directory normalizes and validates its arguments."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)
        self.scan_dir = self.test_dir / "scan"
        self.scan_dir.mkdir()
        (self.scan_dir / "a.txt").write_text("a")
        self.finder = DuplicateFileFinder(db_path=self.test_dir / "test.db")

    def test_expands_user(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.test_dir), "USERPROFILE": str(self.test_dir)}):
            self.assertEqual(self.finder.scan_directory("~/scan"), 1)
        self.assertEqual(list(self.finder.get_scanned_files()), [str(self.scan_dir / "a.txt")])

    def test_missing_directory(self):
        with self.assertRaises(FileNotFoundError):
            self.finder.scan_directory(self.test_dir / "missing")

    def test_not_a_directory(self):
        with self.assertRaises(NotADirectoryError):
            self.finder.scan_directory(self.scan_dir / "a.txt")

    def test_extensions_are_case_insensitive(self):
        self.assertEqual(self.finder.scan_directory(self.scan_dir, extensions=[".TXT"]), 1)

    def test_skipped_files_do_not_commit(self):
        for i in range(20):
            (self.scan_dir / f"skip{i}.bin").write_text(str(i))
        connections = []
        real_connect = sqlite3.connect

        def tracked_connect(*args, **kwargs):
            conn = _TrackedConnection(real_connect(*args, **kwargs))
            connections.append(conn)
            return conn

        with mock.patch("dup_file_finder.core.sqlite3.connect", side_effect=tracked_connect):
            self.finder.scan_directory(self.scan_dir, extensions=[".txt"])
        # one commit after the files, one after the full hashes; none per skipped file
        self.assertEqual(sum(c.commits for c in connections), 2)


class TestCliErrors(unittest.TestCase):
    """The CLI reports bad input as an error message, not a traceback."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)
        self.db_path = str(self.test_dir / "test.db")

    def run_cli(self, *args):
        stderr = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["dupFileFinder", "--db", self.db_path, *args]),
            redirect_stderr(stderr),
            self.assertRaises(SystemExit) as ctx,
        ):
            cli.main()
        return ctx.exception.code, stderr.getvalue()

    def test_scan_missing_directory(self):
        code, err = self.run_cli("scan", str(self.test_dir / "missing"))
        self.assertEqual(code, 1)
        self.assertIn("missing", err)

    def test_database_settings_mismatch(self):
        DuplicateFileFinder(db_path=self.db_path, algorithm="md5")
        code, err = self.run_cli("--algorithm", "sha256", "stats")
        self.assertEqual(code, 1)
        self.assertIn("algorithm=md5", err)


class TestRescan(unittest.TestCase):
    """Rescanning a directory drops files that no longer exist, and nothing else."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)
        self.dir1 = self.test_dir / "dir1"
        self.dir2 = self.test_dir / "dir2"
        for d in (self.dir1, self.dir2):
            d.mkdir()
            (d / "a.txt").write_text("same")
            (d / "b.txt").write_text("same")
        (self.dir1 / "c.jpg").write_text("jpg")
        self.finder = DuplicateFileFinder(db_path=self.test_dir / "test.db")
        self.finder.scan_directory(self.dir1)
        self.finder.scan_directory(self.dir2)

    def test_deleted_file_is_dropped(self):
        (self.dir1 / "b.txt").unlink()
        self.finder.scan_directory(self.dir1)
        self.assertNotIn(str(self.dir1 / "b.txt"), set(self.finder.get_scanned_files()))
        paths = {p for group in self.finder.find_duplicates().values() for p in group}
        self.assertEqual(paths, {str(self.dir1 / "a.txt"), str(self.dir2 / "a.txt"), str(self.dir2 / "b.txt")})

    def test_other_directories_are_kept(self):
        (self.dir2 / "b.txt").unlink()
        self.finder.scan_directory(self.dir1)
        self.assertIn(str(self.dir2 / "b.txt"), set(self.finder.get_scanned_files()))

    def test_filtered_out_files_are_kept(self):
        self.finder.scan_directory(self.dir1, extensions=[".txt"])
        self.assertIn(str(self.dir1 / "c.jpg"), set(self.finder.get_scanned_files()))


class TestHiddenDirectories(unittest.TestCase):
    """ignore_hidden skips hidden directories as well as hidden files."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)
        self.scan_dir = self.test_dir / "scan"
        for sub in ("visible", ".hidden"):
            (self.scan_dir / sub).mkdir(parents=True)
            (self.scan_dir / sub / "file.txt").write_text(sub)
        self.db_path = self.test_dir / "test.db"

    def test_hidden_directory_skipped(self):
        finder = DuplicateFileFinder(db_path=self.db_path, ignore_hidden=True)
        self.assertEqual(finder.scan_directory(self.scan_dir), 1)
        self.assertEqual(list(finder.get_scanned_files()), [str(self.scan_dir / "visible" / "file.txt")])

    def test_hidden_directory_included_by_default(self):
        finder = DuplicateFileFinder(db_path=self.db_path)
        self.assertEqual(finder.scan_directory(self.scan_dir), 2)

    def test_explicit_hidden_root_is_scanned(self):
        finder = DuplicateFileFinder(db_path=self.db_path, ignore_hidden=True)
        self.assertEqual(finder.scan_directory(self.scan_dir / ".hidden"), 1)


class TestVerifyBeforeDelete(unittest.TestCase):
    """Files changed since the scan are not deleted."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)
        scan_dir = self.test_dir / "scan"
        scan_dir.mkdir()
        self.a, self.b, self.c = (scan_dir / name for name in ("a.txt", "b.txt", "c.txt"))
        for path in (self.a, self.b, self.c):
            path.write_text("same")
        self.finder = DuplicateFileFinder(db_path=self.test_dir / "test.db")
        self.finder.scan_directory(scan_dir)

    def test_changed_candidate_is_kept(self):
        self.b.write_text("edited")
        deleted = self.finder.delete_duplicates(keep_first=True, dry_run=False)
        self.assertEqual(deleted, [str(self.c)])
        self.assertTrue(self.a.exists())
        self.assertEqual(self.b.read_text(), "edited")
        self.assertFalse(self.c.exists())

    def test_changed_kept_file_skips_group(self):
        # a is the copy that would be kept; if it changed, deleting b and c would lose the content
        self.a.write_text("edited")
        self.assertEqual(self.finder.delete_duplicates(keep_first=True, dry_run=False), [])
        for path in (self.a, self.b, self.c):
            self.assertTrue(path.exists())

    def test_dry_run_matches(self):
        self.b.write_text("edited")
        self.assertEqual(self.finder.delete_duplicates(keep_first=True, dry_run=True), [str(self.c)])

    def test_group_from_finder(self):
        (group,) = self.finder.get_duplicate_groups()
        self.b.write_text("edited")
        self.assertEqual(group.delete_duplicates_alt(0, dry_run=False), [str(self.c)])
        self.assertEqual(self.b.read_text(), "edited")

    def test_missing_file_is_skipped(self):
        self.b.unlink()
        self.assertEqual(self.finder.delete_duplicates(keep_first=True, dry_run=True), [str(self.c)])

    def test_hash_collision_is_not_deleted(self):
        # Simulate two different files with the same hash (MD5 collisions can be crafted on purpose)
        scan_dir = self.test_dir / "collision"
        scan_dir.mkdir()
        (scan_dir / "x.bin").write_bytes(b"content one")
        (scan_dir / "y.bin").write_bytes(b"content two")
        finder = DuplicateFileFinder(db_path=self.test_dir / "collision.db", algorithm="md5")
        with (
            mock.patch("dup_file_finder.core.calculate_partial_hash", return_value="0" * 32),
            mock.patch("dup_file_finder.core.calculate_hash", return_value="0" * 32),
        ):
            finder.scan_directory(scan_dir)
            self.assertEqual(len(finder.find_duplicates()), 1)
            self.assertEqual(finder.delete_duplicates(keep_first=True, dry_run=False), [])
        self.assertEqual((scan_dir / "y.bin").read_bytes(), b"content two")

    def replace_with_symlink(self, path, target):
        path.unlink()
        try:
            path.symlink_to(target)
        except OSError as e:  # e.g. Windows without symlink privileges
            self.skipTest(f"cannot create symlinks: {e}")

    def test_kept_file_replaced_by_symlink(self):
        # a now points at b; deleting b (and c) would leave a dangling link and no copy of the content
        self.replace_with_symlink(self.a, self.b)
        self.assertEqual(self.finder.delete_duplicates(keep_first=True, dry_run=False), [])
        self.assertEqual(self.a.read_text(), "same")
        self.assertTrue(self.c.exists())

    def test_candidate_replaced_by_symlink(self):
        self.replace_with_symlink(self.b, self.a)
        self.assertEqual(self.finder.delete_duplicates(keep_first=True, dry_run=True), [str(self.c)])

    def test_symlinked_parent_directory(self):
        # the scanned directory is swapped for a symlink to another directory with the same names and content
        scan_dir = self.a.parent
        other = self.test_dir / "other"
        shutil.copytree(scan_dir, other)
        shutil.rmtree(scan_dir)
        try:
            scan_dir.symlink_to(other, target_is_directory=True)
        except OSError as e:
            self.skipTest(f"cannot create symlinks: {e}")
        self.assertEqual(self.finder.delete_duplicates(keep_first=True, dry_run=True), [])


class TestMinSize(unittest.TestCase):
    """Files smaller than min_size (default 1 byte) are never reported as duplicates."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)
        self.scan_dir = self.test_dir / "scan"
        self.scan_dir.mkdir()
        for name in ("empty1", "empty2"):
            (self.scan_dir / name).write_bytes(b"")
        self.db_path = self.test_dir / "test.db"

    def test_empty_files_skipped_by_default(self):
        finder = DuplicateFileFinder(db_path=self.db_path)
        self.assertEqual(finder.scan_directory(self.scan_dir), 0)
        self.assertEqual(list(finder.get_scanned_files()), [])
        self.assertEqual(finder.find_duplicates(), {})
        self.assertEqual(finder.delete_duplicates(dry_run=True), [])

    def test_min_size_zero_keeps_old_behavior(self):
        finder = DuplicateFileFinder(db_path=self.db_path, min_size=0)
        self.assertEqual(finder.scan_directory(self.scan_dir), 2)
        self.assertEqual(len(finder.find_duplicates()), 1)

    def test_larger_min_size(self):
        (self.scan_dir / "small1").write_text("abc")
        (self.scan_dir / "small2").write_text("abc")
        (self.scan_dir / "big1").write_text("abcdef")
        (self.scan_dir / "big2").write_text("abcdef")
        finder = DuplicateFileFinder(db_path=self.db_path, min_size=5)
        self.assertEqual(finder.scan_directory(self.scan_dir), 2)
        (group,) = finder.find_duplicates().values()
        self.assertEqual(set(group), {str(self.scan_dir / "big1"), str(self.scan_dir / "big2")})

    def test_existing_database_with_empty_files(self):
        # Databases from earlier versions can already contain empty files
        DuplicateFileFinder(db_path=self.db_path, min_size=0).scan_directory(self.scan_dir)
        finder = DuplicateFileFinder(db_path=self.db_path)
        self.assertEqual(finder.find_duplicates(), {})
        self.assertEqual(finder.delete_duplicates(dry_run=True), [])
        stats = finder.get_statistics()
        self.assertEqual((stats["duplicate_groups"], stats["duplicate_files"]), (0, 0))

    def test_negative_min_size(self):
        with self.assertRaises(ValueError):
            DuplicateFileFinder(db_path=self.db_path, min_size=-1)


class TestDatabaseNotScanned(unittest.TestCase):
    """The finder's own database (and SQLite's side files) is never stored as a scanned file."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)

    def test_database_in_scanned_directory(self):
        (self.test_dir / "a.txt").write_text("a")
        for suffix in ("-journal", "-wal", "-shm"):
            (self.test_dir / f"test.db{suffix}").write_text("sqlite side file")
        (self.test_dir / "other.db").write_text("not ours")
        finder = DuplicateFileFinder(db_path=self.test_dir / "test.db")
        self.assertEqual(finder.scan_directory(self.test_dir), 2)
        self.assertEqual(
            set(finder.get_scanned_files()), {str(self.test_dir / "a.txt"), str(self.test_dir / "other.db")}
        )


class TestSizeFirst(unittest.TestCase):
    """Partial hashes are only computed for files that share their size with another file."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)
        self.dir1 = self.test_dir / "dir1"
        self.dir1.mkdir()
        self.finder = DuplicateFileFinder(db_path=self.test_dir / "test.db")

    def test_unique_sizes_are_not_read(self):
        for i, content in enumerate(["a", "bb", "ccc", "dddd"]):
            (self.dir1 / f"unique{i}").write_text(content)
        (self.dir1 / "dup1").write_text("same size")
        (self.dir1 / "dup2").write_text("same size")
        with mock.patch("dup_file_finder.core.calculate_partial_hash", wraps=utils.calculate_partial_hash) as partial:
            self.assertEqual(self.finder.scan_directory(self.dir1), 6)
        self.assertEqual({Path(c.args[0]).name for c in partial.call_args_list}, {"dup1", "dup2"})
        (group,) = self.finder.find_duplicates().values()
        self.assertEqual(set(group), {str(self.dir1 / "dup1"), str(self.dir1 / "dup2")})
        self.assertEqual(self.finder.get_statistics()["total_files"], 6)

    def test_same_size_found_in_a_later_scan(self):
        (self.dir1 / "a.txt").write_text("hello")
        self.finder.scan_directory(self.dir1)
        dir2 = self.test_dir / "dir2"
        dir2.mkdir()
        (dir2 / "b.txt").write_text("hello")
        self.finder.scan_directory(dir2)
        (group,) = self.finder.find_duplicates().values()
        self.assertEqual(set(group), {str(self.dir1 / "a.txt"), str(dir2 / "b.txt")})

    def test_unreadable_when_hashing(self):
        (self.dir1 / "a.txt").write_text("hello")
        (self.dir1 / "b.txt").write_text("hello")
        real = utils.calculate_partial_hash

        def fail_for_b(file_path, *args, **kwargs):
            if Path(file_path).name == "b.txt":
                raise PermissionError("denied")
            return real(file_path, *args, **kwargs)

        with mock.patch("dup_file_finder.core.calculate_partial_hash", side_effect=fail_for_b):
            self.finder.scan_directory(self.dir1)
        self.assertEqual(list(self.finder.get_scanned_files()), [str(self.dir1 / "a.txt")])
        with closing(sqlite3.connect(self.test_dir / "test.db")) as conn:
            rows = conn.execute("SELECT path, error_type FROM unreadable_files").fetchall()
        self.assertEqual(rows, [(str(self.dir1 / "b.txt"), "PermissionError")])


if __name__ == "__main__":
    unittest.main()
