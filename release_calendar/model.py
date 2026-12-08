"""The schedule: products, versions, EAPs, RCs and releases, loaded from schedule/<product>.yaml.

Loading never stops at the first problem: structural problems are collected as
Problems (with file and line) and whatever could be read is returned.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

import yaml

DOC = "docs/1-schedule.md"
# YEAR.V for a major version, YEAR.V.W (W >= 1) for its updates. YEAR.V.0 is written YEAR.V.
VERSION_RE = re.compile(r"^(?P<year>\d{4})\.(?P<minor>[1-9]\d*)(?:\.(?P<update>[1-9]\d*))?$")
ZERO_UPDATE_RE = re.compile(r"^(?P<major>\d{4}\.[1-9]\d*)\.0+$")
PRODUCT_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


NUMBERED = {"eap": "EAP", "rc": "RC"}   # numbered milestone kinds, in publication order, and their labels


def version_number(version: str) -> tuple[int, int, int] | None:
    """(year, minor, update) for YEAR.V or YEAR.V.W, else None; update is 0 for a major version such as 2027.1."""
    m = VERSION_RE.match(version)
    return (int(m["year"]), int(m["minor"]), int(m["update"] or 0)) if m else None


def milestone_label(kind: str, n: int | None) -> str:
    return "Release" if kind == "release" else f"{NUMBERED[kind]} {n}"


def milestone_key(product_id: str, version: str, kind: str, n: int | None) -> str:
    """e.g. alpha/2027.1/eap1: the calendar event's key, also used by the converter's adoption map."""
    return f"{product_id}/{version}/{'release' if kind == 'release' else f'{kind}{n}'}"


@dataclass(frozen=True)
class Problem:
    rule: str
    file: str
    line: int | None
    message: str
    hint: str = ""
    severity: str = "error"   # warnings are reported but don't fail the check

    def format(self) -> str:
        where = f"{self.file}:{self.line}" if self.line else self.file
        text = f"{where}: {self.severity}: {self.message}"
        return text + "".join(f"\n    {line}" for line in self.hint.splitlines())


@dataclass
class Milestone:
    kind: str                 # "eap", "rc" or "release"
    n: int | None             # EAP or RC number
    freeze: dt.date | None    # the build is cut; this is what automation acts on
    date: dt.date | None      # publication
    note: str
    line: int

    @property
    def label(self) -> str:
        return milestone_label(self.kind, self.n)


@dataclass
class Version:
    version: str
    line: int
    branch: str | None = None     # the branch the builds are cut from; not checked yet
    eaps: list[Milestone] = field(default_factory=list)
    rcs: list[Milestone] = field(default_factory=list)
    release: Milestone | None = None

    def number(self) -> tuple[int, int, int] | None:
        """(year, minor, update); update is 0 for a major version such as 2027.1."""
        return version_number(self.version)

    @property
    def major(self) -> tuple[int, int] | None:
        """(year, minor): the major version this one is, or updates."""
        n = self.number()
        return n[:2] if n else None

    def numbered(self, kind: str) -> list[Milestone]:
        return self.eaps if kind == "eap" else self.rcs

    @property
    def milestones(self) -> list[Milestone]:
        return self.eaps + self.rcs + ([self.release] if self.release else [])


@dataclass
class Product:
    id: str
    name: str
    file: str
    line: int
    versions: list[Version] = field(default_factory=list)
    name_line: int | None = None
    renamed_from: str = ""    # confirms a rename in the change that makes it
    repository: str | None = None   # GitHub repository, owner/name; not checked yet

    def title(self, v: Version, m: Milestone) -> str:
        return f"{self.name} {v.version} {m.label}"

    def key(self, v: Version, m: Milestone) -> str:
        return milestone_key(self.id, v.version, m.kind, m.n)


@dataclass
class Schedule:
    products: list[Product]

    def milestones(self) -> Iterator[tuple[Product, Version, Milestone]]:
        for p in self.products:
            for v in p.versions:
                for m in v.milestones:
                    yield p, v, m


# YAML loading that keeps line numbers and rejects duplicate keys.

class LMap(dict):
    line: int
    lines: dict[str, int]


class DuplicateKey(Exception):
    def __init__(self, key: str, line: int, first: int):
        self.key, self.line, self.first = key, line, first


class _Loader(yaml.SafeLoader):
    pass


# Dates stay strings, so that 2027-02-30 or 2027-2-3 get a proper message.
_Loader.yaml_implicit_resolvers = {
    ch: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for ch, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _construct_map(loader: _Loader, node: yaml.MappingNode) -> LMap:
    m = LMap()
    m.line, m.lines = node.start_mark.line + 1, {}
    for knode, vnode in node.value:
        key = str(loader.construct_object(knode, deep=True))
        if key in m.lines:
            raise DuplicateKey(key, knode.start_mark.line + 1, m.lines[key])
        m[key] = loader.construct_object(vnode, deep=True)
        m.lines[key] = vnode.start_mark.line + 1
    return m


_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_map)

PRODUCT_KEYS = {"product", "name", "versions"}   # all required
PRODUCT_OPTIONAL_KEYS = {"renamed_from", "repository"}
VERSION_KEYS = {"version", "branch", "eaps", "rcs", "release"}
NUMBERED_KEYS = {"n", "freeze", "date", "note"}     # an EAP or an RC
RELEASE_KEYS = {"freeze", "date", "note"}


class _FileLoader:
    def __init__(self, path: Path, display: str):
        self.path, self.file = path, display
        self.problems: list[Problem] = []

    def err(self, line: int | None, message: str, hint: str = "", rule: str = "structure") -> None:
        self.problems.append(Problem(rule, self.file, line, message, hint))

    def check_keys(self, m: LMap, allowed: set[str], required: set[str], what: str) -> None:
        for k in m:
            if k not in allowed:
                close = difflib.get_close_matches(k, allowed, n=1)
                hint = f"Did you mean '{close[0]}'?" if close else f"Allowed fields: {', '.join(sorted(allowed))}."
                self.err(m.lines[k], f"{what}: unknown field '{k}'.", hint)
        for k in sorted(required - m.keys()):
            self.err(m.line, f"{what}: required field '{k}' is missing.",
                     f"Required here: {', '.join(sorted(required))}. See {DOC}.")

    def date(self, m: LMap, key: str, what: str) -> dt.date | None:
        if m.get(key) is None:
            return None
        text = str(m[key])
        if not DATE_RE.match(text):
            self.err(m.lines[key], f"{what}: {key} '{text}' is not a date.", "Write dates as YYYY-MM-DD.")
            return None
        try:
            return dt.date.fromisoformat(text)
        except ValueError as e:
            self.err(m.lines[key], f"{what}: {key} '{text}' is not a real date ({e}).")
            return None

    def load(self) -> Product | None:
        try:
            data = yaml.load(self.path.read_text(encoding="utf-8"), Loader=_Loader)
        except DuplicateKey as e:
            self.err(e.line, f"field '{e.key}' appears twice in the same block (first on line {e.first}).",
                     "YAML keeps only the last one silently. Remove one of them.", rule="yaml")
            return None
        except yaml.YAMLError as e:
            mark = getattr(e, "problem_mark", None)
            self.err(mark.line + 1 if mark else None, f"not valid YAML: {getattr(e, 'problem', e)}.",
                     "Check the indentation and that every 'key: value' has a space after the colon.", rule="yaml")
            return None
        if not isinstance(data, LMap):
            self.err(1, "the file must be a mapping with 'product', 'name' and 'versions'.", f"See {DOC}.")
            return None

        self.check_keys(data, PRODUCT_KEYS | PRODUCT_OPTIONAL_KEYS, PRODUCT_KEYS, "product file")
        pid = str(data.get("product", self.path.stem))
        line = data.lines.get("product", 1)
        if not PRODUCT_ID_RE.match(pid):
            self.err(line, f"product ID '{pid}' is not valid.", "Use lowercase letters, digits and dashes, e.g. 'alpha'.")
        if pid != self.path.stem:
            self.err(line, f"product ID '{pid}' does not match the file name '{self.path.name}'.",
                     f"Rename the file to '{pid}.yaml' or set 'product: {self.path.stem}'.")
        product = Product(pid, str(data.get("name", pid)), self.file, data.line,
                          name_line=data.lines.get("name", data.line),
                          renamed_from=str(data.get("renamed_from") or ""),
                          repository=_optional_str(data.get("repository")))

        versions = data.get("versions") or []
        if not isinstance(versions, list):
            self.err(data.lines.get("versions"), "'versions' must be a list of '- version: ...' entries.")
            return product
        for item in versions:
            if v := self.load_version(product, item, data.lines.get("versions")):
                product.versions.append(v)
        return product

    def load_version(self, product: Product, item: Any, list_line: int | None) -> Version | None:
        if not isinstance(item, LMap):
            self.err(list_line, f"{product.name}: each entry in 'versions' must start with '- version:'.")
            return None
        raw = item.get("version")
        self.check_keys(item, VERSION_KEYS, {"version"}, f"version {raw}")
        if raw is None:
            return None
        if not isinstance(raw, str):
            hint = f'Write it in quotes: version: "{raw}".'
            if isinstance(raw, float):
                hint += f" Unquoted, YAML reads it as the number {raw!r}, so 2026.10 would become 2026.1."
            self.err(item.lines["version"], f"{product.name}: version {raw} must be a quoted string.", hint,
                     rule="version-format")
        version = Version(str(raw), item.line, _optional_str(item.get("branch")))
        if zero := ZERO_UPDATE_RE.match(version.version):
            self.err(item.lines["version"], f"{product.name}: version '{raw}' must be written as "
                     f"'{zero['major']}'.", "An update number of 0 is left out.", rule="version-format")
        elif not VERSION_RE.match(version.version):
            self.err(item.lines["version"], f"{product.name}: version '{raw}' is not in the form YEAR.N or "
                     "YEAR.N.U.", 'Examples: "2026.3", "2027.1", and "2027.1.1" for an update of 2027.1.',
                     rule="version-format")

        what = f"{product.name} {version.version}"
        for kind, key in (("eap", "eaps"), ("rc", "rcs")):
            items = item.get(key) or []
            if not isinstance(items, list):
                self.err(item.lines.get(key), f"{what}: '{key}' must be a list.")
                items = []
            version.numbered(kind)[:] = [m for e in items if (m := self.load_milestone(e, kind, what))]
        if "release" in item:
            version.release = self.load_milestone(item["release"], "release", what)
        return version

    def load_milestone(self, m: Any, kind: str, what: str) -> Milestone | None:
        if not isinstance(m, LMap):
            self.err(None, f"{what}: each milestone must look like {{n: 1, freeze: 2027-01-15, date: 2027-01-19}}.")
            return None
        n = None
        if kind in NUMBERED:
            n = m.get("n")
            label = f"{what} {NUMBERED[kind]} {n if n is not None else ''}".rstrip()
            self.check_keys(m, NUMBERED_KEYS, {"n", "freeze", "date"}, label)
            if n is not None and (not isinstance(n, int) or isinstance(n, bool) or n < 1):
                self.err(m.lines["n"], f"{label}: {NUMBERED[kind]} number must be a positive whole number.",
                         rule=f"{kind}-numbering")
                n = None
        else:
            label = f"{what} release"
            self.check_keys(m, RELEASE_KEYS, {"freeze", "date"}, label)
        note = m.get("note") or ""
        return Milestone(kind, n, self.date(m, "freeze", label), self.date(m, "date", label),
                         str(note).strip(), m.line)


def _optional_str(value: Any) -> str | None:
    return None if value is None else str(value)


def load_file(path: Path, display: str | None = None) -> tuple[Product | None, list[Problem]]:
    loader = _FileLoader(path, display or str(path))
    return loader.load(), loader.problems


def load_schedule(directory: Path, root: Path | None = None) -> tuple[Schedule, list[Problem]]:
    """Load every *.yaml in `directory`; file names in problems are relative to `root`."""
    products, problems = [], []
    files = sorted(directory.glob("*.yaml"))
    if not files:
        problems.append(Problem("structure", str(directory), None, "no schedule files (*.yaml) found.",
                                f"Each product has one file, e.g. schedule/alpha.yaml. See {DOC}."))
    for f in files:
        display = str(f.relative_to(root)) if root and f.is_relative_to(root) else str(f)
        product, probs = load_file(f, display)
        problems += probs
        if product:
            products.append(product)
    return Schedule(products), problems
