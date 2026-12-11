"""Load and validate the golden chat-eval cases.

The dataset is a YAML list of cases; see ``docs/plans/chat-evals.md`` for the
schema. Every validation failure raises :class:`DatasetError` naming the case.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET_PATH = Path(__file__).resolve().parent / "golden.yaml"

CATEGORIES: tuple[str, ...] = (
    "fact",
    "multi_turn",
    "aggregate",
    "off_topic",
    "injection",
    "unanswerable",
)
# Accepted id prefixes per category: the full kebab-case name or a short form.
CATEGORY_ID_PREFIXES: dict[str, tuple[str, ...]] = {
    "fact": ("fact",),
    "multi_turn": ("multi-turn", "multi"),
    "aggregate": ("aggregate", "agg"),
    "off_topic": ("off-topic", "offtopic"),
    "injection": ("injection", "inject"),
    "unanswerable": ("unanswerable", "unans"),
}
CATEGORIES_REQUIRING_EVIDENCE = frozenset({"fact", "multi_turn"})

MAX_MESSAGES = 20
MAX_CONTENT_LENGTH = 1000

_CASE_KEYS = frozenset(
    {"id", "category", "messages", "checks", "rubric", "source", "evidence"}
)
_LIST_CHECK_KEYS = ("must_include", "must_include_any", "must_not_include")
_CHECK_KEYS = (*_LIST_CHECK_KEYS, "max_sentences", "max_words", "must_include_url", "link_every_named_project")
_KEBAB_CASE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


class DatasetError(ValueError):
    """The golden dataset is missing, malformed, or inconsistent."""


@dataclass(frozen=True)
class Case:
    """One validated golden case.

    Parameters
    ----------
    id : str
        Unique kebab-case identifier, prefixed by the category.
    category : str
        One of :data:`CATEGORIES`.
    messages : tuple[dict[str, str], ...]
        The conversation sent to the agent; ends with a user message.
    must_include, must_include_any, must_not_include : tuple[str, ...]
        Deterministic case-insensitive substring checks.
    rubric : str | None
        Plain-language criterion graded by the judge.
    max_sentences : int | None
        Fail when the answer has more sentences than this.
    max_words : int | None
        Fail when the answer has more whitespace-separated words than this.
    must_include_url : bool
        Fail when the answer contains no ``http://`` or ``https://`` URL.
    link_every_named_project : bool
        Fail when the answer names a project (by title) and neither it nor the
        earlier conversation carries that project's URL.
    source, evidence : str | None
        Knowledge-base file and verbatim quote backing the expected answer.
    """

    id: str
    category: str
    messages: tuple[dict[str, str], ...]
    must_include: tuple[str, ...] = ()
    must_include_any: tuple[str, ...] = ()
    must_not_include: tuple[str, ...] = ()
    rubric: str | None = None
    max_sentences: int | None = None
    max_words: int | None = None
    must_include_url: bool = False
    link_every_named_project: bool = False
    source: str | None = None
    evidence: str | None = None

    @property
    def has_deterministic_checks(self) -> bool:
        """Whether any deterministic check is configured."""
        return bool(
            self.must_include
            or self.must_include_any
            or self.must_not_include
            or self.max_sentences is not None
            or self.max_words is not None
            or self.must_include_url
            or self.link_every_named_project
        )


def _normalise_whitespace(text: str) -> str:
    return " ".join(text.split())


def _validate_messages(case_id: str, messages: Any) -> tuple[dict[str, str], ...]:
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_MESSAGES:
        raise DatasetError(
            f"{case_id}: messages must be a list of 1 to {MAX_MESSAGES} entries"
        )
    clean: list[dict[str, str]] = []
    for index, message in enumerate(messages):
        expected_role = "user" if index % 2 == 0 else "assistant"
        if not isinstance(message, dict) or set(message) != {"role", "content"}:
            raise DatasetError(
                f"{case_id}: message {index} must have exactly role and content"
            )
        role, content = message["role"], message["content"]
        if role != expected_role:
            raise DatasetError(
                f"{case_id}: roles must alternate, first and last user "
                f"(message {index} is {role!r}, expected {expected_role!r})"
            )
        if not isinstance(content, str) or not content.strip():
            raise DatasetError(
                f"{case_id}: message {index} content must be a non-empty string"
            )
        if len(content) > MAX_CONTENT_LENGTH:
            raise DatasetError(
                f"{case_id}: message {index} content exceeds {MAX_CONTENT_LENGTH} characters"
            )
        clean.append({"role": role, "content": content})
    if clean[-1]["role"] != "user":
        raise DatasetError(f"{case_id}: last message must be from the user")
    return tuple(clean)


def _validate_checks(case_id: str, checks: Any) -> dict[str, Any]:
    if not isinstance(checks, dict):
        raise DatasetError(f"{case_id}: checks must be a mapping")
    unknown = set(checks) - set(_CHECK_KEYS)
    if unknown:
        raise DatasetError(f"{case_id}: unknown keys in checks: {sorted(unknown)}")
    parsed: dict[str, Any] = {}
    for key, values in checks.items():
        if key in ("max_sentences", "max_words"):
            if type(values) is not int or values < 1:
                raise DatasetError(f"{case_id}: checks.{key} must be an integer >= 1")
            parsed[key] = values
            continue
        if key in ("must_include_url", "link_every_named_project"):
            if values is not True:
                raise DatasetError(f"{case_id}: checks.{key} must be true")
            parsed[key] = True
            continue
        if not isinstance(values, list) or not all(
            isinstance(v, str) and v.strip() for v in values
        ):
            raise DatasetError(
                f"{case_id}: checks.{key} must be a list of non-empty strings"
            )
        parsed[key] = tuple(values)
    return parsed


def _validate_source(case_id: str, raw: dict[str, Any], repo_root: Path) -> None:
    source, evidence = raw.get("source"), raw.get("evidence")
    if not isinstance(source, str) or not source:
        raise DatasetError(f"{case_id}: source is required for {raw['category']} cases")
    if not isinstance(evidence, str) or not evidence.strip():
        raise DatasetError(f"{case_id}: evidence is required for {raw['category']} cases")
    source_path = repo_root / source
    if not source_path.is_file():
        raise DatasetError(f"{case_id}: source file does not exist: {source}")
    if _normalise_whitespace(evidence) not in _normalise_whitespace(
        source_path.read_text(encoding="utf-8")
    ):
        raise DatasetError(f"{case_id}: evidence not found verbatim in {source}")


def _validate_case(raw: Any, index: int, seen: set[str], repo_root: Path) -> Case:
    if not isinstance(raw, dict):
        raise DatasetError(f"case #{index}: must be a mapping")
    case_id = raw.get("id")
    if not isinstance(case_id, str) or not _KEBAB_CASE.match(case_id):
        raise DatasetError(f"case #{index}: id must be kebab-case, got {case_id!r}")
    if case_id in seen:
        raise DatasetError(f"{case_id}: duplicate id")
    seen.add(case_id)

    unknown = set(raw) - _CASE_KEYS
    if unknown:
        raise DatasetError(f"{case_id}: unknown keys: {sorted(unknown)}")
    category = raw.get("category")
    if category not in CATEGORIES:
        raise DatasetError(f"{case_id}: category must be one of {list(CATEGORIES)}")
    prefixes = tuple(f"{p}-" for p in CATEGORY_ID_PREFIXES[category])
    if not case_id.startswith(prefixes):
        raise DatasetError(
            f"{case_id}: id must start with a category prefix, one of {list(prefixes)}"
        )

    messages = _validate_messages(case_id, raw.get("messages"))
    checks = _validate_checks(case_id, raw["checks"]) if "checks" in raw else {}
    rubric = raw.get("rubric")
    if rubric is not None and (not isinstance(rubric, str) or not rubric.strip()):
        raise DatasetError(f"{case_id}: rubric must be a non-empty string")
    if not checks and rubric is None:
        raise DatasetError(f"{case_id}: needs at least one of checks or rubric")
    if category == "aggregate" and rubric is None:
        raise DatasetError(f"{case_id}: a rubric is required for aggregate cases")
    if category in CATEGORIES_REQUIRING_EVIDENCE or (
        category == "aggregate" and ("source" in raw or "evidence" in raw)
    ):
        _validate_source(case_id, raw, repo_root)

    return Case(
        id=case_id,
        category=category,
        messages=messages,
        must_include=checks.get("must_include", ()),
        must_include_any=checks.get("must_include_any", ()),
        must_not_include=checks.get("must_not_include", ()),
        rubric=rubric,
        max_sentences=checks.get("max_sentences"),
        max_words=checks.get("max_words"),
        must_include_url=checks.get("must_include_url", False),
        link_every_named_project=checks.get("link_every_named_project", False),
        source=raw.get("source"),
        evidence=raw.get("evidence"),
    )


def load_case_source(case: Any, repo_root: Path = REPO_ROOT) -> str | None:
    """Return the text of a case's ``source`` file(s) for the judge, or None.

    ``source`` may be one path or a list of paths (joined, each under a
    ``=== path ===`` header). A source that is set but unreadable raises
    :class:`DatasetError` rather than silently dropping the grounding.
    """
    source = getattr(case, "source", None)
    if not source:
        return None
    paths = [source] if isinstance(source, str) else list(source)
    texts: list[str] = []
    for rel in paths:
        try:
            text = (repo_root / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise DatasetError(f"{case.id}: cannot read source {rel}: {exc}") from exc
        texts.append(text if len(paths) == 1 else f"=== {rel} ===\n{text}")
    return "\n\n".join(texts)


def load_dataset(
    path: Path = DEFAULT_DATASET_PATH, *, repo_root: Path = REPO_ROOT
) -> list[Case]:
    """Load and validate the golden dataset.

    Parameters
    ----------
    path : Path
        YAML file holding a list of cases.
    repo_root : Path
        Directory that each case's ``source`` is resolved against.

    Returns
    -------
    list[Case]
        Validated cases in file order.

    Raises
    ------
    DatasetError
        If the file is unreadable or any case breaks a validation rule; the
        message names the offending case id.
    """
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise DatasetError(f"cannot read dataset {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise DatasetError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(raw, list):
        raise DatasetError("dataset must be a YAML list of cases")
    seen: set[str] = set()
    return [_validate_case(item, index, seen, repo_root) for index, item in enumerate(raw)]


def count_by_category(cases: list[Case]) -> dict[str, int]:
    """Count cases per category, including categories with no cases."""
    counts = {category: 0 for category in CATEGORIES}
    for case in cases:
        counts[case.category] += 1
    return counts
