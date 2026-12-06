import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The sample export as converted on the cutover day. Tests use this frozen copy, not schedule/,
# which changes with every schedule pull request. test_convert keeps it equal to the converter's output.
CONVERTED = ROOT / "tests" / "data" / "converted"
sys.path.insert(0, str(ROOT))


def write(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (directory / name).write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
    return directory


def find(problems, rule, line=None, phrase=None, severity=None):
    return [p for p in problems
            if p.rule == rule
            and (line is None or p.line == line)
            and (phrase is None or phrase in p.message + "\n" + p.hint)
            and (severity is None or p.severity == severity)]
