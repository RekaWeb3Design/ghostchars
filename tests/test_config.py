"""Tests for configuration loading and the allowlist (SPEC section 6).

Discovery, parsing, merge order, and the allowlist. The rule that most needs
holding down: allowlist globs resolve against the *config file's* directory,
never the current working directory.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ghostchars import config, walker

NBSP = 0x00A0
ZWJ = 0x200D


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --- The default allowlist ---------------------------------------------------


def test_default_allowlist_is_immutable():
    """A `Config` built without an allowlist must not hand out a mutable dict.

    Two things are being held down at once. The field defaults to a shared
    mapping proxy, so a caller who reaches into one config's `allow` cannot
    affect every other config; and it reaches that state through a
    `default_factory`, because Python 3.11 rejects an unhashable dataclass
    default outright and the package would not import at all.
    """
    default = config.Config(root=Path.cwd()).allow
    assert default == {}
    with pytest.raises(TypeError):
        default[NBSP] = ("docs/**",)  # type: ignore[index]


# --- Discovery (SPEC section 6) ----------------------------------------------


def test_no_config_anywhere_gives_defaults(tmp_path: Path):
    cfg = config.resolve(start=tmp_path)
    assert cfg.source is None
    assert cfg.exclude == ()
    assert cfg.include == ()
    assert cfg.allow == {}
    assert cfg.max_file_size == walker.DEFAULT_MAX_FILE_SIZE
    assert cfg.root == tmp_path.resolve()


def test_ghostchars_toml_in_the_starting_directory(tmp_path: Path):
    source = write(tmp_path / "ghostchars.toml", 'exclude = ["a/**"]\n')
    cfg = config.resolve(start=tmp_path)
    assert cfg.source == source.resolve()
    assert cfg.exclude == ("a/**",)


def test_discovery_walks_up_to_the_first_match(tmp_path: Path):
    source = write(tmp_path / "ghostchars.toml", 'exclude = ["a/**"]\n')
    deep = tmp_path / "src" / "pkg"
    deep.mkdir(parents=True)
    cfg = config.resolve(start=deep)
    assert cfg.source == source.resolve()
    assert cfg.root == tmp_path.resolve()


def test_the_nearest_config_wins(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", 'exclude = ["outer/**"]\n')
    inner = tmp_path / "src"
    write(inner / "ghostchars.toml", 'exclude = ["inner/**"]\n')
    cfg = config.resolve(start=inner)
    assert cfg.exclude == ("inner/**",)


def test_pyproject_table_is_read(tmp_path: Path):
    source = write(
        tmp_path / "pyproject.toml",
        '[project]\nname = "x"\n\n[tool.ghostchars]\nexclude = ["locales/**"]\n',
    )
    cfg = config.resolve(start=tmp_path)
    assert cfg.source == source.resolve()
    assert cfg.exclude == ("locales/**",)


def test_ghostchars_toml_beats_pyproject_in_the_same_directory(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", 'exclude = ["from-ghostchars/**"]\n')
    write(tmp_path / "pyproject.toml", '[tool.ghostchars]\nexclude = ["from-py/**"]\n')
    cfg = config.resolve(start=tmp_path)
    assert cfg.exclude == ("from-ghostchars/**",)


def test_a_pyproject_without_the_table_does_not_stop_the_walk(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", 'exclude = ["outer/**"]\n')
    inner = tmp_path / "src"
    write(inner / "pyproject.toml", '[project]\nname = "inner"\n')
    cfg = config.resolve(start=inner)
    assert cfg.exclude == ("outer/**",)


def test_discover_returns_none_when_there_is_nothing(tmp_path: Path):
    assert config.discover(tmp_path) is None


# --- --config and --no-config ------------------------------------------------


def test_explicit_config_overrides_discovery(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", 'exclude = ["discovered/**"]\n')
    explicit = write(tmp_path / "elsewhere" / "gc.toml", 'exclude = ["explicit/**"]\n')
    cfg = config.resolve(explicit=explicit, start=tmp_path)
    assert cfg.exclude == ("explicit/**",)
    # Globs still resolve against the file that declared them.
    assert cfg.root == explicit.parent.resolve()


def test_no_config_ignores_a_present_file(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", 'exclude = ["a/**"]\n')
    cfg = config.resolve(no_config=True, start=tmp_path)
    assert cfg.source is None
    assert cfg.exclude == ()


def test_a_missing_explicit_config_is_an_error(tmp_path: Path):
    with pytest.raises(config.ConfigError) as info:
        config.resolve(explicit=tmp_path / "nope.toml", start=tmp_path)
    assert "nope.toml" in str(info.value)


def test_an_explicit_pyproject_reads_the_tool_table(tmp_path: Path):
    explicit = write(
        tmp_path / "pyproject.toml", '[tool.ghostchars]\nexclude = ["x/**"]\n'
    )
    cfg = config.resolve(explicit=explicit, start=tmp_path)
    assert cfg.exclude == ("x/**",)


# --- Parsing -----------------------------------------------------------------


def test_include_and_exclude_lists(tmp_path: Path):
    write(
        tmp_path / "ghostchars.toml",
        'include = ["src/**"]\nexclude = ["tests/fixtures/**", "**/*.min.js"]\n',
    )
    cfg = config.resolve(start=tmp_path)
    assert cfg.include == ("src/**",)
    assert cfg.exclude == ("tests/fixtures/**", "**/*.min.js")


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ('max-file-size = "5MB"', 5 * 1024 * 1024),
        ('max-file-size = "500KB"', 500 * 1024),
        ('max-file-size = "2 GB"', 2 * 1024 * 1024 * 1024),
        ('max-file-size = "1024"', 1024),
        ('max-file-size = "900b"', 900),
        ("max-file-size = 4096", 4096),
        ('max-file-size = "1.5MB"', 1536 * 1024),
    ],
)
def test_max_file_size_forms(tmp_path: Path, written: str, expected: int):
    write(tmp_path / "ghostchars.toml", written + "\n")
    assert config.resolve(start=tmp_path).max_file_size == expected


def test_allow_table_is_parsed_into_codepoints(tmp_path: Path):
    write(
        tmp_path / "ghostchars.toml",
        "[allow]\n"
        '"U+00A0" = ["docs/**/*.md", "src/i18n/**"]\n'
        '"u+200d" = ["emoji/**"]\n',
    )
    cfg = config.resolve(start=tmp_path)
    assert cfg.allow == {
        NBSP: ("docs/**/*.md", "src/i18n/**"),
        ZWJ: ("emoji/**",),
    }


def test_allow_table_under_pyproject(tmp_path: Path):
    write(
        tmp_path / "pyproject.toml",
        '[tool.ghostchars.allow]\n"U+00A0" = ["docs/**"]\n',
    )
    assert config.resolve(start=tmp_path).allow == {NBSP: ("docs/**",)}


# --- Errors: every one is exit 2 with a message, never a traceback -----------


def test_malformed_toml(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", "exclude = [\n")
    with pytest.raises(config.ConfigError) as info:
        config.resolve(start=tmp_path)
    message = str(info.value)
    assert "ghostchars.toml" in message
    assert "toml" in message.lower()


def test_unparseable_codepoint_key(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", '[allow]\n"U+ZZZZ" = ["docs/**"]\n')
    with pytest.raises(config.ConfigError) as info:
        config.resolve(start=tmp_path)
    message = str(info.value)
    assert "ghostchars.toml" in message
    assert "U+ZZZZ" in message


def test_codepoint_key_out_of_range(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", '[allow]\n"U+110000" = ["docs/**"]\n')
    with pytest.raises(config.ConfigError) as info:
        config.resolve(start=tmp_path)
    assert "U+110000" in str(info.value)


def test_unknown_config_key(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", "exclud = []\n")
    with pytest.raises(config.ConfigError) as info:
        config.resolve(start=tmp_path)
    message = str(info.value)
    assert "ghostchars.toml" in message
    assert "exclud" in message


def test_unknown_key_names_the_pyproject_table(tmp_path: Path):
    write(tmp_path / "pyproject.toml", "[tool.ghostchars]\nnonsense = 1\n")
    with pytest.raises(config.ConfigError) as info:
        config.resolve(start=tmp_path)
    assert "pyproject.toml" in str(info.value)


@pytest.mark.parametrize(
    "written",
    ['max-file-size = "5 bananas"', 'max-file-size = "MB"', "max-file-size = true"],
)
def test_bad_max_file_size(tmp_path: Path, written: str):
    write(tmp_path / "ghostchars.toml", written + "\n")
    with pytest.raises(config.ConfigError) as info:
        config.resolve(start=tmp_path)
    message = str(info.value)
    assert "ghostchars.toml" in message
    assert "max-file-size" in message


def test_negative_max_file_size(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", "max-file-size = -1\n")
    with pytest.raises(config.ConfigError):
        config.resolve(start=tmp_path)


def test_exclude_must_be_a_list_of_strings(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", 'exclude = "tests/**"\n')
    with pytest.raises(config.ConfigError) as info:
        config.resolve(start=tmp_path)
    assert "exclude" in str(info.value)


def test_allow_value_must_be_a_list_of_globs(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", '[allow]\n"U+00A0" = "docs/**"\n')
    with pytest.raises(config.ConfigError) as info:
        config.resolve(start=tmp_path)
    assert "U+00A0" in str(info.value)


def test_allow_must_be_a_table(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", "allow = 1\n")
    with pytest.raises(config.ConfigError) as info:
        config.resolve(start=tmp_path)
    assert "allow" in str(info.value)


def test_config_error_message_is_one_line(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", "exclude = [\n")
    with pytest.raises(config.ConfigError) as info:
        config.resolve(start=tmp_path)
    assert "\n" not in str(info.value)


# --- Merge order (SPEC section 6) --------------------------------------------


def test_cli_globs_add_to_the_config_lists(tmp_path: Path):
    write(
        tmp_path / "ghostchars.toml",
        'include = ["src/**"]\nexclude = ["vendor/**"]\n',
    )
    cfg = config.resolve(start=tmp_path).with_cli(
        include=["docs/**"], exclude=["build/**"]
    )
    assert cfg.include == ("src/**", "docs/**")
    assert cfg.exclude == ("vendor/**", "build/**")


def test_with_cli_leaves_everything_else_alone(tmp_path: Path):
    write(
        tmp_path / "ghostchars.toml",
        'max-file-size = "1KB"\n[allow]\n"U+00A0" = ["docs/**"]\n',
    )
    original = config.resolve(start=tmp_path)
    merged = original.with_cli(include=["x/**"], exclude=[])
    assert merged.max_file_size == 1024
    assert merged.allow == original.allow
    assert merged.root == original.root
    assert merged.source == original.source


def test_with_cli_without_flags_changes_nothing(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", 'exclude = ["vendor/**"]\n')
    original = config.resolve(start=tmp_path)
    assert original.with_cli(include=[], exclude=[]) == original


# --- The allowlist -----------------------------------------------------------


def test_allows_matching_codepoint_and_path(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", '[allow]\n"U+00A0" = ["docs/**/*.md"]\n')
    cfg = config.resolve(start=tmp_path)
    assert cfg.allows(NBSP, tmp_path / "docs" / "guide.md")
    assert cfg.allows(NBSP, tmp_path / "docs" / "a" / "b" / "guide.md")


def test_allows_is_per_codepoint(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", '[allow]\n"U+00A0" = ["docs/**"]\n')
    cfg = config.resolve(start=tmp_path)
    assert not cfg.allows(ZWJ, tmp_path / "docs" / "guide.md")


def test_allows_is_per_path(tmp_path: Path):
    write(tmp_path / "ghostchars.toml", '[allow]\n"U+00A0" = ["docs/**"]\n')
    cfg = config.resolve(start=tmp_path)
    assert not cfg.allows(NBSP, tmp_path / "src" / "app.py")


def test_allow_globs_resolve_against_the_config_directory_not_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """The test this module exists for.

    The config sits at the repository root and names `docs/**`. Scanning from
    inside `src/` must not make `src/docs/**` the allowed tree, and must not
    stop `<root>/docs/` from being one.
    """
    write(tmp_path / "ghostchars.toml", '[allow]\n"U+00A0" = ["docs/**"]\n')
    (tmp_path / "docs").mkdir()
    (tmp_path / "src" / "docs").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "src")

    cfg = config.resolve(start=Path.cwd())
    assert cfg.root == tmp_path.resolve()
    assert cfg.allows(NBSP, tmp_path / "docs" / "guide.md")
    assert not cfg.allows(NBSP, tmp_path / "src" / "docs" / "guide.md")
    # Relative paths, as the walker yields them, resolve the same way.
    assert cfg.allows(NBSP, Path("../docs/guide.md"))
    assert not cfg.allows(NBSP, Path("docs/guide.md"))


def test_a_path_outside_the_config_tree_is_never_allowed(tmp_path: Path):
    write(tmp_path / "inner" / "ghostchars.toml", '[allow]\n"U+00A0" = ["**"]\n')
    cfg = config.resolve(start=tmp_path / "inner")
    assert cfg.allows(NBSP, tmp_path / "inner" / "a.md")
    assert not cfg.allows(NBSP, tmp_path / "outside.md")


def test_defaults_allow_nothing(tmp_path: Path):
    cfg = config.resolve(start=tmp_path)
    assert not cfg.allows(NBSP, tmp_path / "docs" / "guide.md")
