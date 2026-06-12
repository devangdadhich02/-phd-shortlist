"""
main.py – CLI entry point for the PhD Shortlist Builder.

Usage examples
--------------
# Generate shortlist for one student profile:
  python main.py run --profile student_profiles/sample_student.json

# Ingest outcome feedback CSV:
  python main.py ingest-outcomes --csv outcomes/results.csv

# Show current feedback store summary:
  python main.py feedback-summary

Single-command run (for reproducibility requirement §5 Req 6):
  python main.py run --profile student_profiles/sample_student.json
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table

app = typer.Typer(
    name="phd-shortlist",
    help="Builds a ranked PhD supervisor shortlist from a student profile.",
    add_completion=False,
)
console = Console()


# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(message)s",
        handlers=[RichHandler(console=console, rich_tracebacks=True, show_time=False)],
    )
    # Silence noisy third-party loggers
    for lib in ("httpx", "httpcore", "openai"):
        logging.getLogger(lib).setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

@app.command()
def run(
    profile: Path = typer.Option(
        ...,
        "--profile",
        "-p",
        help="Path to student profile JSON file.",
        exists=True,
        readable=True,
    ),
    output_dir: Path = typer.Option(
        Path("sample_output"),
        "--output-dir",
        "-o",
        help="Directory to write the output shortlist JSON.",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Enable debug logging."),
) -> None:
    """
    Generate a PhD supervisor shortlist for a single student profile.
    """
    _setup_logging(verbose)

    # Lazy imports keep startup fast and avoid import errors if deps not installed
    from phd_shortlist.models import StudentProfile
    from phd_shortlist.pipeline import run_pipeline
    from phd_shortlist.config import cfg

    if not cfg.OPENAI_API_KEY:
        console.print(
            "[bold yellow]Warning: OPENAI_API_KEY not set. "
            "LLM-based domain filter and why_match generation will use fallbacks."
        )

    with open(profile) as f:
        raw = json.load(f)

    try:
        student = StudentProfile(**raw)
    except Exception as exc:
        console.print(f"[bold red]Invalid student profile: {exc}")
        raise typer.Exit(code=1)

    console.print(
        f"\n[bold]Student:[/bold] {student.name} ({student.student_id})\n"
        f"[bold]Areas:[/bold] {', '.join(student.research_interests)}\n"
        f"[bold]Target countries:[/bold] {', '.join(student.target_countries)}\n"
        f"[bold]Target intake:[/bold] {student.target_intake}\n"
    )

    out_path = run_pipeline(student, output_dir)
    console.print(f"\n[bold green]Done! Shortlist saved to: {out_path}")


@app.command(name="ingest-outcomes")
def ingest_outcomes(
    csv_file: Path = typer.Option(
        ...,
        "--csv",
        help="Path to outcomes CSV file.",
        exists=True,
        readable=True,
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """
    Ingest an outcomes CSV to update the supervisor reputation store.

    Expected CSV columns: student_id, supervisor_id, institution, area, sent_at, outcome
    """
    _setup_logging(verbose)
    from phd_shortlist.feedback_loop import ingest_outcomes as _ingest

    _ingest(str(csv_file))
    console.print("[bold green]Outcomes ingested successfully.")


@app.command(name="feedback-summary")
def feedback_summary() -> None:
    """Print a summary of the current feedback store."""
    from phd_shortlist.feedback_loop import outcome_summary

    summary = outcome_summary()
    table = Table(title="Feedback Store Summary")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")

    table.add_row("Tracked supervisor-area pairs", str(summary["tracked_supervisor_area_pairs"]))
    table.add_row("Positive outcomes (ADMIT/INTERVIEW/POSITIVE_REPLY)", str(summary["positive_outcomes"]))
    table.add_row("Negative outcomes (REJECT/BOUNCE/WRONG_PERSON)", str(summary["negative_outcomes"]))
    table.add_row("Neutral outcomes (NO_REPLY/OUT_OF_OFFICE)", str(summary["neutral_outcomes"]))
    if summary["overall_positive_rate"] is not None:
        table.add_row("Overall positive rate", f"{summary['overall_positive_rate']:.1%}")

    console.print(table)


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app()
