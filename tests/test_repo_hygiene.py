"""Repository hygiene: Dependabot, CODEOWNERS, CI and plugin manifests stay consistent.

These tests are stdlib-only on purpose. The project supports Python >=3.10, has no
third-party dependencies, and CI installs nothing but pytest. That rules out PyYAML, and
``tomllib`` does not exist before Python 3.11. The YAML files are therefore read with the
small comment-aware reader below. It understands only the block-style subset those files use
(mappings, sequences, single-line ``[a, b]`` / ``{k: v}`` collections, plain or quoted
scalars) and raises ``ValueError`` on anything else instead of guessing.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEPENDABOT = ROOT / ".github" / "dependabot.yml"
CODEOWNERS = ROOT / ".github" / "CODEOWNERS"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
PYPROJECT = ROOT / "pyproject.toml"
PLUGIN_JSON = ROOT / ".claude-plugin" / "plugin.json"
MARKETPLACE_JSON = ROOT / ".claude-plugin" / "marketplace.json"

YAML_CONFIGS = [DEPENDABOT, CI_WORKFLOW]
PLUGIN_MANIFESTS = [PLUGIN_JSON, MARKETPLACE_JSON]
ECOSYSTEMS = ["github-actions", "pip"]

OWNER = "@johnhain-msft"  # as written in CODEOWNERS
PYTHON_VERSIONS = ("3.10", "3.12")
# CI must run the same command the README documents under "Development".
PYTEST_COMMAND = "python3 -m pytest tests/ -v"


# --------------------------------------------------------------------------------------
# Minimal YAML-subset reader (see the module docstring for why PyYAML is not an option)
# --------------------------------------------------------------------------------------

_KEYWORDS = {"true": True, "false": False, "null": None, "~": None}


def _top_level(text: str):
    """Yield ``(index, char)`` for characters outside quotes and ``[]`` / ``{}`` brackets."""
    quote, depth = "", 0
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
        elif depth == 0:
            yield index, char


def _strip_comment(line: str) -> str:
    for index, char in _top_level(line):
        if char == "#" and (index == 0 or line[index - 1].isspace()):
            return line[:index]
    return line


def _split_commas(text: str) -> list[str]:
    parts, start = [], 0
    for index, char in _top_level(text):
        if char == ",":
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


def _split_key(text: str):
    """Split ``key: value`` into ``(key, raw value)``; ``None`` if ``text`` is not a pair."""
    for index, char in _top_level(text):
        if char == ":" and text[index + 1 : index + 2] in ("", " "):
            return _scalar(text[:index]), text[index + 1 :].strip()
    return None


def _scalar(text: str) -> Any:
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        return [_scalar(part) for part in _split_commas(text[1:-1])]
    if text.startswith("{") and text.endswith("}"):
        pairs = [_split_key(part) for part in _split_commas(text[1:-1])]
        if None in pairs:
            raise ValueError(f"unsupported flow mapping: {text!r}")
        return {key: _scalar(value) for key, value in pairs}
    if len(text) >= 2 and text[0] in "\"'" and text[-1] == text[0]:
        return text[1:-1]
    if text.lower() in _KEYWORDS:
        return _KEYWORDS[text.lower()]
    if re.fullmatch(r"[-+]?\d+", text):
        return int(text)
    if re.fullmatch(r"[-+]?(?:\d+\.\d*|\.\d+)", text):
        return float(text)
    return text


def _is_item(text: str) -> bool:
    return text == "-" or text.startswith("- ")


def _parse_block(lines: list[tuple[int, str]], pos: int, indent: int):
    parse = _parse_seq if _is_item(lines[pos][1]) else _parse_map
    return parse(lines, pos, indent)


def _parse_seq(lines: list[tuple[int, str]], pos: int, indent: int):
    items = []
    while pos < len(lines) and lines[pos][0] == indent and _is_item(lines[pos][1]):
        rest = lines[pos][1][1:].lstrip()
        if not rest:  # a bare "-": the item is the deeper block below, if any
            item, pos = None, pos + 1
            if pos < len(lines) and lines[pos][0] > indent:
                item, pos = _parse_block(lines, pos, lines[pos][0])
        elif _split_key(rest) is not None:  # "- key: value": re-seat the line past the dash
            child_indent = indent + len(lines[pos][1]) - len(rest)
            lines[pos] = (child_indent, rest)
            item, pos = _parse_map(lines, pos, child_indent)
        else:
            item, pos = _scalar(rest), pos + 1
        items.append(item)
    return items, pos


def _parse_map(lines: list[tuple[int, str]], pos: int, indent: int):
    mapping = {}
    while pos < len(lines) and lines[pos][0] == indent:
        pair = _split_key(lines[pos][1])
        if pair is None:
            raise ValueError(f"expected 'key: value', got {lines[pos][1]!r}")
        key, rest = pair
        pos += 1
        if rest:
            mapping[key] = _scalar(rest)
            continue
        # A block sequence may sit at the same indent as the key that owns it.
        nested = pos < len(lines) and (
            lines[pos][0] > indent or (lines[pos][0] == indent and _is_item(lines[pos][1]))
        )
        mapping[key], pos = _parse_block(lines, pos, lines[pos][0]) if nested else (None, pos)
    return mapping, pos


def _load_yaml(text: str) -> Any:
    lines = []
    for raw in text.splitlines():
        line = _strip_comment(raw).rstrip()
        if line.strip():
            lines.append((len(line) - len(line.lstrip(" ")), line.strip()))
    if not lines:
        return None
    value, pos = _parse_block(lines, 0, lines[0][0])
    if pos != len(lines):
        raise ValueError(f"unsupported YAML near {lines[pos][1]!r}")
    return value


def _dig(node: Any, *path: str) -> Any:
    """Follow ``path`` through nested mappings; ``None`` if any step is missing."""
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return node


# --------------------------------------------------------------------------------------
# File helpers
# --------------------------------------------------------------------------------------


def _read(path: Path) -> str:
    assert path.is_file(), f"missing file: {path.relative_to(ROOT).as_posix()}"
    return path.read_text(encoding="utf-8")


def _parse_project_version(pyproject_text: str) -> str:
    """Read ``version`` from the ``[project]`` table (``tomllib`` needs Python 3.11+)."""
    table = re.search(r"(?ms)^\[project\]\s*$(.*?)(?=^\[|\Z)", pyproject_text)
    assert table, "pyproject.toml has no [project] table"
    version = re.search(r"""(?m)^version\s*=\s*(["'])(.+?)\1\s*(?:#.*)?$""", table.group(1))
    assert version, "[project] in pyproject.toml has no static version"
    return version.group(2)


def _dependabot_updates() -> list[dict[str, Any]]:
    updates = _dig(_load_yaml(_read(DEPENDABOT)), "updates")
    assert isinstance(updates, list) and updates, "dependabot.yml declares no updates"
    return [entry for entry in updates if isinstance(entry, dict)]


def _root_entry(ecosystem: str) -> dict[str, Any] | None:
    """The ``updates`` entry for ``ecosystem`` that watches the repository root."""
    for entry in _dependabot_updates():
        if entry.get("package-ecosystem") == ecosystem and entry.get("directory") == "/":
            return entry
    return None


def _ecosystems_setting(option: str) -> list[Any]:
    """The ``package-ecosystem`` of every Dependabot update entry that sets ``option``."""
    return [entry.get("package-ecosystem") for entry in _dependabot_updates() if option in entry]


def _codeowners_rules(text: str) -> list[tuple[str, list[str]]]:
    """``(pattern, owners)`` for every rule in CODEOWNERS text, in file order."""
    rules = []
    for line in text.splitlines():
        fields = line.split("#", 1)[0].split()
        if fields:
            rules.append((fields[0], fields[1:]))
    return rules


def _owned_everywhere_by(rules: list[tuple[str, list[str]]], owner: str) -> bool:
    """True when ``owner`` is certain to be a code owner of every path.

    The last matching rule wins and ``*`` matches every path, so each path is decided by the last
    ``*`` rule or by a later rule. Requiring all of those rules to name ``owner`` is therefore
    enough, without having to match each pattern against real paths.
    """
    catch_all = [index for index, (pattern, _) in enumerate(rules) if pattern == "*"]
    return bool(catch_all) and all(owner in owners for _, owners in rules[catch_all[-1] :])


def _ci_jobs() -> list[dict[str, Any]]:
    jobs = _dig(_load_yaml(_read(CI_WORKFLOW)), "jobs")
    assert isinstance(jobs, dict) and jobs, "ci.yml declares no jobs"
    return [job for job in jobs.values() if isinstance(job, dict)]


def _marketplace_versions() -> dict[str, Any]:
    """Every version string marketplace.json declares, keyed by where it is declared."""
    data = json.loads(_read(MARKETPLACE_JSON))
    found = {"metadata.version": _dig(data, "metadata", "version")}
    for index, plugin in enumerate(data.get("plugins") or []):
        found[f"plugins[{index}].version"] = _dig(plugin, "version")
    return {where: version for where, version in found.items() if version is not None}


# --------------------------------------------------------------------------------------
# YAML files: presence and syntax hygiene
# --------------------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize("path", YAML_CONFIGS, ids=lambda path: path.name)
def test_yaml_config_exists(path):
    assert path.is_file(), f"missing file: {path.relative_to(ROOT).as_posix()}"


@pytest.mark.unit
@pytest.mark.parametrize("path", YAML_CONFIGS, ids=lambda path: path.name)
def test_yaml_config_has_no_tab_characters(path):
    assert "\t" not in _read(path), "YAML forbids tab indentation; use spaces"


# --------------------------------------------------------------------------------------
# .github/dependabot.yml
# --------------------------------------------------------------------------------------


@pytest.mark.unit
def test_dependabot_declares_config_version_2():
    assert _dig(_load_yaml(_read(DEPENDABOT)), "version") == 2


@pytest.mark.unit
@pytest.mark.parametrize("ecosystem", ECOSYSTEMS)
def test_dependabot_watches_ecosystem_at_repo_root(ecosystem):
    assert _root_entry(ecosystem) is not None, (
        f'dependabot.yml needs an update entry for "{ecosystem}" with directory "/"'
    )


@pytest.mark.unit
@pytest.mark.parametrize("ecosystem", ECOSYSTEMS)
def test_dependabot_schedule_interval_is_weekly(ecosystem):
    interval = _dig(_root_entry(ecosystem), "schedule", "interval")
    assert interval == "weekly", f'{ecosystem}: schedule.interval is {interval!r}, not "weekly"'


@pytest.mark.unit
@pytest.mark.parametrize("ecosystem", ECOSYSTEMS)
def test_dependabot_schedule_and_pull_request_budget(ecosystem):
    entry = _root_entry(ecosystem)
    assert entry is not None
    assert entry["schedule"] == {
        "interval": "weekly",
        "day": "monday",
        "time": "06:00",
        "timezone": "America/New_York",
    }
    assert entry["open-pull-requests-limit"] == 5


@pytest.mark.unit
def test_dependabot_does_not_use_the_retired_reviewers_option():
    """GitHub retired ``reviewers`` on 2025-05-20, so it requests nothing; CODEOWNERS does."""
    ecosystems = _ecosystems_setting("reviewers")
    assert not ecosystems, (
        f"reviewers is set for {ecosystems!r}, but GitHub retired that option on 2025-05-20. "
        "Remove it: review requests now come from .github/CODEOWNERS."
    )


@pytest.mark.unit
def test_dependabot_does_not_set_custom_labels():
    """Custom labels replace Dependabot's defaults and are dropped unless they already exist."""
    ecosystems = _ecosystems_setting("labels")
    assert not ecosystems, (
        f"labels is set for {ecosystems!r}. Custom labels replace Dependabot's defaults and are "
        "ignored when the repository does not have them, which leaves pull requests unlabelled. "
        "Remove the option so Dependabot creates its own labels, or create the labels first "
        "and then relax this test."
    )


@pytest.mark.unit
@pytest.mark.parametrize("ecosystem", ECOSYSTEMS)
@pytest.mark.parametrize(
    ("option", "values", "check"),
    [
        ("reviewers", ["johnhain-msft"], test_dependabot_does_not_use_the_retired_reviewers_option),
        ("labels", ["dependencies", "python"], test_dependabot_does_not_set_custom_labels),
    ],
    ids=["reviewers", "labels"],
)
def test_dependabot_reintroduced_option_is_rejected(
    ecosystem, option, values, check, tmp_path, monkeypatch
):
    updates = _dependabot_updates()
    entry = next(entry for entry in updates if entry.get("package-ecosystem") == ecosystem)
    entry[option] = values
    config = tmp_path / "dependabot.yml"
    config.write_text(f"version: 2\nupdates: {json.dumps(updates)}\n", encoding="utf-8")
    monkeypatch.setitem(globals(), "DEPENDABOT", config)
    with pytest.raises(AssertionError, match=rf"{option} is set"):
        check()


# --------------------------------------------------------------------------------------
# .github/CODEOWNERS
# --------------------------------------------------------------------------------------


@pytest.mark.unit
def test_codeowners_names_the_owner_for_every_path():
    """CODEOWNERS is what gets a Dependabot pull request a reviewer.

    Dependabot's own ``reviewers`` option was retired on 2025-05-20. GitHub now requests review
    from the code owners of the files a pull request changes, so the owner has to own them all.
    """
    rules = _codeowners_rules(_read(CODEOWNERS))
    assert _owned_everywhere_by(rules, OWNER), (
        f"CODEOWNERS needs a catch-all '* {OWNER}' rule that no later rule takes ownership "
        f"away from; found {rules!r}"
    )


# --------------------------------------------------------------------------------------
# .github/workflows/ci.yml
# --------------------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize("event", ["push", "pull_request"])
def test_ci_triggers_on_main_for_event(event):
    branches = _dig(_load_yaml(_read(CI_WORKFLOW)), "on", event, "branches")
    assert isinstance(branches, list) and "main" in branches, (
        f"on.{event}.branches must be a list containing 'main', got {branches!r}"
    )


@pytest.mark.unit
def test_ci_can_be_dispatched_manually():
    triggers = _dig(_load_yaml(_read(CI_WORKFLOW)), "on")
    assert isinstance(triggers, dict) and "workflow_dispatch" in triggers


@pytest.mark.unit
def test_ci_token_permissions_are_read_only():
    permissions = _dig(_load_yaml(_read(CI_WORKFLOW)), "permissions")
    assert isinstance(permissions, dict), "ci.yml must set a top-level permissions: block"
    assert permissions.get("contents") == "read", f"contents must be 'read', got {permissions!r}"
    assert "write" not in permissions.values(), f"least privilege violated: {permissions!r}"


@pytest.mark.unit
def test_ci_matrix_covers_python_versions_as_strings():
    """Versions must be quoted: YAML reads an unquoted 3.10 as the float 3.1."""
    matrices = [_dig(job, "strategy", "matrix", "python-version") for job in _ci_jobs()]
    assert any(
        isinstance(versions, list) and all(version in versions for version in PYTHON_VERSIONS)
        for versions in matrices
    ), f"no job tests Python {PYTHON_VERSIONS} as quoted strings; matrices found: {matrices!r}"


@pytest.mark.unit
def test_ci_runs_the_documented_pytest_command():
    commands = [
        step["run"]
        for job in _ci_jobs()
        for step in _dig(job, "steps") or []
        if isinstance(step, dict) and "run" in step
    ]
    assert PYTEST_COMMAND in commands, f"ci.yml must run {PYTEST_COMMAND!r}; found {commands!r}"


@pytest.mark.unit
def test_ci_execution_and_concurrency_settings():
    workflow = _load_yaml(_read(CI_WORKFLOW))
    assert workflow["name"] == "CI"
    assert workflow["concurrency"] == {
        "group": "${{ github.workflow }}-${{ github.ref }}",
        "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
    }
    job = workflow["jobs"]["test"]
    assert job["name"] == "pytest (Python ${{ matrix.python-version }})"
    assert job["runs-on"] == "ubuntu-latest"
    assert job["timeout-minutes"] == 10
    assert job["strategy"] == {
        "fail-fast": False,
        "matrix": {"python-version": list(PYTHON_VERSIONS)},
    }


@pytest.mark.unit
def test_ci_test_job_steps_use_the_matrix_and_only_install_pytest():
    steps = _dig(_load_yaml(_read(CI_WORKFLOW)), "jobs", "test", "steps")
    assert steps == [
        {"uses": "actions/checkout@v4"},
        {
            "name": "Set up Python ${{ matrix.python-version }}",
            "uses": "actions/setup-python@v5",
            "with": {"python-version": "${{ matrix.python-version }}"},
        },
        {"name": "Install test runner", "run": "python -m pip install --upgrade pip pytest"},
        {"name": "Run test suite", "run": PYTEST_COMMAND},
    ]


# --------------------------------------------------------------------------------------
# .claude-plugin manifests
# --------------------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize("path", PLUGIN_MANIFESTS, ids=lambda path: path.name)
def test_plugin_manifest_is_valid_json_object(path):
    assert isinstance(json.loads(_read(path)), dict)


@pytest.mark.unit
def test_plugin_json_version_matches_pyproject():
    expected = _parse_project_version(_read(PYPROJECT))
    assert json.loads(_read(PLUGIN_JSON)).get("version") == expected


@pytest.mark.unit
def test_marketplace_json_versions_match_pyproject():
    """Any version marketplace.json declares must equal pyproject's.

    marketplace.json declares none today, which matches Claude Code's guidance: set the version
    in plugin.json only, because when both files set one, plugin.json silently wins. So this
    check has nothing to compare right now; it fails the moment a differing version is added.
    """
    expected = _parse_project_version(_read(PYPROJECT))
    stale = {where: v for where, v in _marketplace_versions().items() if v != expected}
    assert not stale, f"marketplace.json versions differ from pyproject ({expected!r}): {stale!r}"


# --------------------------------------------------------------------------------------
# Self-checks for the helpers above: the checks are only as good as the reader behind them
# --------------------------------------------------------------------------------------


@pytest.mark.unit
def test_yaml_reader_ignores_comments_but_not_hashes_inside_quotes():
    text = (
        "updates:\n"
        "  # - package-ecosystem: pip\n"
        "  - package-ecosystem: npm  # trailing comment\n"
        '    label: "a # b"\n'
    )
    assert _load_yaml(text) == {"updates": [{"package-ecosystem": "npm", "label": "a # b"}]}


@pytest.mark.unit
def test_yaml_reader_keeps_quoted_and_unquoted_versions_apart():
    assert _load_yaml('v: ["3.10", "3.12"]') == {"v": ["3.10", "3.12"]}
    assert _load_yaml("v: [3.10, 3.12]") == {"v": [3.1, 3.12]}


@pytest.mark.unit
def test_yaml_reader_reads_block_flow_and_same_indent_collections_alike():
    expected = {"branches": ["main", "dev"], "schedule": {"interval": "weekly", "day": "monday"}}
    block = "branches:\n  - main\n  - dev\nschedule:\n  interval: weekly\n  day: monday\n"
    flow = "branches: [main, dev]\nschedule: { interval: weekly, day: monday }\n"
    same_indent = "branches:\n- main\n- dev\nschedule:\n  interval: weekly\n  day: monday\n"
    assert _load_yaml(block) == _load_yaml(flow) == _load_yaml(same_indent) == expected


@pytest.mark.unit
def test_yaml_reader_rejects_syntax_it_does_not_understand():
    with pytest.raises(ValueError):
        _load_yaml("name: ok\nthis line is not a mapping entry\n")


@pytest.mark.unit
def test_project_version_is_read_from_the_project_table_only():
    text = (
        '[tool.ruff]\ntarget-version = "py310"\n'
        '[tool.x]\nversion = "9"\n'
        '[project]\nname = "x"\nversion = "2.0.1"\n'
    )
    assert _parse_project_version(text) == "2.0.1"


@pytest.mark.unit
def test_codeowners_check_follows_last_match_wins_precedence():
    def owned(text: str) -> bool:
        return _owned_everywhere_by(_codeowners_rules(text), OWNER)

    catch_all = f"# comment\n*  {OWNER}  # trailing comment\n"
    assert owned(catch_all)
    assert owned(catch_all + f"docs/ {OWNER} @other\n")  # a later rule may add owners
    assert owned("/.github/ @other\n" + catch_all)  # an earlier rule is overridden by the catch-all
    assert not owned(catch_all + "/.github/ @other\n")  # a later rule that drops the owner wins
    assert not owned(catch_all + "/.github/\n")  # a rule with no owners clears ownership
    assert not owned("* @other\n")
    assert not owned(f"docs/ {OWNER}\n")  # no catch-all rule, so other paths are unowned
    assert not owned(f"# * {OWNER}\n")  # a commented-out rule does not count
    assert not owned(f"* @other  # {OWNER} is only named in a comment\n")  # nor does a comment
    assert not owned("")
    assert owned(catch_all + "/.github/ @other\n" + catch_all)
    assert not owned(catch_all + "* @other\n")
