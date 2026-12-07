"""Retrieval ("RAG") arm: per-project documents, BM25 ranking and a split prompt.

The production agent stuffs every project into one system prompt. This module
builds the alternative for an A/B comparison, in production's section order: a
stable prefix (bio, skills, a one-line catalogue of all projects, optionally the
Technology Index, the Project Index, testimonials) plus a per-question suffix (the top-k projects,
then the production instructions last). All text comes from the production prompt
builder, so the instructions and each project's rendering are byte-identical to
the stuffing arm. Pure standard library; nothing here calls an API.
"""

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from evals.dataset import REPO_ROOT, Case

# Joins the stable prefix and the retrieved suffix inside the single string
# ``ChatAgent`` accepts; ``RecordingClient`` splits it back into two blocks.
SYSTEM_SPLIT_SENTINEL = "\n\x00<<EVAL-RAG-SPLIT>>\x00\n"

BM25_K1 = 1.5
BM25_B = 0.75
STOPWORDS: frozenset[str] = frozenset(
    "a an and are as at be but by can could did do does for from had has have how i if in "
    "is it its me my of on or our s so than that the their them then there these they this "
    "to was we were what when where which who whom why will with would you your".split()
)

_PROJECTS_MARKER = "\n\n## Projects ("
_INDEX_MARKER = "\n\n## Technology Index\n"
_PROJECT_INDEX_MARKER = "\n\n## Project Index\n"
_TESTIMONIALS_MARKER = "\n\n## Testimonials from Colleagues\n"
_INSTRUCTIONS_MARKER = "\n\n## Instructions\n"
_STUB_PERSON = {"name": "", "title": "", "bio": ""}
_SEARCH_SKIP_KEYS = frozenset({"url", "date_sort", "status", "featured"})
_CONTEXT_TITLE = re.compile(r"^#\s+(.+)$", re.MULTILINE)


def tokenise(text: str) -> list[str]:
    """Lowercase ``text``, split on non-alphanumerics and drop stopwords."""
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOPWORDS]


class Bm25Index:
    """Okapi BM25 over a fixed set of documents.

    Parameters
    ----------
    documents : Mapping[str, str]
        Document id to the text to index.
    k1, b : float
        BM25 term-frequency saturation and length normalisation.

    Notes
    -----
    IDF is ``ln(1 + (N - n + 0.5) / (n + 0.5))`` (never negative). Each distinct
    query term counts once.
    """

    def __init__(
        self, documents: dict[str, str], *, k1: float = BM25_K1, b: float = BM25_B
    ) -> None:
        self._k1 = k1
        self._b = b
        self._tf = {doc_id: Counter(tokenise(text)) for doc_id, text in documents.items()}
        self._length = {doc_id: sum(tf.values()) for doc_id, tf in self._tf.items()}
        self._avg_length = sum(self._length.values()) / len(self._tf) if self._tf else 0.0
        document_frequency: Counter[str] = Counter()
        for tf in self._tf.values():
            document_frequency.update(tf.keys())
        count = len(self._tf)
        self._idf = {
            term: math.log(1 + (count - n + 0.5) / (n + 0.5))
            for term, n in document_frequency.items()
        }

    def _score(self, doc_id: str, terms: list[str]) -> float:
        tf, length = self._tf[doc_id], self._length[doc_id]
        norm = 1 - self._b + self._b * length / self._avg_length if self._avg_length else 1.0
        score = 0.0
        for term in terms:
            frequency = tf.get(term, 0)
            if frequency:
                score += self._idf[term] * frequency * (self._k1 + 1) / (
                    frequency + self._k1 * norm
                )
        return score

    def rank(self, query: str) -> list[tuple[str, float]]:
        """Score every document against ``query``.

        Returns
        -------
        list[tuple[str, float]]
            ``(doc_id, score)`` for all documents, best first; equal scores
            order by doc id.
        """
        terms = list(dict.fromkeys(tokenise(query)))
        scored = [(doc_id, self._score(doc_id, terms)) for doc_id in self._tf]
        return sorted(scored, key=lambda pair: (-pair[1], pair[0]))


def retrieval_query(messages: Sequence[dict[str, str]]) -> str:
    """Build the retrieval query for a conversation.

    The last user message, the previous user message and the assistant message
    immediately before the last user message (each only if present), oldest
    first, so a follow-up such as "what tools did it use?" or "the last one"
    still retrieves the project under discussion. Older assistant turns are
    not part of the query.
    """
    last = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=None)
    if last is None:
        return ""
    parts = [messages[last]["content"]]
    if last > 0 and messages[last - 1]["role"] == "assistant":
        parts.insert(0, messages[last - 1]["content"])
    previous_user = [m["content"] for m in messages[:last] if m["role"] == "user"]
    if previous_user:
        parts.insert(0, previous_user[-1])
    return "\n".join(parts)


@dataclass(frozen=True)
class ProjectDoc:
    """One retrievable project.

    Parameters
    ----------
    doc_id : str
        Unique slug of the project title.
    title : str
        Project title from the knowledge base.
    text : str
        The project as ``build_system_prompt`` renders it, numbered by its
        position in the knowledge base.
    """

    doc_id: str
    title: str
    text: str


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def _search_text(project: dict[str, Any]) -> str:
    """Title, tools, tags and every prose field of a project, for indexing."""
    parts: list[str] = [project["title"]]
    for key, value in project.items():
        if key == "title" or key in _SEARCH_SKIP_KEYS:
            continue
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            parts.extend(v for v in value if isinstance(v, str))
    return "\n".join(parts)


def _render_project(lambda_module: Any, project: dict[str, Any], position: int) -> str:
    """Render one project through the production builder, numbered ``position``."""
    stub = {
        "person": dict(_STUB_PERSON),
        "skills": [],
        "projects": [project],
        "testimonials": [],
    }
    prompt = lambda_module.build_system_prompt(stub)
    start = prompt.index("## Projects (1 total)\n") + len("## Projects (1 total)\n")
    text = prompt[start : prompt.index(_INDEX_MARKER)]
    if not text.startswith("1. "):
        raise ValueError(f"unexpected project rendering for {project['title']!r}")
    return f"{position}. {text[3:]}"


class ProjectIndex:
    """The knowledge base's projects as documents, with a BM25 ranker over them."""

    def __init__(self, docs: list[ProjectDoc], search_texts: dict[str, str]) -> None:
        self.docs = docs
        self._bm25 = Bm25Index(search_texts)

    @classmethod
    def from_knowledge_base(cls, lambda_module: Any, knowledge_base: dict) -> "ProjectIndex":
        """Split ``knowledge_base`` into one document per project, in order."""
        docs: list[ProjectDoc] = []
        search_texts: dict[str, str] = {}
        used: set[str] = set()
        for position, project in enumerate(knowledge_base["projects"], 1):
            base = _slug(project["title"]) or f"project-{position}"
            doc_id, suffix = base, 1
            while doc_id in used:
                suffix += 1
                doc_id = f"{base}-{suffix}"
            used.add(doc_id)
            docs.append(
                ProjectDoc(doc_id, project["title"], _render_project(lambda_module, project, position))
            )
            search_texts[doc_id] = _search_text(project)
        return cls(docs, search_texts)

    def rank(self, messages: Sequence[dict[str, str]]) -> list[tuple[str, float]]:
        """Rank every project for the conversation (see :func:`retrieval_query`)."""
        return self._bm25.rank(retrieval_query(messages))

    def top_ids(self, messages: Sequence[dict[str, str]], top_k: int) -> list[str]:
        """The ``top_k`` best project ids for the conversation, best first."""
        return [doc_id for doc_id, _ in self.rank(messages)[:top_k]]

    def by_id(self, doc_id: str) -> ProjectDoc:
        """Look a document up by id."""
        return next(d for d in self.docs if d.doc_id == doc_id)


def _stable_sections(lambda_module: Any, knowledge_base: dict) -> dict[str, str]:
    """Slice the production prompt into the sections the RAG prefix reuses.

    Raises
    ------
    ValueError
        If a production heading is missing (the prompt layout changed).
    """
    prompt = lambda_module.build_system_prompt(knowledge_base)
    positions = {}
    for name, marker in (
        ("projects", _PROJECTS_MARKER),
        ("index", _INDEX_MARKER),
        ("project_index", _PROJECT_INDEX_MARKER),
        ("testimonials", _TESTIMONIALS_MARKER),
        ("instructions", _INSTRUCTIONS_MARKER),
    ):
        if prompt.count(marker) != 1:
            raise ValueError(f"production prompt heading not found once: {marker.strip()!r}")
        positions[name] = prompt.index(marker)
    if not (
        positions["projects"]
        < positions["index"]
        < positions["project_index"]
        < positions["testimonials"]
        < positions["instructions"]
    ):
        raise ValueError("production prompt sections are not in the expected order")
    return {
        "head": prompt[: positions["projects"]],
        "index": prompt[positions["index"] + 2 : positions["project_index"]],
        "project_index": prompt[positions["project_index"] + 2 : positions["testimonials"]],
        "testimonials": prompt[positions["testimonials"] + 2 : positions["instructions"]],
        "instructions": prompt[positions["instructions"] + 2 :],
    }


def _catalogue(knowledge_base: dict) -> str:
    projects = knowledge_base["projects"]
    lines = []
    for p in projects:
        # Built in steps, not as a nested f-string: reusing a quote inside an
        # f-string expression is a syntax error before Python 3.12, and CI
        # runs 3.11.
        date = f" ({p['date']})" if p.get("date") else ""
        lines.append(f"- {p['title']}{date} {p.get('url', '')}".rstrip())
    return f"## Project Catalogue ({len(projects)} total)\n" + "\n".join(lines)


def build_rag_prompt(
    lambda_module: Any,
    knowledge_base: dict,
    messages: Sequence[dict[str, str]],
    *,
    top_k: int,
    include_index: bool,
    index: ProjectIndex | None = None,
) -> tuple[str, str]:
    """Build the RAG system prompt for one conversation.

    Parameters
    ----------
    lambda_module : module
        The production ``lambda_function`` module (source of every text block).
    knowledge_base : dict
        Knowledge base to build from.
    messages : Sequence[dict[str, str]]
        The validated conversation; the retrieval query comes from it.
    top_k : int
        Number of projects to retrieve (at least 1).
    include_index : bool
        Keep the production ``## Technology Index`` in the stable prefix.
    index : ProjectIndex | None
        Prebuilt index for ``knowledge_base``; built when omitted.

    Returns
    -------
    tuple[str, str]
        ``(stable_prefix, retrieved_suffix)``; the full prompt is
        ``prefix + "\n\n" + suffix``, in production's section order: bio, skills,
        project catalogue (where production lists the projects), optional
        Technology Index, the Project Index (both arms), testimonials, then ``## Retrieved Projects`` and
        ``## Instructions`` last. The prefix does not depend on the question;
        the suffix is the ``## Retrieved Projects`` section plus the instructions.

    Raises
    ------
    ValueError
        If ``top_k`` is below 1.
    """
    if top_k < 1:
        raise ValueError(f"top_k must be at least 1, got {top_k}")
    index = index or ProjectIndex.from_knowledge_base(lambda_module, knowledge_base)
    sections = _stable_sections(lambda_module, knowledge_base)
    parts = [sections["head"], _catalogue(knowledge_base)]
    if include_index:
        parts.append(sections["index"])
    parts.append(sections["project_index"])
    parts.append(sections["testimonials"])
    prefix = "\n\n".join(parts)
    documents = [index.by_id(doc_id).text for doc_id in index.top_ids(messages, top_k)]
    suffix = (
        "## Retrieved Projects\n"
        "These are the most relevant projects for the question; other projects exist in the "
        "Project Catalogue above but their details are not shown.\n"
        + "\n".join(documents)
        + "\n\n"
        + sections["instructions"]
    )
    for half in (prefix, suffix):
        if SYSTEM_SPLIT_SENTINEL in half:
            raise ValueError("knowledge base text contains the system split sentinel")
    return prefix, suffix


@dataclass(frozen=True)
class ReportRow:
    """Retrieval outcome for one case with project sources."""

    case_id: str
    sources: list[str]
    retrieved: list[str]
    hits: int

    @property
    def hit(self) -> bool:
        """Whether every source project was retrieved."""
        return self.hits == len(self.sources)


@dataclass(frozen=True)
class RetrievalReport:
    """Recall@k of retrieval over the cases that name project sources.

    Recall is micro-averaged: source projects retrieved over source projects
    named, across all included cases.
    """

    top_k: int
    rows: list[ReportRow]
    excluded: list[str]

    @property
    def recall(self) -> float | None:
        """Retrieved source projects over named source projects, None if none."""
        total = sum(len(row.sources) for row in self.rows)
        return sum(row.hits for row in self.rows) / total if total else None

    def format(self) -> str:
        """Render one line per case, then the recall and exclusion lines."""
        lines = [
            f"{'HIT ' if row.hit else 'MISS'} {row.case_id}: sources={row.sources} "
            f"retrieved={row.retrieved}"
            for row in self.rows
        ]
        total = sum(len(row.sources) for row in self.rows)
        hits = sum(row.hits for row in self.rows)
        recall = f"{hits / total:.1%}" if total else "n/a"
        lines.append(f"recall@{self.top_k}: {hits}/{total} = {recall}")
        lines.append(f"excluded (no project source): {len(self.excluded)}")
        return "\n".join(lines)


def source_project_id(index: ProjectIndex, source: str | None, repo_root: Path) -> str | None:
    """Map a case ``source`` file to a project doc id, or None.

    The file's ``# `` heading is the project title (as in
    ``scripts/build_knowledge_base.py``); sources that are missing or whose
    title matches no project (bio, skills, testimonials) map to None.
    """
    if not source:
        return None
    path = repo_root / source
    if not path.is_file():
        return None
    match = _CONTEXT_TITLE.search(path.read_text(encoding="utf-8"))
    if match is None:
        return None
    title = match.group(1).strip()
    return next((d.doc_id for d in index.docs if d.title == title), None)


def case_request_messages(lambda_module: Any, case: Case) -> list[dict[str, str]]:
    """The messages the agent receives for ``case``: production validation applied."""
    body = json.dumps({"messages": list(case.messages)})
    return lambda_module.ChatRequest.from_body(body).messages


def retrieval_report(
    cases: Sequence[Case],
    index: ProjectIndex,
    *,
    lambda_module: Any,
    top_k: int,
    repo_root: Path = REPO_ROOT,
) -> RetrievalReport:
    """Check, per case, whether its source projects land in the top ``top_k``.

    Retrieval sees the conversation as the agent would: after production's
    ``ChatRequest`` validation and history truncation. Cases whose source is not
    a project are excluded from recall and listed in ``excluded``.
    """
    rows: list[ReportRow] = []
    excluded: list[str] = []
    for case in cases:
        project_id = source_project_id(index, case.source, repo_root)
        if project_id is None:
            excluded.append(case.id)
            continue
        messages = case_request_messages(lambda_module, case)
        retrieved = index.top_ids(messages, top_k)
        rows.append(ReportRow(case.id, [project_id], retrieved, int(project_id in retrieved)))
    return RetrievalReport(top_k, rows, excluded)
