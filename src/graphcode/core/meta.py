"""
Detect first-party package names from project config files.

Returns a mapping of  import_prefix -> local directory  so the resolvers
can treat imports like `from graphcode.core import X` the same as relative
imports when `graphcode` is this project's own package.

Supported config files:
  Python  : pyproject.toml, setup.cfg, setup.py (name only)
  JS/TS   : package.json, tsconfig.json (paths / baseUrl)
  Go      : go.mod
  Rust    : Cargo.toml
"""

from __future__ import annotations

import json
import re
from pathlib import Path


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _read_toml(path: Path) -> dict:
    try:
        import tomllib  # Python 3.11+
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except ImportError:
        pass
    try:
        import tomli  # third-party fallback
        return tomli.loads(path.read_text(encoding="utf-8"))
    except ImportError:
        pass
    # Minimal regex fallback — good enough for simple name = "..." values
    return _toml_regex_parse(path.read_text(encoding="utf-8"))


def _toml_regex_parse(text: str) -> dict:
    """Very minimal TOML parser — extracts top-level and one-level-deep keys."""
    result: dict = {}
    section: dict = result
    section_name = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and not line.startswith("[["):
            section_name = line.strip("[]").strip()
            node = result
            for part in section_name.split("."):
                node = node.setdefault(part, {})
            section = node
        elif "=" in line and not line.startswith("#"):
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            section[key] = val
    return result


def _norm(name: str) -> str:
    """Normalize package name: hyphens → underscores (Python convention)."""
    return name.replace("-", "_")


# ---------------------------------------------------------------------------
# Per-ecosystem detectors
# Each returns {import_prefix: candidate_directory_path}
# ---------------------------------------------------------------------------

def _python(root: Path) -> dict[str, Path]:
    mapping: dict[str, Path] = {}

    # pyproject.toml
    ppt = root / "pyproject.toml"
    if ppt.exists():
        try:
            data = _read_toml(ppt)
        except Exception:
            data = {}
        name = (
            data.get("project", {}).get("name")
            or data.get("tool", {}).get("poetry", {}).get("name")
        )
        if name:
            pkg = _norm(name)
            # Honour explicit packages list from Poetry
            pkgs = data.get("tool", {}).get("poetry", {}).get("packages", [])
            if pkgs and isinstance(pkgs, list) and isinstance(pkgs[0], dict):
                for entry in pkgs:
                    include = _norm(entry.get("include", pkg))
                    from_dir = entry.get("from", "")
                    candidate = root / from_dir / include if from_dir else root / include
                    if candidate.is_dir():
                        mapping[include] = candidate
            # Fallback: look for the package directory
            if not mapping:
                for base in (root / "src" / pkg, root / pkg):
                    if base.is_dir():
                        mapping[pkg] = base
                        break

    # setup.cfg
    cfg = root / "setup.cfg"
    if cfg.exists() and not mapping:
        m = re.search(r"^\s*name\s*=\s*(.+)$", cfg.read_text(), re.MULTILINE)
        if m:
            pkg = _norm(m.group(1).strip())
            for base in (root / "src" / pkg, root / pkg):
                if base.is_dir():
                    mapping[pkg] = base
                    break

    return mapping


def _javascript(root: Path) -> dict[str, Path]:
    mapping: dict[str, Path] = {}

    pkg_json = root / "package.json"
    if pkg_json.exists():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        name = data.get("name", "")
        # Strip scope (@scope/name → name)
        bare = name.split("/")[-1] if "/" in name else name
        if bare:
            # The package maps to the project root itself
            mapping[name] = root
            if bare != name:
                mapping[bare] = root

    # tsconfig.json paths / baseUrl
    tsconfig = root / "tsconfig.json"
    if tsconfig.exists():
        try:
            # Strip comments for JSON parse
            text = re.sub(r"//.*", "", tsconfig.read_text(encoding="utf-8"))
            data = json.loads(text)
        except Exception:
            data = {}
        opts = data.get("compilerOptions", {})
        base_url = opts.get("baseUrl", "")
        base = (root / base_url).resolve() if base_url else root

        for alias, targets in opts.get("paths", {}).items():
            # Remove trailing /* globs
            clean_alias = alias.rstrip("/*")
            if targets and isinstance(targets, list):
                target = (base / targets[0].rstrip("/*")).resolve()
                if target.exists():
                    mapping[clean_alias] = target

    return mapping


def _go(root: Path) -> dict[str, Path]:
    """Returns {module_prefix: root} so 'module/pkg' resolves to root/pkg."""
    go_mod = root / "go.mod"
    if not go_mod.exists():
        return {}
    m = re.search(r"^module\s+(\S+)", go_mod.read_text(), re.MULTILINE)
    if not m:
        return {}
    module = m.group(1)
    return {module: root}


def _rust(root: Path) -> dict[str, Path]:
    cargo = root / "Cargo.toml"
    if not cargo.exists():
        return {}
    try:
        data = _read_toml(cargo)
    except Exception:
        return {}
    name = data.get("package", {}).get("name", "")
    if not name:
        return {}
    pkg = _norm(name)
    src = root / "src"
    return {pkg: src} if src.is_dir() else {}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def detect_first_party(root: Path) -> dict[str, Path]:
    """
    Return a mapping of  import_prefix -> local_directory  for all
    first-party packages detected in *root*.

    Example::

        {"graphcode": Path("/project/src/graphcode"),
         "my-app":    Path("/project")}
    """
    root = root.resolve()
    mapping: dict[str, Path] = {}
    for detector in (_python, _javascript, _go, _rust):
        try:
            mapping.update(detector(root))
        except Exception:
            pass
    return mapping
