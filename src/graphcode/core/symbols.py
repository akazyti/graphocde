"""
Language-agnostic symbol and import extractor powered by tree-sitter.

Supported languages: Python, JavaScript, TypeScript, TSX, Go, Rust.
Falls back gracefully to an empty result for unsupported extensions.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tree_sitter import Language, Parser, QueryCursor

# ---------------------------------------------------------------------------
# Language registry
# ---------------------------------------------------------------------------

def _load_languages() -> dict[str, Language]:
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


_LANGUAGES: dict[str, Language] = _load_languages()

EXTENSION_MAP: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".go": "go",
    ".rs": "rust",
}

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class Symbol:
    kind: str          # "function" | "class" | "struct" | "type" | "variable"
    name: str
    line_start: int    # 1-indexed
    line_end: int


@dataclass
class Import:
    raw: str                          # verbatim import text
    source: str                       # module/path string
    line_start: int                   # lines of the import statement itself
    line_end: int
    imported_names: list[str] = field(default_factory=list)
    # Special values in imported_names:
    #   "*"           – namespace / wildcard import (all exports)
    #   "__default__" – default import (export default)


@dataclass
class FileSymbols:
    file: Path
    language: str
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[Import] = field(default_factory=list)

# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------

_QUERIES: dict[str, dict[str, str]] = {
    "python": {
        "symbols": """
            (function_definition name: (identifier) @name) @decl
            (decorated_definition
                definition: (function_definition name: (identifier) @name)) @decl
            (class_definition name: (identifier) @name) @decl
            (assignment left: (identifier) @name) @decl
        """,
        "imports": """
            (import_statement) @imp
            (import_from_statement) @imp
        """,
    },
    "javascript": {
        "symbols": """
            (function_declaration name: (identifier) @name) @decl
            (class_declaration name: (identifier) @name) @decl
            (lexical_declaration
                (variable_declarator name: (identifier) @name)) @decl
            (variable_declaration
                (variable_declarator name: (identifier) @name)) @decl
            (export_statement
                declaration: (lexical_declaration
                    (variable_declarator name: (identifier) @name))) @decl
            (assignment_expression
                left: (member_expression
                    object: (identifier) @_exp (#eq? @_exp "exports")
                    property: (property_identifier) @name)) @decl
            (assignment_expression
                left: (member_expression
                    object: (member_expression
                        object: (identifier) @_mod (#eq? @_mod "module")
                        property: (property_identifier) @_exp2 (#eq? @_exp2 "exports"))
                    property: (property_identifier) @name)) @decl
        """,
        "imports": """
            (import_statement) @imp
            (call_expression
                function: (identifier) @_req (#eq? @_req "require")) @imp
        """,
    },
    "typescript": {
        "symbols": """
            (function_declaration name: (identifier) @name) @decl
            (class_declaration name: (type_identifier) @name) @decl
            (interface_declaration name: (type_identifier) @name) @decl
            (type_alias_declaration name: (type_identifier) @name) @decl
            (lexical_declaration
                (variable_declarator name: (identifier) @name)) @decl
            (variable_declaration
                (variable_declarator name: (identifier) @name)) @decl
            (export_statement
                declaration: (lexical_declaration
                    (variable_declarator name: (identifier) @name))) @decl
        """,
        "imports": """
            (import_statement) @imp
            (call_expression
                function: (identifier) @_req (#eq? @_req "require")) @imp
        """,
    },
    "tsx": {
        "symbols": """
            (function_declaration name: (identifier) @name) @decl
            (class_declaration name: (type_identifier) @name) @decl
            (interface_declaration name: (type_identifier) @name) @decl
            (type_alias_declaration name: (type_identifier) @name) @decl
            (lexical_declaration
                (variable_declarator name: (identifier) @name)) @decl
            (variable_declaration
                (variable_declarator name: (identifier) @name)) @decl
            (export_statement
                declaration: (lexical_declaration
                    (variable_declarator name: (identifier) @name))) @decl
        """,
        "imports": """
            (import_statement) @imp
            (call_expression
                function: (identifier) @_req (#eq? @_req "require")) @imp
        """,
    },
    "go": {
        "symbols": """
            (function_declaration name: (identifier) @name) @decl
            (method_declaration name: (field_identifier) @name) @decl
            (type_declaration
                (type_spec name: (type_identifier) @name)) @decl
        """,
        "imports": """
            (import_spec) @imp
        """,
    },
    "rust": {
        "symbols": """
            (function_item name: (identifier) @name) @decl
            (struct_item name: (type_identifier) @name) @decl
            (enum_item name: (type_identifier) @name) @decl
            (trait_item name: (type_identifier) @name) @decl
            (impl_item type: (type_identifier) @name) @decl
        """,
        "imports": """
            (use_declaration) @imp
        """,
    },
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _node_text(node: Any) -> str:
    return node.text.decode("utf-8", errors="replace") if node.text else ""


def _run_query(lang: Language, query_str: str, root_node: Any) -> list[tuple[int, dict]]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        q = lang.query(query_str)
    cursor = QueryCursor(q)
    return list(cursor.matches(root_node))

# ---------------------------------------------------------------------------
# Import extraction: (source_path, imported_names)
# ---------------------------------------------------------------------------

def _python_import_info(node: Any) -> tuple[str, list[str]]:
    source = ""
    names: list[str] = []

    if node.type == "import_statement":
        # import os  /  import os, sys
        for n in node.children_by_field_name("name"):
            text = _node_text(n).split(".")[0]  # top-level package only
            names.append(text)
        source = names[0] if names else ""

    elif node.type == "import_from_statement":
        mod = node.child_by_field_name("module_name")
        source = _node_text(mod) if mod else ""

        for n in node.children_by_field_name("name"):
            if n.type == "dotted_name":
                names.append(_node_text(n))
            elif n.type == "aliased_import":
                # from foo import bar as b  →  original name is "bar"
                orig = n.child_by_field_name("name")
                if orig:
                    names.append(_node_text(orig))
            elif n.type == "wildcard_import":
                names.append("*")

    return source, names


def _js_import_info(node: Any) -> tuple[str, list[str]]:
    source = ""
    names: list[str] = []

    if node.type == "import_statement":
        src_node = node.child_by_field_name("source")
        if src_node:
            source = _node_text(src_node).strip("'\"`")

        # Walk the import_clause for imported names
        for child in node.named_children:
            if child.type != "import_clause":
                continue
            for part in child.named_children:
                if part.type == "identifier":
                    # default import  e.g. `import React from '...'`
                    names.append("__default__")
                elif part.type == "named_imports":
                    # { foo, bar as b }
                    for spec in part.named_children:
                        if spec.type == "import_specifier":
                            name_node = spec.child_by_field_name("name")
                            if name_node:
                                names.append(_node_text(name_node))
                elif part.type == "namespace_import":
                    # * as X
                    names.append("*")

    elif node.type == "call_expression":
        # Patterns handled:
        #   require('./path')                       → *
        #   const { foo, bar } = require('./path')  → foo, bar
        #   const { baz: renamed } = require(...)   → baz
        #   require('./path').method                → method
        args = node.child_by_field_name("arguments")
        if args and args.named_child_count > 0:
            source = _node_text(args.named_child(0)).strip("'\"`")

        parent = node.parent

        if parent and parent.type == "member_expression":
            # require('./utils').methods — extract the property name
            prop = parent.child_by_field_name("property")
            if prop:
                names.append(_node_text(prop))
            else:
                names.append("*")

        elif parent and parent.type == "variable_declarator":
            name_node = parent.child_by_field_name("name")
            if name_node and name_node.type == "object_pattern":
                # const { foo, bar } = require(...)
                for child in name_node.named_children:
                    if child.type == "shorthand_property_identifier_pattern":
                        names.append(_node_text(child))
                    elif child.type == "pair_pattern":
                        key = child.child_by_field_name("key")
                        if key:
                            names.append(_node_text(key))
            else:
                # const x = require(...) — whole module
                names.append("*")

        else:
            names.append("*")

    return source, names


def _go_import_info(node: Any) -> tuple[str, list[str]]:
    # import_spec: optional alias + path string
    source = ""
    for child in node.named_children:
        if child.type == "interpreted_string_literal":
            content = child.child_by_field_name("content")
            source = _node_text(content) if content else _node_text(child).strip('"')
    # Go uses pkg.Symbol syntax; we don't extract specific names here
    return source, ["*"]


def _rust_import_info(node: Any) -> tuple[str, list[str]]:
    for child in node.named_children:
        return _node_text(child), []
    return "", []


_IMPORT_INFO: dict[str, Any] = {
    "python": _python_import_info,
    "javascript": _js_import_info,
    "typescript": _js_import_info,
    "tsx": _js_import_info,
    "go": _go_import_info,
    "rust": _rust_import_info,
}

# ---------------------------------------------------------------------------
# Symbol kind map
# ---------------------------------------------------------------------------

# Language-agnostic kinds used throughout the output.
# All language-specific terms collapse into: function | class | variable | module | unknown
_DECL_KIND: dict[str, str] = {
    "function_definition": "function",
    "decorated_definition": "function",
    "function_declaration": "function",
    "function_item": "function",
    "method_declaration": "function",
    "class_definition": "class",
    "class_declaration": "class",
    "interface_declaration": "class",   # TS interface
    "type_alias_declaration": "class",  # TS type alias
    "type_declaration": "class",        # Go type
    "struct_item": "class",             # Rust struct
    "enum_item": "class",               # Rust enum
    "trait_item": "class",              # Rust trait
    "impl_item": "class",               # Rust impl block
    "lexical_declaration": "variable",
    "variable_declaration": "variable",
    "export_statement": "variable",
    "assignment": "variable",
    "assignment_expression": "variable",
}

# Value node types that indicate the variable holds a function or class
_FUNC_VALUE_TYPES = {"arrow_function", "function_expression", "function"}
_CLASS_VALUE_TYPES = {"class", "class_expression"}


def _refine_kind(decl_node: Any, base_kind: str) -> str:
    """
    For variable-like declarations, inspect the assigned value to return a
    more accurate kind: 'function', 'class', or keep 'variable'.
    """
    if base_kind != "variable":
        return base_kind

    # Walk into export_statement → lexical_declaration if needed
    node = decl_node
    if node.type == "export_statement":
        decl = node.child_by_field_name("declaration")
        node = decl if decl else node

    # For assignments, check the right-hand / value side
    if node.type in ("lexical_declaration", "variable_declaration"):
        for child in node.named_children:
            if child.type == "variable_declarator":
                value = child.child_by_field_name("value")
                if value is not None:
                    if value.type in _FUNC_VALUE_TYPES:
                        return "function"
                    if value.type in _CLASS_VALUE_TYPES:
                        return "class"

    elif node.type in ("assignment", "assignment_expression"):
        value = node.child_by_field_name("right")
        if value is None:
            children = node.named_children
            value = children[-1] if children else None
        if value is not None:
            if value.type in _FUNC_VALUE_TYPES:
                return "function"
            if value.type in _CLASS_VALUE_TYPES:
                return "class"

    return "variable"

# ---------------------------------------------------------------------------
# Core extraction
# ---------------------------------------------------------------------------

def extract_symbols(file_path: Path) -> FileSymbols:
    """Parse *file_path* and return its symbols and imports."""
    ext = file_path.suffix.lower()
    lang_name = EXTENSION_MAP.get(ext)
    result = FileSymbols(file=file_path, language=lang_name or "unknown")

    if lang_name is None or lang_name not in _LANGUAGES:
        return result

    lang = _LANGUAGES[lang_name]
    queries = _QUERIES.get(lang_name, {})
    info_fn = _IMPORT_INFO.get(lang_name)

    try:
        source_bytes = file_path.read_bytes()
    except OSError:
        return result

    parser = Parser(lang)
    tree = parser.parse(source_bytes)
    root = tree.root_node

    # --- symbols ---
    sym_query = queries.get("symbols", "")
    if sym_query:
        seen_syms: set[tuple[str, int]] = set()
        for _idx, caps in _run_query(lang, sym_query, root):
            decl_nodes = caps.get("decl", [])
            name_nodes = caps.get("name", [])
            if not decl_nodes:
                continue
            decl = decl_nodes[0]
            name = _node_text(name_nodes[0]) if name_nodes else ""
            line_start = decl.start_point[0] + 1
            # Deduplicate: a const arrow fn may match both the function query
            # and the broad variable query — keep the first (more specific) match.
            if (name, line_start) in seen_syms:
                continue
            seen_syms.add((name, line_start))
            base_kind = _DECL_KIND.get(decl.type, "symbol")
            kind = _refine_kind(decl, base_kind)
            result.symbols.append(Symbol(
                kind=kind,
                name=name,
                line_start=line_start,
                line_end=decl.end_point[0] + 1,
            ))

    # --- imports ---
    imp_query = queries.get("imports", "")
    if imp_query and info_fn:
        seen: set[tuple[int, int]] = set()
        for _idx, caps in _run_query(lang, imp_query, root):
            imp_nodes = caps.get("imp", [])
            if not imp_nodes:
                continue
            node = imp_nodes[0]
            key = (node.start_point[0], node.end_point[0])
            if key in seen:
                continue
            seen.add(key)
            source_str, imported_names = info_fn(node)
            result.imports.append(Import(
                raw=_node_text(node),
                source=source_str,
                line_start=node.start_point[0] + 1,
                line_end=node.end_point[0] + 1,
                imported_names=imported_names,
            ))

    return result
