# Changelog

### Unreleased

* Only read files whose size matches another file's; files with a unique size can't have duplicates. About 7% faster on a 150k-file source tree, with identical results

### Version 0.2.0

* `algorithm` and `partial_hash_size` accept `None`, meaning "use the database's setting" (or the defaults for a new database)
* Re-check files before deleting: groups from `DuplicateFileFinder` re-hash each file, skip files that changed, disappeared or were replaced by a symlink since the scan, and delete nothing from a group whose kept file changed. Dry runs report the same result
* `DuplicateGroup` has a new optional `algorithm` field; groups built by hand without it are not re-checked
* Skip files smaller than the new `min_size` setting (default 1 byte). Empty files all hash the same and used to be reported as one large duplicate group; `min_size=0` restores the old behavior
* CLI: `--keep-first`/`--keep-last` and `--dry-run`/`--confirm` are mutually exclusive; combining them is an error instead of one silently winning
* CLI: `delete --confirm` with no input to answer the prompt (a script, cron, a pipe) cancels instead of crashing with `EOFError`
* Scanning a directory that contains the finder's own database (e.g. the default `deduper.db` in the current directory) no longer stores the database or its SQLite side files as scanned files
* Before deleting, each file is compared byte for byte with the kept copy, so files that only share a hash (MD5 collisions can be crafted) are never deleted
* CLI: new `scan --extensions` and `scan --ignore-hidden` options, and global `--algorithm` and `--min-size` options
* CLI: commands use the database's hash algorithm, so `--algorithm` is only needed when creating a database
* CLI: `find --json` prints all duplicate groups as JSON; `find` reports the total wasted space and lists groups largest wasted space first

### Version 0.1.0

* Drop support for Python 3.10 (end of life); Python 3.11 or newer is required
* Add support for Python 3.15
* Fix the return type annotation of `get_statistics_by_extension` (values include the human-readable `total_size` string)
* Fix the quickstart example for deleting duplicates, which deleted every copy instead of keeping one
* Use PEP 639 license metadata (`License-Expression: MIT`)
* Close database connections when an operation fails or `get_scanned_files` is not fully consumed
* Fix `algorithm` and `partial_hash_size` being ignored: files were always hashed with sha256 and an 8 KB partial hash
* The database now stores the hash settings it was created with; opening it with different settings raises `ValueError`. Databases from earlier versions are treated as sha256 / 8 KB
* Unsupported `algorithm` values raise `ValueError` instead of silently using sha256
* Files that can't be read while computing full hashes are recorded in `unreadable_files`; unexpected errors are no longer silently ignored
* `scan_directory` expands `~`, and raises `FileNotFoundError` / `NotADirectoryError` for a missing directory or a file instead of returning 0; the CLI prints these as errors
* `scan_directory` matches `extensions` case-insensitively (`[".TXT"]` now matches `a.txt`)
* `scan_directory` no longer commits to the database once per skipped file
* Rescanning a directory removes files under it that no longer exist, so deleted files stop showing up as duplicates
* `DuplicateGroup.delete_duplicates` raises `ValueError` when `keep_path` is not in the group, instead of deleting every copy
* `ignore_hidden=True` also skips hidden directories, as documented (the directory passed to `scan_directory` is always scanned)

### Version 0.0.3 (2026-01-06)

* Add `DuplicateGroup` class to make library usage easier

``` python
dff = DuplicateFileFinder()
dff.scan_directory(".")

dups = dff.get_duplicate_groups()

for dg in dups:
    print(dg.total_size())
    print(dg.wasted_space())
    dg.delete_duplicates_alt(keep_idx=0)
```

* Add documentation on [readthedocs.io](https://dup-file-finder.readthedocs.io/)

### Version 0.0.2 (v2025-12-30-2000)

* Update CLI name from `deduper` to `dupFileFinder`

### Version 0.0.1 (tag v0.1.0)

* Inital release
    * Walk directories and calculate hashes to find duplicate files
    * Uses filesize and partial hash (default 8kb) to speed up the process
    * When partial and filesizes collide, calculate full hash
* CLI provided
* Basic library