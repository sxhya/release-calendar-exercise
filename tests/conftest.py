import datetime as dt
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from release_calendar import model, validate  # noqa: E402

TODAY = dt.date(2026, 12, 5)


def write(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (directory / name).write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
    return directory


def check(directory: Path, base: Path | None = None, today: dt.date = TODAY) -> list[model.Problem]:
    schedule, problems = model.load_schedule(directory, directory)
    base_schedule = model.load_schedule(base)[0] if base else None
    return validate.validate(schedule, problems, base=base_schedule, today=today)


def find(problems, rule, line=None, phrase=None, severity=None):
    """Problems matching rule (and optional line / phrase in message+hint / severity)."""
    out = []
    for p in problems:
        if p.rule != rule:
            continue
        if line is not None and p.line != line:
            continue
        if phrase is not None and phrase not in p.message + "\n" + p.hint:
            continue
        if severity is not None and p.severity != severity:
            continue
        out.append(p)
    return out


@pytest.fixture
def run(tmp_path):
    """run({'alpha.yaml': '...'}) -> problems. Optional base={...} files and today=date."""
    def _run(files, base=None, today=TODAY):
        head = write(tmp_path / "head", files)
        base_dir = write(tmp_path / "base", base) if base is not None else None
        return check(head, base_dir, today)
    return _run
