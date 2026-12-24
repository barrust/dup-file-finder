"""Tests for the dupFileFinder command-line interface."""

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from dup_file_finder import cli


class CliTestCase(unittest.TestCase):
    """Runs cli.main() against a temporary directory and database."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.test_dir, ignore_errors=True)
        self.db_path = str(self.test_dir / "test.db")
        self.scan_dir = self.test_dir / "scan"
        (self.scan_dir / "sub").mkdir(parents=True)
        # a.txt, b.txt and sub/d.txt are duplicates; c.txt is unique
        self.a = self.scan_dir / "a.txt"
        self.b = self.scan_dir / "b.txt"
        self.c = self.scan_dir / "c.txt"
        self.d = self.scan_dir / "sub" / "d.txt"
        for path in (self.a, self.b, self.d):
            path.write_text("duplicate")
        self.c.write_text("unique")

    def run_cli(self, *args, answer=None, options=()):
        """Run the CLI; return (exit code, stdout, stderr).

        `answer` is typed at the confirmation prompt; pass EOFError to simulate end of input.
        """
        stdout, stderr = io.StringIO(), io.StringIO()
        code = 0
        prompt_kwargs = {"side_effect": answer} if answer is EOFError else {"return_value": answer}
        with (
            mock.patch.object(sys, "argv", ["dupFileFinder", "--db", self.db_path, *options, *args]),
            mock.patch("builtins.input", **prompt_kwargs) as prompt,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            try:
                cli.main()
            except SystemExit as e:
                code = e.code
        if answer is None:
            prompt.assert_not_called()
        return code, stdout.getvalue(), stderr.getvalue()

    def scan(self):
        code, out, _ = self.run_cli("scan", str(self.scan_dir))
        self.assertEqual(code, 0)
        return out


class TestNoCommand(CliTestCase):
    def test_prints_help(self):
        code, out, _ = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("usage:", out)
        self.assertIn("Duplicate File Finder", out)
        self.assertNotIn("Deduper", out)


class TestScan(CliTestCase):
    def test_recursive(self):
        out = self.scan()
        self.assertIn(f"Scanning directory: {self.scan_dir}", out)
        self.assertIn("Scanned 4 files", out)

    def test_no_recursive(self):
        code, out, _ = self.run_cli("scan", str(self.scan_dir), "--no-recursive")
        self.assertEqual(code, 0)
        self.assertIn("Scanned 3 files", out)


class TestScanOptions(CliTestCase):
    def test_extensions(self):
        (self.scan_dir / "photo.JPG").write_text("jpg")
        (self.scan_dir / "notes.md").write_text("md")
        # with or without the leading dot, any case
        code, out, _ = self.run_cli("scan", str(self.scan_dir), "--extensions", ".jpg", "md")
        self.assertEqual(code, 0)
        self.assertIn("Scanned 2 files", out)

    def test_ignore_hidden(self):
        (self.scan_dir / ".hidden.txt").write_text("hidden")
        (self.scan_dir / ".git").mkdir()
        (self.scan_dir / ".git" / "config").write_text("hidden dir")
        self.assertIn("Scanned 6 files", self.run_cli("scan", str(self.scan_dir))[1])
        self.run_cli("clear", "--confirm")
        code, out, _ = self.run_cli("scan", str(self.scan_dir), "--ignore-hidden")
        self.assertEqual(code, 0)
        self.assertIn("Scanned 4 files", out)

    def test_min_size(self):
        for name in ("small1.txt", "small2.txt"):
            (self.scan_dir / name).write_text("abc")
        self.assertIn("Scanned 6 files", self.run_cli("scan", str(self.scan_dir))[1])
        self.run_cli("clear", "--confirm")
        code, out, _ = self.run_cli("scan", str(self.scan_dir), options=["--min-size", "7"])
        self.assertEqual(code, 0)
        self.assertIn("Scanned 3 files", out)  # the three 9-byte duplicates; "unique" is 6 bytes

    def test_negative_min_size(self):
        code, _, err = self.run_cli("stats", options=["--min-size", "-1"])
        self.assertEqual(code, 1)
        self.assertIn("min_size", err)

    def test_algorithm(self):
        code, _, _ = self.run_cli("scan", str(self.scan_dir), options=["--algorithm", "md5"])
        self.assertEqual(code, 0)
        # later commands use the algorithm the database was created with
        code, out, _ = self.run_cli("find")
        self.assertEqual(code, 0)
        self.assertIn("Found 1 groups of duplicate files:", out)
        # asking for a different algorithm than the database has is an error
        code, _, err = self.run_cli("find", options=["--algorithm", "sha256"])
        self.assertEqual(code, 1)
        self.assertIn("algorithm=md5", err)

    def test_unknown_algorithm(self):
        code, _, err = self.run_cli("stats", options=["--algorithm", "sha1"])
        self.assertEqual(code, 2)
        self.assertIn("argument --algorithm: invalid choice", err)


class TestFind(CliTestCase):
    def test_empty_database(self):
        code, out, _ = self.run_cli("find")
        self.assertEqual(code, 0)
        self.assertIn("No duplicate files found", out)

    def test_summary(self):
        self.scan()
        code, out, _ = self.run_cli("find")
        self.assertEqual(code, 0)
        self.assertIn("Found 1 groups of duplicate files:", out)
        self.assertIn("Total duplicate files: 2", out)
        self.assertNotIn(str(self.a), out)

    def test_show_all(self):
        self.scan()
        code, out, _ = self.run_cli("find", "--show-all")
        self.assertEqual(code, 0)
        for path in (self.a, self.b, self.d):
            self.assertIn(f"  - {path}", out)
        self.assertNotIn(str(self.c), out)

    def add_big_group(self):
        # 2 x 101 bytes wastes 101 bytes, more than the 3 x 9-byte group (18 bytes); its hash sorts after the
        # small group's, so hash order would list it second
        self.big = [self.scan_dir / "big1.bin", self.scan_dir / "big2.bin"]
        for path in self.big:
            path.write_text("x" * 100 + "5")
        self.scan()

    def test_largest_wasted_space_first(self):
        self.add_big_group()
        code, out, _ = self.run_cli("find", "--show-all")
        self.assertEqual(code, 0)
        self.assertLess(out.index(str(self.big[0])), out.index(str(self.a)))
        self.assertIn("Wasted space: 119.00 B", out)

    def test_summary_wasted_space(self):
        self.add_big_group()
        code, out, _ = self.run_cli("find")
        self.assertEqual(code, 0)
        self.assertIn("Found 2 groups of duplicate files:", out)
        self.assertIn("Wasted space: 119.00 B", out)

    def test_json(self):
        self.add_big_group()
        code, out, err = self.run_cli("find", "--json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual((data["duplicate_groups"], data["extra_copies"], data["wasted_bytes"]), (2, 3, 119))
        big, small = data["groups"]
        self.assertEqual(big["files"], [str(p) for p in self.big])
        self.assertEqual((big["file_size"], big["wasted_bytes"]), (101, 101))
        self.assertEqual(small["files"], [str(self.a), str(self.b), str(self.d)])
        self.assertEqual((small["file_size"], small["wasted_bytes"]), (9, 18))
        self.assertEqual(len(small["hash"]), 64)

    def test_json_empty(self):
        code, out, _ = self.run_cli("find", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"duplicate_groups": 0, "extra_copies": 0, "wasted_bytes": 0, "groups": []})

    def test_json_and_show_all_conflict(self):
        code, _, err = self.run_cli("find", "--json", "--show-all")
        self.assertEqual(code, 2)
        self.assertIn("not allowed with argument", err)


class TestDelete(CliTestCase):
    def setUp(self):
        super().setUp()
        self.scan()

    def assert_exist(self, *paths):
        for path in paths:
            self.assertTrue(path.exists(), path)

    def test_dry_run_by_default(self):
        code, out, _ = self.run_cli("delete")
        self.assertEqual(code, 0)
        self.assertIn("DRY RUN MODE", out)
        self.assertIn("Would delete 2 files:", out)
        self.assertIn(f"  - {self.b}", out)
        self.assertIn(f"  - {self.d}", out)
        self.assert_exist(self.a, self.b, self.c, self.d)

    def test_dry_run_flag_is_the_default(self):
        self.assertEqual(self.run_cli("delete", "--dry-run"), self.run_cli("delete"))

    def test_conflicting_flags(self):
        for flags in (["--keep-first", "--keep-last"], ["--dry-run", "--confirm"]):
            with self.subTest(flags=flags):
                code, _, err = self.run_cli("delete", *flags)
                self.assertEqual(code, 2)
                self.assertIn("not allowed with argument", err)
                self.assert_exist(self.a, self.b, self.c, self.d)

    def test_confirm_yes_keeps_first(self):
        code, out, _ = self.run_cli("delete", "--confirm", answer="yes")
        self.assertEqual(code, 0)
        self.assertIn("Deleted 2 files:", out)
        self.assert_exist(self.a, self.c)
        self.assertFalse(self.b.exists())
        self.assertFalse(self.d.exists())

    def test_confirm_yes_keep_last(self):
        code, out, _ = self.run_cli("delete", "--confirm", "--keep-last", answer="yes")
        self.assertEqual(code, 0)
        self.assertIn("Deleted 2 files:", out)
        self.assert_exist(self.c, self.d)
        self.assertFalse(self.a.exists())
        self.assertFalse(self.b.exists())

    def test_confirm_no_cancels(self):
        code, out, _ = self.run_cli("delete", "--confirm", answer="no")
        self.assertEqual(code, 0)
        self.assertIn("Operation cancelled", out)
        self.assert_exist(self.a, self.b, self.c, self.d)

    def test_confirm_without_input_cancels(self):
        # e.g. run from a script or cron with nothing on standard input
        code, out, err = self.run_cli("delete", "--confirm", answer=EOFError)
        self.assertEqual(code, 0)
        self.assertIn("Operation cancelled", out)
        self.assertEqual(err, "")
        self.assert_exist(self.a, self.b, self.c, self.d)

    def test_nothing_to_delete(self):
        self.run_cli("delete", "--confirm", answer="yes")
        code, out, _ = self.run_cli("delete")
        self.assertEqual(code, 0)
        self.assertIn("No duplicate files to delete", out)


class TestStats(CliTestCase):
    def setUp(self):
        super().setUp()
        self.scan()

    def test_stats(self):
        code, out, _ = self.run_cli("stats")
        self.assertEqual(code, 0)
        self.assertIn("Total files: 4", out)
        self.assertIn("Unique files: 1", out)
        self.assertIn("Duplicate files: 3", out)
        self.assertIn("Duplicate groups: 1", out)
        self.assertNotIn("by file extension", out)

    def test_by_extension(self):
        code, out, _ = self.run_cli("stats", "--by-extension")
        self.assertEqual(code, 0)
        self.assertIn("Statistics by file extension:", out)
        self.assertIn(".txt: 4 file(s), 33 bytes", out)


class TestClear(CliTestCase):
    def setUp(self):
        super().setUp()
        self.scan()

    def test_requires_confirm(self):
        code, out, _ = self.run_cli("clear")
        self.assertEqual(code, 1)
        self.assertIn("Use --confirm to proceed", out)
        self.assertIn("Total files: 4", self.run_cli("stats")[1])

    def test_confirm(self):
        code, out, _ = self.run_cli("clear", "--confirm")
        self.assertEqual(code, 0)
        self.assertIn("Database cleared", out)
        self.assertIn("Total files: 0", self.run_cli("stats")[1])


if __name__ == "__main__":
    unittest.main()
