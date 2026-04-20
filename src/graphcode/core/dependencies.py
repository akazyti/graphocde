"""
Build a file-level dependency tree from extracted symbols/imports.

For each import, we resolve:
  1. Which project file is being imported  (path resolution)
  2. Which lines in *that file* the imported symbol lives on  (symbol lookup)

line_start / line_end in depends_on refer to the imported symbol's location
inside the dependency file, not the import statement in the current file.
Falls back to the import statement's lines when no matching symbol is found.
"""

from __future__ import annotations

from pathlib import Path

from .symbols import FileSymbols, Import, Symbol

# ---------------------------------------------------------------------------
# Candidate suffixes tried when resolving a bare module name
# ---------------------------------------------------------------------------

_JS_SUFFIXES = [".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"]
_JS_INDEX = ["index.js", "index.mjs", "index.ts", "index.tsx"]

# ---------------------------------------------------------------------------
# Language-specific path resolvers
# ---------------------------------------------------------------------------

def _resolve_python(source: str, current_file: Path, file_set: set[Path], root: Path) -> Path | None:
    if not source:
        return None

    if source.startswith("."):
        dots = len(source) - len(source.lstrip("."))
        module_part = source.lstrip(".")
        base = current_file.parent
        for _ in range(dots - 1):
            base = base.parent
        if module_part:
            rel = Path(*module_part.split("."))
            candidates = [base / rel.with_suffix(".py"), base / rel / "__init__.py"]
        else:
            candidates = [base / "__init__.py"]
    else:
        parts = source.split(".")
        rel = Path(*parts)
        search_roots = {root, root / "src"}
        candidates = []
        for sr in search_roots:
            candidates += [sr / rel.with_suffix(".py"), sr / rel / "__init__.py"]

    for c in candidates:
        if c in file_set:
            return c
    return None


def _resolve_js(source: str, current_file: Path, file_set: set[Path], root: Path) -> Path | None:
    if not source or not source.startswith("."):
        return None

    target = (current_file.parent / source).resolve()

    if target in file_set:
        return target

    for ext in _JS_SUFFIXES:
        c = target.with_suffix(ext)
        if c in file_set:
            return c
        c2 = Path(str(target) + ext)
        if c2 in file_set:
            return c2

    for idx in _JS_INDEX:
        c = target / idx
        if c in file_set:
            return c

    return None


def _resolve_rust(source: str, current_file: Path, file_set: set[Path], root: Path) -> Path | None:
    parts = [p.strip() for p in source.replace("::", "/").split("/") if p.strip()]
    if not parts:
        return None
    first = parts[0]
    if first == "crate":
        rest = parts[1:]
        if not rest:
            return None
        rel = Path(*rest)
        src_root = root / "src"
        candidates = [src_root / rel.with_suffix(".rs"), src_root / rel / "mod.rs"]
    elif first in ("super", "self"):
        rest = parts[1:]
        if not rest:
            return None
        base = current_file.parent if first == "self" else current_file.parent.parent
        rel = Path(*rest)
        candidates = [base / rel.with_suffix(".rs"), base / rel / "mod.rs"]
    else:
        return None

    for c in candidates:
        if c.resolve() in file_set:
            return c.resolve()
    return None


def _resolve_go(source: str, current_file: Path, file_set: set[Path], root: Path) -> Path | None:
    if not source:
        return None
    if source.startswith("."):
        target_dir = (current_file.parent / source).resolve()
        for f in file_set:
            if f.parent == target_dir and f.suffix == ".go":
                return f
        return None
    parts = source.split("/")
    suffix = "/".join(parts)
    for f in file_set:
        if f.suffix != ".go":
            continue
        if str(f.parent).endswith(suffix):
            return f
    return None


_RESOLVERS = {
    "python": _resolve_python,
    "javascript": _resolve_js,
    "typescript": _resolve_js,
    "tsx": _resolve_js,
    "rust": _resolve_rust,
    "go": _resolve_go,
}

# ---------------------------------------------------------------------------
# Symbol line-range lookup
# ---------------------------------------------------------------------------

def _sym_refs(
    names: list[str],
    dep_symbols: dict[str, Symbol],
    dep_file: Path,
    fallback_start: int,
    fallback_end: int,
) -> list[tuple[int, int, str, str]]:
    """
    For each imported name return (line_start, line_end, symbol, type).

    Special names:
      "*"           → whole file, symbol="*",           type="module"
      "__default__" → first symbol in file or whole file
    """
    if not names:
        return [(fallback_start, fallback_end, "", "unknown")]

    total_lines: int | None = None

    def _file_lines() -> int:
        nonlocal total_lines
        if total_lines is None:
            try:
                total_lines = sum(1 for _ in dep_file.open("rb"))
            except OSError:
                total_lines = fallback_end
        return total_lines

    results: list[tuple[int, int, str, str]] = []
    seen: set[tuple[int, int]] = set()

    for name in names:
        if name == "*":
            pair = (1, _file_lines(), "*", "module")
        elif name == "__default__":
            first = next(iter(dep_symbols.values()), None)
            if first:
                pair = (first.line_start, first.line_end, first.name, first.kind)
            else:
                pair = (1, _file_lines(), "__default__", "module")
        else:
            sym = dep_symbols.get(name)
            if sym:
                pair = (sym.line_start, sym.line_end, sym.name, sym.kind)
            else:
                pair = (fallback_start, fallback_end, name, "unknown")

        if (pair[0], pair[1]) not in seen:
            seen.add((pair[0], pair[1]))
            results.append(pair)

    return results

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_dependency_tree(file_symbols: list[FileSymbols], root: Path) -> list[dict]:
    """
    Return the dependency tree::

        [
            {
                "file": "/abs/path/to/file.py",
                "depends_on": [
                    {
                        "file": "/abs/path/dep.py",
                        "line_start": 1,   # location of the symbol in dep.py
                        "line_end": 120
                    }
                ]
            },
            ...
        ]
    """
    file_set: set[Path] = {fs.file.resolve() for fs in file_symbols}

    # Build lookup: resolved file path → {symbol_name: Symbol}
    sym_lookup: dict[Path, dict[str, Symbol]] = {
        fs.file.resolve(): {sym.name: sym for sym in fs.symbols}
        for fs in file_symbols
    }

    root = root.resolve()
    tree: list[dict] = []

    for fs in file_symbols:
        resolver = _RESOLVERS.get(fs.language)
        depends_on: list[dict] = []
        seen_refs: set[tuple[str, int, int]] = set()

        if resolver:
            for imp in fs.imports:
                resolved = resolver(imp.source, fs.file.resolve(), file_set, root)
                if resolved is None or resolved == fs.file.resolve():
                    continue

                dep_syms = sym_lookup.get(resolved, {})
                refs = _sym_refs(
                    imp.imported_names,
                    dep_syms,
                    resolved,
                    imp.line_start,
                    imp.line_end,
                )

                for ls, le, sym_name, sym_type in refs:
                    key = (str(resolved), ls, le)
                    if key not in seen_refs:
                        seen_refs.add(key)
                        depends_on.append({
                            "file": str(resolved),
                            "line_start": ls,
                            "line_end": le,
                            "symbol": sym_name,
                            "type": sym_type,
                        })

        tree.append({
            "file": str(fs.file.resolve()),
            "depends_on": depends_on,
        })

    return tree
