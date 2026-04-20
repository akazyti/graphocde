"""
Serialization utilities for the dependency graph.

Internal graph format (absolute paths):
    [{"file": "/abs/path", "depends_on": ["/abs/dep1", ...]}, ...]

Serialized JSON format (compressed):
    {"basepath": "/abs/root", "files": [{"file": "rel/path", "depends_on": ["rel/dep"]}, ...]}

Importable standalone — no dependency on the analysis pipeline.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path


# ---------------------------------------------------------------------------
# Compress / expand  (absolute ↔ basepath + relative)
# ---------------------------------------------------------------------------

def _compress(graph: list[dict]) -> dict:
    """Convert absolute-path graph to {basepath, files} with relative paths."""
    all_paths = [e["file"] for e in graph]
    if not all_paths:
        return {"basepath": "", "files": []}

    basepath = os.path.commonpath(all_paths)
    base = Path(basepath)

    def rel(p: str) -> str:
        return str(Path(p).relative_to(base))

    return {
        "basepath": basepath,
        "files": [
            {"file": rel(e["file"]), "depends_on": [rel(d) for d in e["depends_on"]]}
            for e in graph
        ],
    }


def _expand(data: dict) -> list[dict]:
    """Reconstruct absolute-path graph from {basepath, files}."""
    base = Path(data["basepath"])
    return [
        {
            "file": str(base / e["file"]),
            "depends_on": [str(base / d) for d in e["depends_on"]],
        }
        for e in data["files"]
    ]


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------

def to_json(graph: list[dict]) -> str:
    return json.dumps(_compress(graph), indent=2, ensure_ascii=False)


def save(graph: list[dict], path: Path | str) -> Path:
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_json(graph), encoding="utf-8")
    return path


def load(path: Path | str) -> list[dict]:
    """Load a saved graph and return it with absolute paths restored."""
    return _expand(json.loads(Path(path).read_text(encoding="utf-8")))


# ---------------------------------------------------------------------------
# Visualization helpers  (work on the internal absolute-path graph)
# ---------------------------------------------------------------------------

def _label(file: str, all_files: list[str]) -> str:
    name = Path(file).name
    if sum(1 for f in all_files if Path(f).name == name) == 1:
        return name
    parts = Path(file).parts
    return "/".join(parts[-2:]) if len(parts) >= 2 else name


def _node_id(file: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]", "_", file).strip("_")


def to_mermaid(graph: list[dict]) -> str:
    """Paste output at https://mermaid.live"""
    all_files = [e["file"] for e in graph]
    lines = ["flowchart TD"]
    for entry in graph:
        nid   = _node_id(entry["file"])
        label = _label(entry["file"], all_files)
        lines.append(f'    {nid}["{label}"]')
    has_edges = False
    for entry in graph:
        src = _node_id(entry["file"])
        for dep in entry["depends_on"]:
            lines.append(f"    {src} --> {_node_id(dep)}")
            has_edges = True
    if not has_edges:
        lines.append("    %% no dependencies found")
    return "\n".join(lines)


def to_dot(graph: list[dict]) -> str:
    """Paste output at https://dreampuf.github.io/GraphvizOnline"""
    all_files = [e["file"] for e in graph]
    lines = [
        "digraph dependencies {",
        '    rankdir=LR;',
        '    node [shape=box, style="rounded,filled", fillcolor="#dae8fc", fontname="Helvetica"];',
        '    edge [color="#555555"];',
    ]
    for entry in graph:
        nid   = _node_id(entry["file"])
        label = _label(entry["file"], all_files).replace('"', '\\"')
        lines.append(f'    {nid} [label="{label}"];')
    for entry in graph:
        src = _node_id(entry["file"])
        for dep in entry["depends_on"]:
            lines.append(f"    {src} -> {_node_id(dep)};")
    lines.append("}")
    return "\n".join(lines)
