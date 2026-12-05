"""Load schedule/*.yaml into typed objects, keeping file and line for every value.

Loading never raises on bad content. Structural problems (YAML syntax, missing or
unknown fields, malformed dates) are collected as Problems, and whatever could be
read is still returned, so one run reports as much as possible.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

FORMAT_DOC = "docs/format.md"


# ---------------------------------------------------------------- problems


@dataclass(frozen=True)
class Problem:
    rule: str            # stable ID, e.g. "eap-numbering"; also the TeamCity test name
    file: str
    line: int | None
    message: str         # what is wrong, naming the product/version/milestone
    hint: str = ""       # how to fix it
    severity: str = "error"   # "error" fails the check; "warning" is only reported

    def format(self) -> str:
        where = f"{self.file}:{self.line}" if self.line else self.file
        text = f"{where}: {self.severity}: {self.message}"
        if self.hint:
            text += "\n" + "\n".join("    " + l for l in self.hint.splitlines())
        return text


# ---------------------------------------------------------------- model


@dataclass
class Milestone:
    kind: str                 # "eap" or "release"
    n: int | None             # EAP number; None for the release
    freeze: dt.date | None
    date: dt.date | None
    note: str
    line: int

    @property
    def slug(self) -> str:
        return f"eap{self.n}" if self.kind == "eap" else "release"

    @property
    def label(self) -> str:
        return f"EAP {self.n}" if self.kind == "eap" else "Release"


@dataclass
class Version:
    version: str
    line: int
    eaps: list[Milestone] = field(default_factory=list)
    release: Milestone | None = None

    def key_tuple(self) -> tuple[int, int] | None:
        m = VERSION_RE.match(self.version)
        return (int(m["year"]), int(m["minor"])) if m else None

    @property
    def milestones(self) -> list[Milestone]:
        return self.eaps + ([self.release] if self.release else [])


@dataclass
class Product:
    id: str
    name: str
    file: str
    line: int
    versions: list[Version] = field(default_factory=list)

    def title(self, version: Version, m: Milestone) -> str:
        return f"{self.name} {version.version} {m.label}"

    def key(self, version: Version, m: Milestone) -> str:
        return f"{self.id}/{version.version}/{m.slug}"


@dataclass
class Schedule:
    products: list[Product]

    def milestones(self) -> Iterable[tuple[Product, Version, Milestone]]:
        for p in self.products:
            for v in p.versions:
                for m in v.milestones:
                    yield p, v, m


VERSION_RE = re.compile(r"^(?P<year>\d{4})\.(?P<minor>[1-9]\d*)$")
PRODUCT_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------------------------------------------------------------- YAML with line numbers


class LMap(dict):
    """A dict that remembers the line of the mapping and of each value."""
    line: int
    lines: dict[str, int]
    plain: dict[str, bool]   # value was an unquoted scalar


class LList(list):
    line: int


class DuplicateKey(Exception):
    def __init__(self, key: str, line: int, first: int):
        self.key, self.line, self.first = key, line, first


class _Loader(yaml.SafeLoader):
    pass


# Keep dates as strings: we parse them ourselves to give useful messages
# (PyYAML would reject 2027-02-30 with a stack trace, or accept 2027-2-3 silently).
_Loader.yaml_implicit_resolvers = {
    ch: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for ch, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _construct_map(loader: _Loader, node: yaml.MappingNode) -> LMap:
    m = LMap()
    m.line, m.lines, m.plain = node.start_mark.line + 1, {}, {}
    for knode, vnode in node.value:
        key = loader.construct_object(knode, deep=True)
        key = str(key)
        if key in m.lines:
            raise DuplicateKey(key, knode.start_mark.line + 1, m.lines[key])
        m[key] = loader.construct_object(vnode, deep=True)
        m.lines[key] = vnode.start_mark.line + 1
        m.plain[key] = isinstance(vnode, yaml.ScalarNode) and vnode.style is None
    return m


def _construct_seq(loader: _Loader, node: yaml.SequenceNode) -> LList:
    s = LList(loader.construct_object(n, deep=True) for n in node.value)
    s.line = node.start_mark.line + 1
    return s


_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_map)
_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_SEQUENCE_TAG, _construct_seq)


# ---------------------------------------------------------------- loading


PRODUCT_KEYS = {"product", "name", "versions"}
VERSION_KEYS = {"version", "eaps", "release"}
EAP_KEYS = {"n", "freeze", "date", "note"}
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
                     f"Required fields here: {', '.join(sorted(required))}. See {FORMAT_DOC}.")

    def date(self, m: LMap, key: str, what: str) -> dt.date | None:
        raw = m.get(key)
        if raw is None:
            return None
        text = str(raw)
        if not DATE_RE.match(text):
            self.err(m.lines[key], f"{what}: {key} '{text}' is not a date.",
                     "Write dates as YYYY-MM-DD, for example 2027-03-02.")
            return None
        try:
            return dt.date.fromisoformat(text)
        except ValueError as e:
            self.err(m.lines[key], f"{what}: {key} '{text}' is not a real date ({e}).",
                     "Check the day and month.")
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
                     "Check indentation and that every 'key: value' has a space after the colon.", rule="yaml")
            return None
        if not isinstance(data, LMap):
            self.err(1, "the file must be a mapping with 'product', 'name' and 'versions'.", f"See {FORMAT_DOC}.")
            return None

        self.check_keys(data, PRODUCT_KEYS, PRODUCT_KEYS, "product file")
        pid = str(data.get("product", self.path.stem))
        if not PRODUCT_ID_RE.match(pid):
            self.err(data.lines.get("product", 1), f"product ID '{pid}' is not valid.",
                     "Use lowercase letters, digits and dashes, starting with a letter, e.g. 'alpha'.")
        if pid != self.path.stem:
            self.err(data.lines.get("product", 1), f"product ID '{pid}' does not match the file name '{self.path.name}'.",
                     f"Rename the file to '{pid}.yaml' or set 'product: {self.path.stem}'. "
                     "The ID is part of every calendar event's key, so don't change it for an existing product.")
        name = str(data.get("name", pid))
        product = Product(pid, name, self.file, data.line)

        versions = data.get("versions") or []
        if not isinstance(versions, list):
            self.err(data.lines.get("versions"), "'versions' must be a list (each item starts with '- version:').")
            return product
        for item in versions:
            v = self.load_version(product, item, versions.line)
            if v:
                product.versions.append(v)
        return product

    def load_version(self, product: Product, item: Any, list_line: int) -> Version | None:
        if not isinstance(item, LMap):
            self.err(list_line, f"{product.name}: each entry in 'versions' must be a mapping starting with '- version:'.")
            return None
        raw = item.get("version")
        what = f"{product.name} {raw}"
        self.check_keys(item, VERSION_KEYS, {"version"}, f"version {raw}" if raw is not None else "version")
        if raw is None:
            return None
        if not isinstance(raw, str) or item.plain.get("version"):
            hint = f'Write it in quotes: version: "{raw}".'
            if isinstance(raw, float):
                hint += f" Without quotes YAML reads it as the number {raw!r}, so 2026.10 would become 2026.1."
            self.err(item.lines["version"], f"{product.name}: version {raw} must be a quoted string.", hint,
                     rule="version-format")
        version = Version(str(raw), item.line)
        if not VERSION_RE.match(version.version):
            self.err(item.lines["version"], f"{what}: version '{version.version}' is not in the form YEAR.N.",
                     'Examples: "2026.3", "2027.1".', rule="version-format")

        eaps = item.get("eaps") or []
        if not isinstance(eaps, list):
            self.err(item.lines.get("eaps"), f"{what}: 'eaps' must be a list.")
            eaps = []
        for e in eaps:
            m = self.load_milestone(e, "eap", what)
            if m:
                version.eaps.append(m)
        if "release" in item:
            version.release = self.load_milestone(item["release"], "release", what)
        return version

    def load_milestone(self, m: Any, kind: str, what: str) -> Milestone | None:
        if not isinstance(m, LMap):
            self.err(getattr(m, "line", None), f"{what}: each {'EAP' if kind == 'eap' else 'release'} must be a mapping "
                     "like {n: 1, freeze: 2027-01-15, date: 2027-01-19}.")
            return None
        n = None
        if kind == "eap":
            n = m.get("n")
            label = f"{what} EAP {n}" if n is not None else f"{what} EAP"
            self.check_keys(m, EAP_KEYS, {"n", "freeze", "date"}, label)
            if n is not None and (not isinstance(n, int) or isinstance(n, bool) or n < 1):
                self.err(m.lines["n"], f"{label}: EAP number must be a positive whole number, got '{n}'.",
                         rule="eap-numbering")
                n = None
        else:
            label = f"{what} release"
            self.check_keys(m, RELEASE_KEYS, {"freeze", "date"}, label)
        note = m.get("note") or ""
        if not isinstance(note, str):
            self.err(m.lines["note"], f"{label}: note must be text.")
            note = str(note)
        return Milestone(kind, n, self.date(m, "freeze", label), self.date(m, "date", label), note.strip(), m.line)


def load_file(path: Path, display: str | None = None) -> tuple[Product | None, list[Problem]]:
    loader = _FileLoader(path, display or str(path))
    product = loader.load()
    return product, loader.problems


def load_schedule(directory: Path, display_root: Path | None = None) -> tuple[Schedule, list[Problem]]:
    """Load every *.yaml in `directory`. Paths in problems are shown relative to display_root."""
    products, problems = [], []
    files = sorted(directory.glob("*.yaml")) + sorted(directory.glob("*.yml"))
    if not files:
        problems.append(Problem("structure", str(directory), None, "no schedule files (*.yaml) found.",
                                f"Each product has one file, e.g. schedule/alpha.yaml. See {FORMAT_DOC}."))
    for f in files:
        display = str(f.relative_to(display_root)) if display_root and f.is_relative_to(display_root) else str(f)
        p, probs = load_file(f, display)
        problems += probs
        if p:
            products.append(p)
    return Schedule(products), problems
