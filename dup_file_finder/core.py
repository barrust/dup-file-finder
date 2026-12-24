"""Core functionality for finding duplicate files."""

import filecmp
import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from dup_file_finder.utils import calculate_hash, calculate_partial_hash, format_size, safe_remove

_SUPPORTED_ALGORITHMS = ("md5", "sha256")

# Default hash settings; also what databases created before settings were stored were hashed with
_DEFAULT_SETTINGS = {"algorithm": "sha256", "partial_hash_size": "8192"}


def _file_exists(path: str) -> bool:
    """Return False only if the file is gone; other errors (e.g. permissions) count as existing."""
    try:
        os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return True


class DuplicateFileFinder:
    """A class to find and manage duplicate files."""

    __slots__ = ("db_path", "batch_size", "algorithm", "partial_hash_size", "ignore_hidden", "min_size")

    db_path: Path
    batch_size: int
    algorithm: str
    partial_hash_size: int
    ignore_hidden: bool
    min_size: int

    def __init__(
        self,
        batch_size: int = 1000,
        algorithm: str | None = "sha256",
        partial_hash_size: int | None = 8192,
        ignore_hidden: bool = False,
        db_path: Path | str = "deduper.db",
        min_size: int = 1,
    ):
        """Initialize the DuplicateFileFinder.

        Args:
            batch_size: Number of files to process before committing to the database
            algorithm: Hashing algorithm to use (md5, sha256). None uses the algorithm the database was created
                with, or sha256 for a new database
            partial_hash_size: Number of bytes to read for partial hashing, default 8KB. None uses the size the
                database was created with, or 8 KB for a new database
            ignore_hidden: Whether to skip hidden files and directories (names starting with '.')
            db_path: Path to the SQLite database file
            min_size: Files smaller than this many bytes are not scanned or reported as duplicates. The default
                of 1 skips empty files, which all hash the same; use 0 to include them

        Raises:
            ValueError: If the algorithm is not supported, min_size is negative, or the database was created
                with a different algorithm or partial_hash_size
        """
        if algorithm is not None and algorithm not in _SUPPORTED_ALGORITHMS:
            raise ValueError(f"Unsupported algorithm {algorithm!r}; use one of {', '.join(_SUPPORTED_ALGORITHMS)}")
        if min_size < 0:
            raise ValueError(f"min_size must be 0 or more, not {min_size}")
        if isinstance(db_path, str):
            db_path = Path(db_path).absolute()
        self.db_path = db_path
        self.batch_size = batch_size
        self.ignore_hidden = ignore_hidden
        self.min_size = min_size
        self._init_database(algorithm, partial_hash_size)  # sets self.algorithm and self.partial_hash_size

    def _connect(self) -> closing[sqlite3.Connection]:
        """Open the database; use as a context manager so the connection is always closed."""
        return closing(sqlite3.connect(self.db_path))

    def _init_database(self, algorithm: str | None, partial_hash_size: int | None):
        """Initialize the SQLite database schema."""
        with self._connect() as conn:
            cursor = conn.cursor()

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT NOT NULL UNIQUE, -- unique, absolute file path
                    filename TEXT, -- file name without path or extension
                    extension TEXT, -- file extension
                    partial_hash TEXT NOT NULL, -- hash of the first chunk of the file
                    hash TEXT, -- full file hash, if needed
                    size INTEGER NOT NULL, -- file size in bytes
                    scan_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_partial_hash_and_size ON files(partial_hash, size)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_hash ON files(hash)
            """)

            # New table for unreadable files
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS unreadable_files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT NOT NULL, -- absolute file path
                    error_type TEXT NOT NULL, -- type of error encountered
                    scan_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            self._check_settings(cursor, algorithm, partial_hash_size)

            conn.commit()

    def _check_settings(self, cursor, algorithm: str | None, partial_hash_size: int | None):
        """Store the hash settings in a new database, or check they match the ones it was created with.

        A setting passed as None takes the database's value (or the default for a new database). Sets
        self.algorithm and self.partial_hash_size to the settings in effect.
        """
        requested = {
            "algorithm": algorithm,
            "partial_hash_size": None if partial_hash_size is None else str(partial_hash_size),
        }
        stored = dict(cursor.execute("SELECT key, value FROM settings").fetchall())
        if not stored:
            has_files = cursor.execute("SELECT EXISTS (SELECT 1 FROM files)").fetchone()[0]
            if has_files:
                stored = dict(_DEFAULT_SETTINGS)  # older databases were always hashed with the defaults
            else:
                stored = {key: value or _DEFAULT_SETTINGS[key] for key, value in requested.items()}
            cursor.executemany("INSERT INTO settings (key, value) VALUES (?, ?)", stored.items())

        for key, value in requested.items():
            if value is not None and stored.get(key) != value:
                raise ValueError(
                    f"Database {self.db_path} was created with {key}={stored.get(key)}, not {value}; "
                    "use the same setting or a new database"
                )
        self.algorithm = stored["algorithm"]
        self.partial_hash_size = int(stored["partial_hash_size"])

    def scan_directory(self, directory: Path | str, recursive: bool = True, extensions: list[str] | None = None) -> int:
        """Scan a directory for files and store their information in the database.

        Args:
            directory: Directory path to scan; a leading ~ is expanded to the home directory
            recursive: Whether to scan subdirectories recursively
            extensions: List of file extensions to include, case-insensitive (e.g., ['.txt', '.jpg']).
                If None, include all files.

        Returns:
            Number of files scanned

        Raises:
            FileNotFoundError: If the directory does not exist
            NotADirectoryError: If the path is not a directory
        """
        directory = Path(directory).expanduser()
        if not directory.exists():
            raise FileNotFoundError(f"Directory not found: {directory}")
        if not directory.is_dir():
            raise NotADirectoryError(f"Not a directory: {directory}")
        wanted = None if extensions is None else {ext.lower() for ext in extensions}
        # never store our own database or SQLite's side files, which change while scanning
        own_db = str(Path(self.db_path).resolve())
        own_files = {own_db + suffix for suffix in ("", "-journal", "-wal", "-shm")}
        with self._connect() as conn:
            cursor = conn.cursor()
            files_scanned = 0

            for root, dirs, files in os.walk(directory):
                if not recursive:
                    dirs.clear()
                elif self.ignore_hidden:
                    dirs[:] = [d for d in dirs if not d.startswith(".")]
                resolved_root = Path(root).resolve()
                for file in files:
                    file_path = Path(root) / file
                    if str(resolved_root / file) in own_files:
                        continue
                    if self.ignore_hidden and file_path.name.startswith("."):
                        continue
                    if (wanted is None or file_path.suffix.lower() in wanted) and self._store_file(cursor, file_path):
                        files_scanned += 1
                        if files_scanned % self.batch_size == 0:
                            conn.commit()
            self._remove_missing_files(cursor, directory)
            conn.commit()

            # After scanning, update full hashes for candidates
            self._update_partial_hashes(cursor)
            conn.commit()
        return files_scanned

    def _remove_missing_files(self, cursor, directory: Path):
        """Delete rows for files under the directory that no longer exist."""
        prefix = os.path.join(directory.resolve(), "")
        cursor.execute("SELECT path FROM files WHERE substr(path, 1, ?) = ?", (len(prefix), prefix))
        missing = [(path,) for (path,) in cursor.fetchall() if not _file_exists(path)]
        cursor.executemany("DELETE FROM files WHERE path = ?", missing)

    def _log_unreadable_file(self, cursor, file_path: Path, error_type: str):
        """Log unreadable file information in the database."""
        abs_path = str(file_path.resolve())
        cursor.execute(
            """
            INSERT INTO unreadable_files (path, error_type)
            VALUES (?, ?)
            """,
            (abs_path, error_type),
        )

    def _store_file(self, cursor, file_path: Path) -> bool:
        """Store file information in the database.

        The file is not read here: its partial hash is left empty ('') and only computed if another file has
        the same size (see _fill_partial_hashes).

        Returns:
            False if the file is smaller than min_size and was skipped, True otherwise
        """
        try:
            file_size = file_path.stat().st_size
            if file_size < self.min_size:
                return False
            abs_path = str(file_path.resolve())
            filename = file_path.stem
            extension = file_path.suffix.lower()
            cursor.execute(
                """
                INSERT OR REPLACE INTO files (path, filename, extension, partial_hash, hash, size)
                VALUES (?, ?, ?, '', NULL, ?)
                """,
                (abs_path, filename, extension, file_size),
            )
        except OSError as e:  # includes PermissionError
            self._log_unreadable_file(cursor, file_path, type(e).__name__)
        return True

    def get_scanned_files(self) -> Iterator[str]:
        """Yield all files stored in the database in batches.

        Yields:
            File paths (str)
        """
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT path FROM files")
            while True:
                rows = cursor.fetchmany(self.batch_size)
                if not rows:
                    break
                for row in rows:
                    yield row[0]

    def find_duplicates(self) -> dict[str, "DuplicateGroup"]:
        """Find all duplicate files in the database.

        Returns:
            Dictionary mapping hash to DuplicateGroup
        """
        with self._connect() as conn:
            cursor = conn.cursor()

            # Only update full hashes for files missing them, not every time
            self._update_partial_hashes(cursor)
            conn.commit()

            # Now find duplicates by full hash
            cursor.execute(
                """
                SELECT hash, path, size
                FROM files
                WHERE hash IN (
                    SELECT hash
                    FROM files
                    WHERE hash IS NOT NULL AND size >= ?
                    GROUP BY hash
                    HAVING COUNT(*) > 1
                )
                ORDER BY hash, path
                """,
                (self.min_size,),
            )

            groups: dict[str, list[tuple[str, int]]] = {}
            for hash_val, path, size in cursor.fetchall():
                if hash_val not in groups:
                    groups[hash_val] = []
                groups[hash_val].append((path, size))

            duplicates: dict[str, DuplicateGroup] = {}
            for hash_val, files in groups.items():
                file_paths = [p for p, _ in files]
                file_size = files[0][1] if files else 0
                duplicates[hash_val] = DuplicateGroup(
                    hash_=hash_val, file_size=file_size, file_paths=tuple(file_paths), algorithm=self.algorithm
                )
        return duplicates

    def _fill_partial_hashes(self, cursor):
        """Compute partial hashes for files whose size matches another file's; other sizes can't be duplicates.

        A file that can no longer be read is logged as unreadable and removed.
        """
        cursor.execute(
            """
            SELECT path
            FROM files
            WHERE partial_hash = '' AND size IN (
                SELECT size FROM files WHERE size >= ? GROUP BY size HAVING COUNT(*) > 1
            )
            """,
            (self.min_size,),
        )
        for (path,) in cursor.fetchall():
            file_path = Path(path)
            try:
                partial_hash = calculate_partial_hash(file_path, self.algorithm, self.partial_hash_size)
                cursor.execute("UPDATE files SET partial_hash = ? WHERE path = ?", (partial_hash, path))
            except OSError as e:
                self._log_unreadable_file(cursor, file_path, type(e).__name__)
                cursor.execute("DELETE FROM files WHERE path = ?", (path,))

    def _update_partial_hashes(self, cursor):
        """Compute full hashes for files whose (partial_hash, size) collides with another file.

        Partial hashes are filled in first, for sizes shared by more than one file. Files that already have a
        full hash are skipped.
        """
        self._fill_partial_hashes(cursor)
        cursor.execute(
            """
            SELECT partial_hash, size
            FROM files
            WHERE size >= ? AND partial_hash != ''
            GROUP BY partial_hash, size
            HAVING COUNT(*) > 1
            """,
            (self.min_size,),
        )
        candidates = cursor.fetchall()
        for partial_hash, size in candidates:
            cursor.execute(
                "SELECT path, hash FROM files WHERE partial_hash = ? AND size = ?",
                (partial_hash, size),
            )
            rows = cursor.fetchall()
            for path, full_hash in rows:
                if full_hash:
                    continue  # Full hash already computed
                file_path = Path(path)
                try:
                    computed_hash = calculate_hash(file_path, self.algorithm)
                    cursor.execute("UPDATE files SET hash = ? WHERE path = ?", (computed_hash, path))
                except OSError as e:
                    self._log_unreadable_file(cursor, file_path, type(e).__name__)

    def get_duplicate_groups(self) -> list["DuplicateGroup"]:
        """Get duplicate files as a list of DuplicateGroup.

        Returns:
            List of DuplicateGroup instances
        """
        duplicates = self.find_duplicates()
        return list(duplicates.values())

    def delete_duplicates(self, keep_first: bool = True, dry_run: bool = True) -> list[str]:
        """Delete duplicate files, keeping one copy.

        Args:
            keep_first: If True, keep the first file (alphabetically), else keep the last
            dry_run: If True, only return files that would be deleted without deleting

        Returns:
            List of file paths that were (or would be) deleted
        """
        duplicates = self.find_duplicates()
        deleted_files = []

        with self._connect() as conn:
            cursor = conn.cursor()

            for group in duplicates.values():
                keep_path = group.file_paths[0] if keep_first else group.file_paths[-1]
                files_to_delete = group.delete_duplicates(keep_path, dry_run=dry_run)
                if not dry_run:
                    for file_path in files_to_delete:
                        cursor.execute("DELETE FROM files WHERE path = ?", (file_path,))
                deleted_files.extend(files_to_delete)

            if not dry_run:
                conn.commit()

        return deleted_files

    def clear_database(self):
        """Clear all entries from the database."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM files")
            cursor.execute("DELETE FROM unreadable_files")
            conn.commit()

    def get_statistics(self) -> dict[str, int | str]:
        """Get statistics about scanned files and duplicates.

        Returns:
            Dictionary with statistics
        """
        with self._connect() as conn:
            cursor = conn.cursor()

            cursor.execute("SELECT COUNT(*) FROM files")
            total_files = cursor.fetchone()[0]

            cursor.execute(
                """
                SELECT COUNT(DISTINCT hash)
                FROM files
                WHERE hash IN (
                    SELECT hash
                    FROM files
                    WHERE size >= ?
                    GROUP BY hash
                    HAVING COUNT(*) > 1
                )
                """,
                (self.min_size,),
            )
            duplicate_groups = cursor.fetchone()[0]

            cursor.execute(
                """
                SELECT COUNT(*)
                FROM files
                WHERE hash IN (
                    SELECT hash
                    FROM files
                    WHERE size >= ?
                    GROUP BY hash
                    HAVING COUNT(*) > 1
                )
                """,
                (self.min_size,),
            )
            duplicate_files = cursor.fetchone()[0]

            cursor.execute("SELECT SUM(size) FROM files")
            total_size = cursor.fetchone()[0] or 0

        return {
            "total_files": total_files,
            "duplicate_groups": duplicate_groups,
            "duplicate_files": duplicate_files,
            "unique_files": total_files - duplicate_files,
            "total_size_bytes": total_size,
            "total_size": format_size(total_size),
        }

    def get_statistics_by_extension(self) -> dict[str, dict[str, int | str]]:
        """Get statistics grouped by file extension.

        Returns:
            Dictionary mapping extension to statistics (count, total_size_bytes, and human-readable total_size)
        """
        with self._connect() as conn:
            cursor = conn.cursor()

            cursor.execute("""
                SELECT
                    extension,
                    COUNT(*) as count,
                    SUM(size) as total_size
                FROM files
                GROUP BY extension
                ORDER BY count DESC
            """)

            result: dict[str, dict[str, int | str]] = {}
            for ext, count, total_size in cursor.fetchall():
                # Use empty string as key for files without extension
                key = ext if ext else ""
                result[key] = {
                    "count": count,
                    "total_size_bytes": total_size or 0,
                    "total_size": format_size(total_size or 0),
                }
        return result


@dataclass(frozen=True, kw_only=True, slots=True)
class DuplicateGroup:
    """Represents a group of duplicate files.

    Attributes:
        hash_: Full hash shared by the files
        file_paths: Paths of the files in the group
        file_size: Size of each file in bytes
        algorithm: Hash algorithm that produced hash_. When set (groups from DuplicateFileFinder), each file is
            re-hashed before deleting and files that no longer match are left alone. When None, files are not
            checked.
    """

    hash_: str
    file_paths: tuple[str, ...]
    file_size: int
    algorithm: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "file_paths", tuple(self.file_paths))

    def __len__(self) -> int:
        return len(self.file_paths)

    def __iter__(self):
        return iter(self.file_paths)

    def __getitem__(self, index: int) -> str:
        return self.file_paths[index]

    def __repr__(self) -> str:
        return (
            "DuplicateGroup("
            f"hash={self.hash_}, "
            f"files={len(self.file_paths)}, "
            f"file_size={self.file_size}, "
            f"human_readable_size={self.human_readable_size()}"
            ")"
        )

    def total_size(self) -> int:
        """Calculate the total size of all files in the group."""
        return self.file_size * len(self.file_paths)

    def wasted_space(self) -> int:
        """Calculate the wasted space due to duplicates (excluding one copy)."""
        return self.file_size * (len(self.file_paths) - 1)

    def human_readable_size(self) -> str:
        """Return the file size in a human-readable format."""
        return format_size(self.file_size)

    def delete_duplicates_alt(self, keep_idx: int | None, dry_run: bool = True) -> list[str]:
        """Delete duplicate files in the group, keeping one specified by index.

        Note: The index is based on the order of file_paths as stored in the class.

        Args:
            keep_idx: Index of the file to keep or None to delete all
            dry_run: If True, only return files that would be deleted without deleting
        Returns:
            List of file paths that were (or would be) deleted
        """
        keep_path = self.file_paths[keep_idx] if keep_idx is not None else None
        return self.delete_duplicates(keep_path, dry_run)

    def delete_duplicates(self, keep_path: str | None, dry_run: bool = True) -> list[str]:
        """Delete duplicate files in the group, keeping the specified file path.

        Args:
            keep_path: File path to keep (or None to delete all)
            dry_run: If True, only return files that would be deleted without deleting

        Returns:
            List of file paths that were (or would be) deleted. If algorithm is set, files whose content no
            longer matches hash_ are skipped, and nothing is deleted if the kept file no longer matches.

        Raises:
            ValueError: If keep_path is not None and not in the group
        """
        if keep_path is not None and keep_path not in self.file_paths:
            raise ValueError(f"{keep_path!r} is not in this group; pass one of its file_paths, or None to delete all")
        if keep_path is not None and not self._unchanged(keep_path):
            return []
        deleted_files = []
        for file_path in self.file_paths:
            if keep_path is None or file_path != keep_path:
                if not self._unchanged(file_path) or not self._same_content(keep_path, file_path):
                    continue
                if not dry_run:
                    if safe_remove(file_path):
                        deleted_files.append(file_path)
                else:
                    deleted_files.append(file_path)
        return deleted_files

    def _same_content(self, keep_path: str | None, file_path: str) -> bool:
        """Return True if the file is byte-for-byte identical to the kept file.

        A matching hash alone is not proof (MD5 collisions can be crafted), so checked groups compare contents
        before deleting. Unchecked groups, and deleting every copy (no kept file), skip this.
        """
        if self.algorithm is None or keep_path is None:
            return True
        try:
            return filecmp.cmp(keep_path, file_path, shallow=False)
        except OSError:
            return False

    def _unchanged(self, file_path: str) -> bool:
        """Return True if the file is still the scanned file and has the group's hash.

        Stored paths are resolved, so a path that is now a symlink, or sits under a symlinked directory, is
        no longer the file that was scanned. Groups without an algorithm are not checked.
        """
        if self.algorithm is None:
            return True
        try:
            if not stat.S_ISREG(os.lstat(file_path).st_mode) or os.path.realpath(file_path) != file_path:
                return False
            return calculate_hash(Path(file_path), self.algorithm) == self.hash_
        except OSError:
            return False
