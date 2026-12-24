# Command-Line Interface (CLI) Documentation

This page documents the available commands and options for the Dup File Finder CLI, as implemented in `dup_file_finder/cli.py`.

---

## Usage

```sh
dupFileFinder [--db PATH] [--algorithm {md5,sha256}] [--min-size BYTES] <command> [options]
```

- `--db PATH`
  Path to the database file (default: `deduper.db`).
- `--algorithm {md5,sha256}`
  Hash algorithm for a new database (default: `sha256`). An existing database keeps the algorithm it was
  created with, so later commands don't need this option; asking for a different algorithm is an error.
- `--min-size BYTES`
  Ignore files smaller than this (default: `1`, which skips empty files; `0` includes them).

---

## Commands

### scan

Scan a directory for files and add them to the database.

**Usage:**

```sh
dupFileFinder scan <directory> [--no-recursive] [--extensions EXT [EXT ...]] [--ignore-hidden]
```

- `directory` (required): Directory to scan.
- `--no-recursive`: Don't scan subdirectories (default is recursive).
- `--extensions EXT [EXT ...]`: Only scan files with these extensions, e.g. `--extensions .jpg png`
  (case-insensitive; the leading dot is optional).
- `--ignore-hidden`: Skip hidden files and directories (names starting with `.`).

---

### find

Find duplicate files in the database. The summary includes the total wasted space; groups are listed
largest wasted space first.

**Usage:**

```sh
dupFileFinder find [--show-all | --json]
```

- `--show-all`: Show all duplicate files (default shows summary only).
- `--json`: Print every group as JSON, for scripts:

  ```json
  {
    "duplicate_groups": 1,
    "extra_copies": 1,
    "wasted_bytes": 2048,
    "groups": [
      {"hash": "…", "file_size": 2048, "wasted_bytes": 2048, "files": ["/photos/a.jpg", "/backup/a.jpg"]}
    ]
  }
  ```

---

### delete

Delete duplicate files, keeping only one file per group.

**Usage:**

```sh
dupFileFinder delete [--keep-first|--keep-last] [--dry-run|--confirm]
```

- `--keep-first`: Keep the first file alphabetically (default).
- `--keep-last`: Keep the last file alphabetically.
- `--dry-run`: Show what would be deleted without actually deleting (default).
- `--confirm`: Actually delete files (disables dry-run).

**Safety:**
By default, this command runs in dry-run mode. Use `--confirm` to actually delete files. You will be prompted for confirmation.

---

### stats

Show statistics about the files in the database.

**Usage:**

```sh
dupFileFinder stats [--by-extension]
```

- `--by-extension`: Show statistics grouped by file extension.

---

### clear

Clear all data from the database.

**Usage:**

```sh
dupFileFinder clear [--confirm]
```

- `--confirm`: Confirm database clearing (required to proceed).

---

## Examples

Scan a directory recursively:

```sh
dupFileFinder scan ~/Downloads
```

Scan only photos, skipping hidden folders:

```sh
dupFileFinder scan ~/Pictures --extensions jpg jpeg png --ignore-hidden
```

Find duplicate files (summary):

```sh
dupFileFinder find
```

Show all duplicate files:

```sh
dupFileFinder find --show-all
```

Delete duplicates (dry run):

```sh
dupFileFinder delete
```

Delete duplicates (actually delete, keep last file):

```sh
dupFileFinder delete --keep-last --confirm
```

Show statistics by extension:

```sh
dupFileFinder stats --by-extension
```

Clear the database:

```sh
dupFileFinder clear --confirm
```

---

## Help

For help on any command, use:

```sh
dupFileFinder --help
dupFileFinder <command> --help
```