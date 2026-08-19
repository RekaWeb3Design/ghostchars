"""Configuration (SPEC section 6).

Discovery, parsing, and the allowlist. Three rules are worth stating up front
because everything here follows from them:

- **Discovery walks up from the starting directory to the first match.**
  `ghostchars.toml` beats a `[tool.ghostchars]` table in `pyproject.toml` in the
  same directory; a `pyproject.toml` without that table is not a match and does
  not stop the walk.
- **Globs resolve against the config file's directory, never the CWD.** A
  repository's config says what it means from the repository root, whichever
  subdirectory the tool was invoked in.
- **Every problem in a config file is a `ConfigError` carrying a one-line
  message that names the file.** SPEC section 5 makes that exit code 2, and a
  user who mistyped a codepoint should see the codepoint, not a traceback.
"""

from __future__ import annotations

import fnmatch
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType

from .walker import DEFAULT_MAX_FILE_SIZE

__all__ = [
    "CONFIG_FILENAME",
    "PYPROJECT_FILENAME",
    "Config",
    "ConfigError",
    "defaults",
    "discover",
    "glob_matches",
    "load",
    "resolve",
]

#: The dedicated config file. Its keys sit at the top level.
CONFIG_FILENAME = "ghostchars.toml"

#: The shared one. Its keys sit under `[tool.ghostchars]`.
PYPROJECT_FILENAME = "pyproject.toml"

_PYPROJECT_TABLE = ("tool", "ghostchars")

_KEY_INCLUDE = "include"
_KEY_EXCLUDE = "exclude"
_KEY_MAX_FILE_SIZE = "max-file-size"
_KEY_ALLOW = "allow"
_KEYS = (_KEY_INCLUDE, _KEY_EXCLUDE, _KEY_MAX_FILE_SIZE, _KEY_ALLOW)

#: Binary units: 1KB is 1024 bytes. Longest suffix first, so "KB" is tried
#: before "B".
_SIZE_UNITS: tuple[tuple[str, int], ...] = (
    ("KB", 1024),
    ("MB", 1024**2),
    ("GB", 1024**3),
    ("B", 1),
)

_MAX_CODEPOINT = 0x10FFFF

_NO_ALLOW: Mapping[int, tuple[str, ...]] = MappingProxyType({})


def _no_allow() -> Mapping[int, tuple[str, ...]]:
    """The empty allowlist, as a ``default_factory``.

    Python 3.11's dataclasses reject *any* unhashable field default, a
    mappingproxy included; 3.12 narrowed that check to list, dict and set. A
    factory handing back the one shared proxy is accepted by both and keeps the
    field immutable, which naming a plain `{}` here would not.
    """
    return _NO_ALLOW


class ConfigError(Exception):
    """A config file that cannot be used. Always exit code 2, never a traceback.

    The message is one line and names the file, because it is printed on its own
    with no context around it.
    """


@dataclass(frozen=True, slots=True)
class Config:
    """One run's settings, already merged.

    ``root`` is what globs are relative to: the directory of ``source``, or the
    starting directory when there is no config file.
    """

    root: Path
    #: The file this came from, or ``None`` for defaults.
    source: Path | None = None
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    max_file_size: int = DEFAULT_MAX_FILE_SIZE
    #: Codepoint to the globs it is permitted in.
    allow: Mapping[int, tuple[str, ...]] = field(default_factory=_no_allow)

    def allows(self, codepoint: int, path: Path) -> bool:
        """Whether ``codepoint`` is allowlisted for ``path``.

        A finding this returns ``True`` for is dropped entirely: it is not
        printed, not counted, and cannot affect the exit code.
        """
        patterns = self.allow.get(codepoint)
        if not patterns:
            return False
        relative = self.relative(path)
        return relative is not None and glob_matches((relative,), patterns)

    def relative(self, path: Path) -> str | None:
        """``path`` as a POSIX path under ``root``, or ``None`` if it is outside.

        Outside the config's tree there is nothing for its globs to mean, so a
        path that lands there matches nothing.
        """
        try:
            resolved = path.resolve()
        except OSError:  # pragma: no cover - resolve() is strict=False
            resolved = path.absolute()
        try:
            return resolved.relative_to(self.root).as_posix()
        except ValueError:
            return None

    def with_cli(
        self, *, include: Sequence[str] = (), exclude: Sequence[str] = ()
    ) -> Config:
        """This config with the CLI's globs applied.

        SPEC section 6: CLI flags win over config, but ``--include`` and
        ``--exclude`` *add to* the config's lists rather than replacing them.
        Replacing would make the common case - "also skip this one directory
        today" - silently discard the project's own exclusions.
        """
        if not include and not exclude:
            return self
        return replace(
            self,
            include=self.include + tuple(include),
            exclude=self.exclude + tuple(exclude),
        )


def defaults(root: Path | None = None) -> Config:
    """The configuration used when there is no config file."""
    return Config(root=_directory(root))


def discover(start: Path | None = None) -> Path | None:
    """The nearest config file at or above ``start``, or ``None``."""
    directory = _directory(start)
    for candidate in (directory, *directory.parents):
        dedicated = candidate / CONFIG_FILENAME
        if dedicated.is_file():
            return dedicated
        pyproject = candidate / PYPROJECT_FILENAME
        if pyproject.is_file() and _has_tool_table(pyproject):
            return pyproject
    return None


def load(path: Path) -> Config:
    """Parse one config file. Raises ``ConfigError`` on anything wrong with it."""
    source = path.resolve()
    table = _table(source)
    return Config(
        root=source.parent,
        source=source,
        include=_globs(table, _KEY_INCLUDE, source),
        exclude=_globs(table, _KEY_EXCLUDE, source),
        max_file_size=_max_file_size(table, source),
        allow=_allow(table, source),
    )


def resolve(
    *,
    explicit: Path | str | None = None,
    no_config: bool = False,
    start: Path | None = None,
) -> Config:
    """The config for a run: ``--config``, else discovery, else defaults.

    ``no_config`` (the ``--no-config`` flag) skips both.
    """
    directory = _directory(start)
    if no_config:
        return defaults(directory)
    if explicit is not None:
        path = Path(explicit)
        if not path.is_file():
            raise ConfigError(f"{path}: no such config file")
        return load(path)
    found = discover(directory)
    return load(found) if found is not None else defaults(directory)


# --- Globs -------------------------------------------------------------------


def glob_matches(candidates: Iterable[str], patterns: Iterable[str]) -> bool:
    """Whether any of ``candidates`` matches any of ``patterns``.

    The glob language of SPEC section 6, used for `include`, `exclude` and the
    allowlist alike. `fnmatch` with one addition: `**/` matches zero directories
    as well as several, so `**/*.min.js` catches `app.min.js` at the root and
    `docs/**/*.md` catches `docs/guide.md`.
    """
    candidates = tuple(candidates)
    for pattern in patterns:
        for form in _pattern_forms(pattern):
            if any(fnmatch.fnmatchcase(c, form) for c in candidates):
                return True
    return False


def _pattern_forms(pattern: str) -> set[str]:
    """``pattern`` plus the variants with each ``**/`` collapsed to nothing."""
    forms = {pattern}
    if pattern.startswith("**/"):
        forms |= _pattern_forms(pattern[3:])
    middle = pattern.find("/**/")
    if middle != -1:
        forms |= _pattern_forms(pattern[:middle] + "/" + pattern[middle + 4 :])
    return forms


# --- Parsing -----------------------------------------------------------------


def _directory(path: Path | None) -> Path:
    return (path or Path.cwd()).resolve()


def _has_tool_table(pyproject: Path) -> bool:
    """Whether ``pyproject.toml`` carries a `[tool.ghostchars]` table.

    A malformed `pyproject.toml` is not a match: it may belong to some other
    tool entirely, and refusing to run because of a file that never mentioned
    ghostchars would be the wrong error. If it *is* ours, `load` will say so.
    """
    try:
        return _tool_table(_parse(pyproject)) is not None
    except ConfigError:
        return False


def _parse(path: Path) -> dict[str, object]:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: invalid TOML: {_one_line(exc)}") from exc
    except OSError as exc:
        raise ConfigError(f"{path}: cannot be read: {_one_line(exc)}") from exc


def _tool_table(document: Mapping[str, object]) -> Mapping[str, object] | None:
    table: object = document
    for key in _PYPROJECT_TABLE:
        if not isinstance(table, Mapping):
            return None
        table = table.get(key)  # type: ignore[assignment]
        if table is None:
            return None
    return table if isinstance(table, Mapping) else None


def _table(source: Path) -> Mapping[str, object]:
    """The settings table of ``source``, validated for unknown keys.

    Which table that is comes from the file name: `pyproject.toml` is shared
    with every other tool, so only `[tool.ghostchars]` is ours. Anywhere else -
    `ghostchars.toml`, or whatever `--config` names - the whole file is ours.
    """
    document = _parse(source)
    if source.name == PYPROJECT_FILENAME:
        table = _tool_table(document)
        if table is None:
            return {}
    else:
        table = document
    for key in table:
        if key not in _KEYS:
            raise ConfigError(
                f"{source}: unknown config key {key!r}: "
                f"expected one of {', '.join(_KEYS)}"
            )
    return table


def _globs(table: Mapping[str, object], key: str, source: Path) -> tuple[str, ...]:
    value = table.get(key)
    if value is None:
        return ()
    return _string_list(value, source, f"{key} must be a list of glob strings")


def _string_list(value: object, source: Path, complaint: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{source}: {complaint}")
    return tuple(value)


def _max_file_size(table: Mapping[str, object], source: Path) -> int:
    value = table.get(_KEY_MAX_FILE_SIZE)
    if value is None:
        return DEFAULT_MAX_FILE_SIZE
    # bool is an int in Python and would silently become 0 or 1 bytes.
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ConfigError(
            f'{source}: {_KEY_MAX_FILE_SIZE} must be a byte count or a size like "5MB"'
        )
    size = value if isinstance(value, int) else _parse_size(value, source)
    if size <= 0:
        raise ConfigError(f"{source}: {_KEY_MAX_FILE_SIZE} must be greater than 0")
    return size


def _parse_size(text: str, source: Path) -> int:
    """``"5MB"``, ``"500 KB"`` or ``"1024"`` as a byte count."""
    stripped = text.strip()
    for suffix, multiplier in _SIZE_UNITS:
        if stripped.upper().endswith(suffix):
            number, unit = stripped[: -len(suffix)].strip(), multiplier
            break
    else:
        number, unit = stripped, 1
    try:
        value = float(number)
    except ValueError:
        raise ConfigError(
            f"{source}: {_KEY_MAX_FILE_SIZE} {text!r} is not a size: "
            'expected a byte count or something like "5MB"'
        ) from None
    return int(value * unit)


def _allow(table: Mapping[str, object], source: Path) -> Mapping[int, tuple[str, ...]]:
    value = table.get(_KEY_ALLOW)
    if value is None:
        return _NO_ALLOW
    if not isinstance(value, Mapping):
        raise ConfigError(
            f"{source}: {_KEY_ALLOW} must be a table of codepoints to globs"
        )
    allow = {
        _codepoint(key, source): _string_list(
            patterns, source, f"{_KEY_ALLOW} entry {key!r} must be a list of globs"
        )
        for key, patterns in value.items()
    }
    return MappingProxyType(allow)


def _codepoint(key: str, source: Path) -> int:
    """``"U+00A0"`` as an integer. The key form of the allowlist."""
    text = key.strip()
    if text[:2].upper() == "U+":
        digits = text[2:]
        try:
            value = int(digits, 16)
        except ValueError:
            value = -1
        if digits and 0 <= value <= _MAX_CODEPOINT:
            return value
    raise ConfigError(
        f"{source}: {_KEY_ALLOW} key {key!r} is not a codepoint: "
        'expected a form like "U+200B"'
    )


def _one_line(exc: Exception) -> str:
    """An exception's message, flattened. ConfigError messages are one line."""
    return " ".join(str(exc).split())
