"""CLI entry point for graphcode."""

from __future__ import annotations

from pathlib import Path

import click

from .core.scanner import scan_files
from .core.extractor import EXTENSION_MAP
from .core.graph import build_graph
from .core import output as out_util

_FORMATS = ("json", "mermaid", "dot")


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.argument("project_path", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option(
    "--output", "-o",
    default=None,
    type=click.Path(path_type=Path),
    help="Write output to this file (default: <project>/graphcode_deps.<ext>).",
)
@click.option(
    "--format", "-f", "fmt",
    default="json",
    type=click.Choice(_FORMATS, case_sensitive=False),
    show_default=True,
    help="Output format: json | mermaid | dot.",
)
@click.option(
    "--stdout",
    is_flag=True,
    default=False,
    help="Print to stdout instead of writing a file.",
)
@click.option(
    "--ignore", "-i",
    default="",
    help="Comma-separated folders/patterns to ignore (e.g. node_modules,dist,.venv).",
)
@click.option(
    "--verbose", "-v",
    is_flag=True,
    default=False,
    help="Print progress information.",
)
def analyze(
    project_path: Path,
    output: Path | None,
    fmt: str,
    stdout: bool,
    ignore: str,
    verbose: bool,
) -> None:
    """Analyze PROJECT_PATH and produce a file dependency graph."""

    def log(msg: str) -> None:
        if verbose:
            click.echo(msg, err=True)

    extra_ignore = [p.strip() for p in ignore.split(",") if p.strip()]

    log(f"Scanning {project_path} ...")
    if extra_ignore:
        log(f"  Ignoring: {extra_ignore}")
    all_files = scan_files(project_path, extra_ignore=extra_ignore)
    parseable = sum(1 for f in all_files if f.suffix.lower() in EXTENSION_MAP)
    log(f"  {len(all_files)} total files, {parseable} parseable.")

    log("Building dependency graph ...")
    graph = build_graph(all_files, project_path)

    fmt = fmt.lower()
    if fmt == "mermaid":
        rendered = out_util.to_mermaid(graph)
        default_ext = ".mmd"
    elif fmt == "dot":
        rendered = out_util.to_dot(graph)
        default_ext = ".dot"
    else:
        rendered = out_util.to_json(graph)
        default_ext = ".json"

    if stdout:
        click.echo(rendered)
    else:
        dest = output or (project_path / f"graphcode_deps{default_ext}")
        dest = Path(dest).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(rendered, encoding="utf-8")
        click.echo(f"Output written to: {dest}")


def main() -> None:
    analyze()


if __name__ == "__main__":
    main()
