"""The manual's questions -- DATA, read from the policy tree, never named in Python.

`POST /ask_the_manual` (engine-o, behind ENABLE_EDGE_MANUAL) answers a question the deployment
DECLARED: an id, the words it is asked in, the declared-query verb that answers it, which of that
verb's selects hold the answer, and whether it is a `procedure` or a `reference`. The answer is the
graph's own literals, run through the same declared-query mechanism and the same checks as
`/declared_query` (`agent_fleet/utils/declared_query.py`). No model is called, and no Python here
names the manual, its modules or a question: a deployment's questions differ from another's only in
its YAML (`<root>/manual_questions.yaml`, `<root>/overlays/*/manual_questions.yaml`).

TWO RULES OF SAFETY ARE MADE TRUE AT LOAD, so a deployment cannot ship a file that breaks them:
  * a `procedure` question's verb MUST have a `warnings` select (one that returns many rows): the
    route puts those rows first in every procedure answer, without being asked;
  * the sentence for an empty warning list (`empty_warnings_text`) and the sentence about the
    copy (`unstated_copy_text`) are REQUIRED, non-blank and have no default. An empty list
    must say what it means, and that sentence is the deployment's data, not a fallback in code.

A question that names a verb not loaded, or a select its verb lacks, is refused; so is an id used
twice, in one file or across files, and two files that disagree on either sentence.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal, Mapping

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

__all__ = ["ManualQuestionsError", "Question", "QuestionFile", "ManualQuestions",
           "WARNINGS_SELECT", "question_files", "load_manual_questions"]

#: The select a procedure question's verb must carry, and whose rows lead every procedure answer.
WARNINGS_SELECT = "warnings"
_FILE = "manual_questions.yaml"


class ManualQuestionsError(ValueError):
    """A questions file the route cannot stand behind."""


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1)
    ask: str = Field(..., min_length=1)
    verb: str = Field(..., min_length=1)
    selects: list[str] = Field(..., min_length=1)
    kind: Literal["procedure", "reference"]

    @field_validator("id", "ask", "verb")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("blank")
        return v

    @model_validator(mode="after")
    def _distinct_selects(self) -> "Question":
        if len(set(self.selects)) != len(self.selects):
            raise ValueError(f"selects names one twice: {self.selects}")
        return self


class QuestionFile(BaseModel):
    """One file. No field has a default."""

    model_config = ConfigDict(extra="forbid")

    empty_warnings_text: str
    unstated_copy_text: str
    questions: list[Question] = Field(..., min_length=1)

    @field_validator("empty_warnings_text", "unstated_copy_text")
    @classmethod
    def _sentence(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("blank: this sentence is the deployment's, and has no default")
        return v


class ManualQuestions(BaseModel):
    """Every question, by id, and the two sentences."""

    empty_warnings_text: str
    unstated_copy_text: str
    questions: dict[str, Question]


def question_files(root: Path) -> list[Path]:
    """``<root>/manual_questions.yaml`` then every ``<root>/overlays/*/manual_questions.yaml``, in
    name order. Those that exist."""
    cands = [root / _FILE, *sorted((root / "overlays").glob("*/" + _FILE))]
    return [p for p in cands if p.is_file()]


def load_manual_questions(root: Path, verbs: Mapping[str, object]) -> ManualQuestions:
    """The questions of every file under ``root``, checked against the loaded declared-query
    ``verbs``. A tree with no file is refused: a route that is on must have something to ask."""
    files = question_files(root)
    if not files:
        raise ManualQuestionsError(f"no {_FILE} under {root}")
    out: dict[str, Question] = {}
    sentences: dict[str, tuple[str, Path]] = {}
    for p in files:
        try:
            doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise ManualQuestionsError(f"{p}: unreadable questions file: {exc}") from exc
        try:
            f = QuestionFile.model_validate(doc)
        except ValidationError as exc:
            raise ManualQuestionsError(f"{p}: invalid questions file:\n{exc}") from exc
        for field in ("empty_warnings_text", "unstated_copy_text"):
            got = getattr(f, field)
            if field in sentences and sentences[field][0] != got:
                raise ManualQuestionsError(
                    f"{p}: {field} differs from {sentences[field][1]}; two files may not "
                    "say two things")
            sentences.setdefault(field, (got, p))
        for q in f.questions:
            if q.id in out:
                raise ManualQuestionsError(f"{p}: question id {q.id!r} is declared twice")
            verb = verbs.get(q.verb)
            if verb is None:
                raise ManualQuestionsError(f"{p}: question {q.id!r} names verb {q.verb!r}, which "
                                           "is not loaded")
            lacking = sorted(set(q.selects) - set(verb.selects))
            if lacking:
                raise ManualQuestionsError(f"{p}: question {q.id!r}: verb {q.verb!r} has no "
                                           f"select {lacking}")
            if q.kind == "procedure":
                w = verb.selects.get(WARNINGS_SELECT)
                if w is None or w.cardinality != "many":
                    raise ManualQuestionsError(
                        f"{p}: procedure question {q.id!r}: verb {q.verb!r} has no "
                        f"`{WARNINGS_SELECT}` select of many rows, so its answer could not lead "
                        "with the warnings")
            out[q.id] = q
    return ManualQuestions(empty_warnings_text=sentences["empty_warnings_text"][0],
                           unstated_copy_text=sentences["unstated_copy_text"][0], questions=out)
