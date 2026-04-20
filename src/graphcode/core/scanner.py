"""File scanner: walks a directory, respects .gitignore, returns file list."""

import os
from pathlib import Path

import pathspec


def _load_gitignore(root: Path) -> pathspec.PathSpec:
    patterns = [".git/"]
    gitignore = root / ".gitignore"
    if gitignore.exists():
        patterns += gitignore.read_text(encoding="utf-8", errors="replace").splitlines()
    return pathspec.PathSpec.from_lines("gitwildmatch", patterns)


def scan_files(root: Path, extra_ignore: list[str] | None = None) -> list[Path]:
    """Return all non-ignored files under *root*, sorted by path.

    *extra_ignore* accepts gitignore-style patterns (e.g. ``["node_modules", "dist"]``).
    """
    root = root.resolve()
    spec = _load_gitignore(root)

    if extra_ignore:
        extra_spec = pathspec.PathSpec.from_lines("gitwildmatch", extra_ignore)
    else:
        extra_spec = None

    results: list[Path] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirpath = Path(dirpath)
        rel_dir = dirpath.relative_to(root)

        # Prune ignored directories in-place so os.walk won't descend into them.
        dirnames[:] = [
            d for d in dirnames
            if not spec.match_file(str(rel_dir / d) + "/")
            and not (extra_spec and extra_spec.match_file(str(rel_dir / d) + "/"))
        ]

        for filename in filenames:
            rel_file = rel_dir / filename
            if not spec.match_file(str(rel_file)) and not (
                extra_spec and extra_spec.match_file(str(rel_file))
            ):
                results.append(dirpath / filename)

    return sorted(results)
