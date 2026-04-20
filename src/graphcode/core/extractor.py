"""
Extract raw import source strings from source files.

Uses tree-sitter for accuracy across languages. Returns only the
module/path strings — no symbols, no line numbers.
"""

from __future__ import annotations

import warnings
from pathlib import Path
from tree_sitter import Language, Parser, QueryCursor

# ---------------------------------------------------------------------------
# Language loading
# ---------------------------------------------------------------------------

def _load() -> dict[str, Language]:
    langs: dict[str, Language] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            import tree_sitter_python as m
            langs["python"] = Language(m.language())
        except ImportError:
            pass
        try:
            import tree_sitter_javascript as m
            langs["javascript"] = Language(m.language())
        except ImportError:
            pass
        try:
            import tree_sitter_typescript as m
            langs["typescript"] = Language(m.language_typescript())
            langs["tsx"] = Language(m.language_tsx())
        except ImportError:
            pass
        try:
            import tree_sitter_go as m
            langs["go"] = Language(m.language())
        except ImportError:
            pass
        try:
            import tree_sitter_rust as m
            langs["rust"] = Language(m.language())
        except ImportError:
            pass
    return langs


_LANGS = _load()

EXTENSION_MAP: dict[str, str] = {
    ".py":  "python",
    ".js":  "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts":  "typescript",
    ".tsx": "tsx",
    ".go":  "go",
    ".rs":  "rust",
}

# ---------------------------------------------------------------------------
# Per-language config: (query, source_extractor)
# source_extractor(node) -> str | None
# ---------------------------------------------------------------------------

def _txt(node) -> str:
    return node.text.decode("utf-8", errors="replace") if node.text else ""


def _py_source(node) -> str | None:
    if node.type == "import_statement":
        names = node.children_by_field_name("name")
        return _txt(names[0]).split(".")[0] if names else None
    if node.type == "import_from_statement":
        mod = node.child_by_field_name("module_name")
        return _txt(mod) if mod else None
    return None


def _js_source(node) -> str | None:
    if node.type == "import_statement":
        src = node.child_by_field_name("source")
        return _txt(src).strip("'\"`") if src else None
    if node.type == "call_expression":
        args = node.child_by_field_name("arguments")
        if args and args.named_child_count > 0:
            return _txt(args.named_child(0)).strip("'\"`")
    return None


def _go_source(node) -> str | None:
    for child in node.named_children:
        if child.type == "interpreted_string_literal":
            content = child.child_by_field_name("content")
            return _txt(content) if content else _txt(child).strip('"')
    return None


def _rust_source(node) -> str | None:
    for child in node.named_children:
        return _txt(child)
    return None


_CONFIGS: dict[str, tuple[str, object]] = {
    "python": (
        "(import_statement) @imp  (import_from_statement) @imp",
        _py_source,
    ),
    "javascript": (
        '(import_statement) @imp  (call_expression function: (identifier) @_r (#eq? @_r "require")) @imp',
        _js_source,
    ),
    "typescript": (
        '(import_statement) @imp  (call_expression function: (identifier) @_r (#eq? @_r "require")) @imp',
        _js_source,
    ),
    "tsx": (
        '(import_statement) @imp  (call_expression function: (identifier) @_r (#eq? @_r "require")) @imp',
        _js_source,
    ),
    "go":   ("(import_spec) @imp",     _go_source),
    "rust": ("(use_declaration) @imp", _rust_source),
}

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get_imports(file: Path) -> list[str]:
    """Return import source strings found in *file* (order-preserving, no duplicates)."""
    lang_name = EXTENSION_MAP.get(file.suffix.lower())
    if not lang_name or lang_name not in _LANGS:
        return []

    try:
        source = file.read_bytes()
    except OSError:
        return []

    lang = _LANGS[lang_name]
    query_str, extractor = _CONFIGS[lang_name]

    tree = Parser(lang).parse(source)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        q = lang.query(query_str)

    seen: set[str] = set()
    results: list[str] = []
    for _, caps in QueryCursor(q).matches(tree.root_node):
        nodes = caps.get("imp", [])
        if not nodes:
            continue
        src = extractor(nodes[0])
        if src and src not in seen:
            seen.add(src)
            results.append(src)

    return results
