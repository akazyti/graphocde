"""
Build a simple file-level dependency graph.

For every file: which other project files does it import?
No symbols, no line numbers — just edges.

First-party packages (installed via Poetry, npm, go.mod, Cargo.toml) are
resolved to their local source directories so self-referential imports
appear in the graph rather than being silently dropped.
"""

from __future__ import annotations

from pathlib import Path

from .extractor import get_imports, EXTENSION_MAP
from .meta import detect_first_party

# ---------------------------------------------------------------------------
# Path resolvers  (import string → absolute Path within the project)
# Each resolver receives first_party: dict[str, Path] in addition to the
# standard args so it can resolve package-name imports.
# ---------------------------------------------------------------------------

_JS_EXTS  = [".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"]
_JS_INDEX = ["index.js", "index.mjs", "index.ts", "index.tsx"]


def _try_file(path: Path, file_set: set[Path]) -> Path | None:
    """Return *path* if it is in the file set, else None."""
    return path if path in file_set else None


def _resolve_python(
    src: str, current: Path, file_set: set[Path], root: Path,
    first_party: dict[str, Path],
) -> Path | None:
    if not src:
        return None

    if src.startswith("."):
        # Relative import
        dots = len(src) - len(src.lstrip("."))
        mod  = src.lstrip(".")
        base = current.parent
        for _ in range(dots - 1):
            base = base.parent
        candidates = (
            [base / Path(*mod.split(".")).with_suffix(".py"),
             base / Path(*mod.split(".")) / "__init__.py"]
            if mod else [base / "__init__.py"]
        )
    else:
        # Absolute import — check first-party packages first
        top = src.split(".")[0]
        candidates = []

        if top in first_party:
            pkg_root = first_party[top]
            rest = src.split(".")[1:]  # parts after the package name
            if rest:
                rel = Path(*rest)
                candidates += [
                    pkg_root / rel.with_suffix(".py"),
                    pkg_root / rel / "__init__.py",
                ]
            else:
                candidates.append(pkg_root / "__init__.py")

        # Also search from project root / src (catches non-installed packages)
        rel = Path(*src.split("."))
        for sr in (root, root / "src"):
            candidates += [sr / rel.with_suffix(".py"), sr / rel / "__init__.py"]

    return next((c for c in candidates if c in file_set), None)


def _js_try(target: Path, file_set: set[Path]) -> Path | None:
    if target in file_set:
        return target
    for ext in _JS_EXTS:
        for c in (target.with_suffix(ext), Path(str(target) + ext)):
            if c in file_set:
                return c
    for idx in _JS_INDEX:
        if (c := target / idx) in file_set:
            return c
    return None


def _resolve_js(
    src: str, current: Path, file_set: set[Path], root: Path,
    first_party: dict[str, Path],
) -> Path | None:
    if not src:
        return None

    if src.startswith("."):
        return _js_try((current.parent / src).resolve(), file_set)

    # Check first-party (package.json name, tsconfig paths)
    for prefix, pkg_dir in first_party.items():
        if src == prefix:
            return _js_try(pkg_dir, file_set)
        if src.startswith(prefix + "/"):
            rest = src[len(prefix) + 1:]
            return _js_try((pkg_dir / rest).resolve(), file_set)

    return None


def _resolve_rust(
    src: str, current: Path, file_set: set[Path], root: Path,
    first_party: dict[str, Path],
) -> Path | None:
    parts = [p for p in src.replace("::", "/").split("/") if p]
    if not parts:
        return None
    first, rest = parts[0], parts[1:]

    if first == "crate":
        bases = [root / "src"]
    elif first == "super":
        bases = [current.parent.parent]
    elif first == "self":
        bases = [current.parent]
    elif first in first_party:
        # External crate name that is actually this project
        bases = [first_party[first]]
    else:
        return None

    if not rest:
        return None
    rel = Path(*rest)
    for base in bases:
        for c in (base / rel.with_suffix(".rs"), base / rel / "mod.rs"):
            if c.resolve() in file_set:
                return c.resolve()
    return None


def _resolve_go(
    src: str, current: Path, file_set: set[Path], root: Path,
    first_party: dict[str, Path],
) -> Path | None:
    if not src:
        return None

    if src.startswith("."):
        target = (current.parent / src).resolve()
        return next((f for f in file_set if f.suffix == ".go" and f.parent == target), None)

    # Check first-party module prefix (from go.mod)
    for module, pkg_dir in first_party.items():
        if src == module:
            return next((f for f in file_set if f.suffix == ".go" and f.parent == pkg_dir), None)
        if src.startswith(module + "/"):
            rel = src[len(module) + 1:]
            target = (pkg_dir / rel).resolve()
            return next((f for f in file_set if f.suffix == ".go" and f.parent == target), None)

    # Fallback: match by path suffix
    suffix = "/".join(src.split("/"))
    return next((f for f in file_set if f.suffix == ".go" and str(f.parent).endswith(suffix)), None)


_RESOLVERS = {
    "python":     _resolve_python,
    "javascript": _resolve_js,
    "typescript": _resolve_js,
    "tsx":        _resolve_js,
    "rust":       _resolve_rust,
    "go":         _resolve_go,
}

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_graph(files: list[Path], root: Path) -> list[dict]:
    """
    Return::

        [{"file": "/abs/path/file.py", "depends_on": ["/abs/dep.py", ...]}, ...]

    Intra-project dependencies only, including first-party package imports.
    """
    root = root.resolve()
    file_set = {f.resolve() for f in files}
    lang_of  = {f.resolve(): EXTENSION_MAP.get(f.suffix.lower()) for f in files}
    first_party = detect_first_party(root)

    graph: list[dict] = []
    for f in files:
        resolved = f.resolve()
        lang = lang_of.get(resolved)
        resolver = _RESOLVERS.get(lang) if lang else None
        depends_on: list[str] = []
        seen: set[Path] = set()

        if resolver:
            for imp_src in get_imports(resolved):
                dep = resolver(imp_src, resolved, file_set, root, first_party)
                if dep and dep != resolved and dep not in seen:
                    seen.add(dep)
                    depends_on.append(str(dep))

        # Every file appears in the graph; non-parseable ones just have no deps
        graph.append({"file": str(resolved), "depends_on": depends_on})

    return graph
