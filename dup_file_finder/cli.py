"""Command-line interface for Duplicate File Finder."""

import argparse
import json
import sys

from dup_file_finder.core import DuplicateFileFinder
from dup_file_finder.utils import format_size


def main():
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(description="Duplicate File Finder - Find and manage duplicate files")
    parser.add_argument(
        "--db",
        default="deduper.db",
        help="Path to database file (default: deduper.db)",
    )
    parser.add_argument(
        "--algorithm",
        choices=["md5", "sha256"],
        default=None,
        help="Hash algorithm for a new database (default: sha256). Existing databases use the algorithm they were "
        "created with; asking for a different one is an error",
    )
    parser.add_argument(
        "--min-size",
        type=int,
        default=1,
        metavar="BYTES",
        help="Ignore files smaller than this (default: 1, which skips empty files)",
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # Scan command
    scan_parser = subparsers.add_parser("scan", help="Scan directory for files")
    scan_parser.add_argument("directory", help="Directory to scan")
    scan_parser.add_argument(
        "--no-recursive",
        action="store_true",
        help="Don't scan subdirectories",
    )
    scan_parser.add_argument(
        "--extensions",
        nargs="+",
        metavar="EXT",
        help="Only scan files with these extensions, e.g. --extensions .jpg png (case-insensitive)",
    )
    scan_parser.add_argument(
        "--ignore-hidden",
        action="store_true",
        help="Skip hidden files and directories (names starting with '.')",
    )

    # Find command
    find_parser = subparsers.add_parser("find", help="Find duplicate files")
    find_output = find_parser.add_mutually_exclusive_group()
    find_output.add_argument(
        "--show-all",
        action="store_true",
        help="Show all duplicates, largest wasted space first (default: show summary)",
    )
    find_output.add_argument(
        "--json",
        action="store_true",
        help="Print all duplicate groups as JSON, largest wasted space first",
    )

    # Delete command
    delete_parser = subparsers.add_parser("delete", help="Delete duplicate files")
    keep_group = delete_parser.add_mutually_exclusive_group()
    keep_group.add_argument(
        "--keep-first",
        action="store_true",
        help="Keep the first file (alphabetically) - default",
    )
    keep_group.add_argument("--keep-last", action="store_true", help="Keep the last file (alphabetically)")
    mode_group = delete_parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be deleted without actually deleting - default",
    )
    mode_group.add_argument(
        "--confirm",
        action="store_true",
        help="Actually delete files (disables dry-run)",
    )

    # Stats command
    stats_parser = subparsers.add_parser("stats", help="Show statistics")
    stats_parser.add_argument(
        "--by-extension",
        action="store_true",
        help="Show statistics grouped by file extension",
    )

    # Clear command
    clear_parser = subparsers.add_parser("clear", help="Clear database")
    clear_parser.add_argument(
        "--confirm",
        action="store_true",
        help="Confirm database clearing",
    )

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    try:
        finder = DuplicateFileFinder(
            db_path=args.db,
            algorithm=args.algorithm,  # None: use the database's algorithm
            partial_hash_size=None,  # always use the database's partial hash size
            min_size=args.min_size,
            ignore_hidden=getattr(args, "ignore_hidden", False),
        )
    except ValueError as e:  # invalid --min-size, or database created with different hash settings
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if args.command == "scan":
        print(f"Scanning directory: {args.directory}")
        recursive = not args.no_recursive
        try:
            extensions = None
            if args.extensions:
                extensions = [ext if ext.startswith(".") else f".{ext}" for ext in args.extensions]
            count = finder.scan_directory(args.directory, recursive=recursive, extensions=extensions)
        except (FileNotFoundError, NotADirectoryError) as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        print(f"Scanned {count} files")

    elif args.command == "find":
        # largest wasted space first; ties in path order so the output is stable
        groups = sorted(finder.find_duplicates().values(), key=lambda g: (-g.wasted_space(), g.file_paths[0]))
        extra_copies = sum(len(group) - 1 for group in groups)
        wasted = sum(group.wasted_space() for group in groups)
        if args.json:
            report = {
                "duplicate_groups": len(groups),
                "extra_copies": extra_copies,
                "wasted_bytes": wasted,
                "groups": [
                    {
                        "hash": group.hash_,
                        "file_size": group.file_size,
                        "wasted_bytes": group.wasted_space(),
                        "files": list(group.file_paths),
                    }
                    for group in groups
                ],
            }
            print(json.dumps(report, indent=2))
        elif not groups:
            print("No duplicate files found")
        else:
            print(f"Found {len(groups)} groups of duplicate files:")
            print(f"Wasted space: {format_size(wasted)}")
            if args.show_all:
                for i, group in enumerate(groups, 1):
                    print(f"\nGroup {i} (hash: {group.hash_[:16]}...):")
                    for file in group:
                        print(f"  - {file}")
            else:
                print(f"Total duplicate files: {extra_copies}")
                print("Use --show-all to see all duplicate files")

    elif args.command == "delete":
        # Default to keep_first unless keep_last is specified
        keep_first = not args.keep_last
        # Default to dry_run unless confirm is specified
        dry_run = not args.confirm

        if dry_run:
            print("DRY RUN MODE - No files will be deleted")
            print("Use --confirm to actually delete files")
        else:
            print("WARNING: This will permanently delete files!")
            try:
                response = input("Are you sure you want to continue? (yes/no): ")
            except EOFError:  # no input (e.g. run from a script); treat as "no"
                print()
                response = ""
            if response.lower() != "yes":
                print("Operation cancelled")
                sys.exit(0)

        deleted = finder.delete_duplicates(keep_first=keep_first, dry_run=dry_run)

        if deleted:
            print(f"\n{'Would delete' if dry_run else 'Deleted'} {len(deleted)} files:")
            for file in deleted:
                print(f"  - {file}")
        else:
            print("No duplicate files to delete")

    elif args.command == "stats":
        stats = finder.get_statistics()
        print("Database Statistics:")
        print(f"  Total files: {stats['total_files']}")
        print(f"  Unique files: {stats['unique_files']}")
        print(f"  Duplicate files: {stats['duplicate_files']}")
        print(f"  Duplicate groups: {stats['duplicate_groups']}")
        print(f"  Total size: {stats['total_size']}")

        if args.by_extension:
            print("\nStatistics by file extension:")
            ext_stats = finder.get_statistics_by_extension()
            for ext, ext_data in ext_stats.items():
                ext_name = ext if ext else "(no extension)"
                print(
                    "  "
                    f"{ext_name}: {ext_data['count']} file(s), "
                    f"{ext_data['total_size_bytes']} bytes, "
                    f"{ext_data['total_size']}"
                )

    elif args.command == "clear":
        if not args.confirm:
            print("This will clear all data from the database")
            print("Use --confirm to proceed")
            sys.exit(1)

        finder.clear_database()
        print("Database cleared")


if __name__ == "__main__":
    main()
