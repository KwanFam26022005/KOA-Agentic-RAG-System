"""Provider-neutral MIRAGE boundary objects.

This module is deliberately outside the controller and role implementations.
It converts a sanitized MIRAGE-like record into a runtime question, converts
corpus snippets into the canonical evidence contract, and serializes
benchmark predictions.  Gold answers and evaluator state are rejected at the
runtime boundary rather than being silently dropped.

The module does not download a benchmark, open a corpus, score predictions,
or call a provider.  A future corpus implementation can satisfy
``MirageSnippetSource`` and be wrapped by ``MirageCorpusRetriever``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Optional, Protocol, Sequence, Tuple

from .experiment import (
    FORBIDDEN_RUNTIME_FIELDS,
    reject_forbidden_runtime_fields,
)
from .contracts import (
    AnswerObservation,
    ChoiceOption,
    ControllerState,
    EvidenceItem,
    EvidenceMemoryView,
    MultipleChoiceTask,
    Plan,
    Provenance,
    RetrievalResult,
    RuntimeQuestion,
    SourcePolicy,
)


class BenchmarkAdapterError(ValueError):
    """Base error for malformed or unsafe benchmark-boundary data."""


class GoldLeakageError(BenchmarkAdapterError):
    """Raised when evaluator/reference data reaches a runtime boundary."""


class DuplicateReferenceError(BenchmarkAdapterError):
    """Raised when one canonical retrieval batch repeats an evidence ID."""


class MissingReferenceError(BenchmarkAdapterError):
    """Raised when a serialized prediction cites unavailable evidence."""


class ChoiceOutputError(BenchmarkAdapterError):
    """Raised when an accepted answer has no unambiguous permitted choice."""


_FORBIDDEN_FIELDS = FORBIDDEN_RUNTIME_FIELDS


def _reject_forbidden_fields(value: object, *, path: str = "record") -> None:
    """Fail closed if evaluator-like keys occur at any nested mapping level."""
    reject_forbidden_runtime_fields(
        value,
        path=path,
        error_type=GoldLeakageError,
    )


def _require_text(value: object, field_name: str) -> str:
    if type(value) is not str or not value.strip():
        raise BenchmarkAdapterError(f"{field_name} must be non-empty text")
    return value


def _require_unique_ids(values: Sequence[object], field_name: str) -> Tuple[str, ...]:
    normalized = tuple(_require_text(value, field_name) for value in values)
    if len(normalized) != len(set(normalized)):
        raise DuplicateReferenceError(f"duplicate {field_name}")
    return normalized


def _safe_metadata(value: object, field_name: str) -> Mapping[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise BenchmarkAdapterError(f"{field_name} must be a mapping")
    _reject_forbidden_fields(value, path=field_name)
    return dict(value)


@dataclass(frozen=True)
class MirageRuntimeSample:
    """Sanitized sample metadata kept outside ``ControllerState`` inputs.

    ``options``, ``dataset`` and ``split`` are retained for the benchmark
    adapter/evaluator boundary.  ``to_runtime_question`` intentionally sends
    only the question text and a caller-provided or sample-derived run ID;
    options therefore cannot enter a QOR retrieval query through metadata.
    """

    sample_id: str
    dataset: str
    split: str
    question_text: str
    options: Tuple[Tuple[str, str], ...]
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _require_text(self.sample_id, "sample_id")
        _require_text(self.dataset, "dataset")
        _require_text(self.split, "split")
        _require_text(self.question_text, "question_text")
        normalized_options = []
        seen_labels = set()
        for option in self.options:
            if not isinstance(option, tuple) or len(option) != 2:
                raise BenchmarkAdapterError("options must contain (label, text) pairs")
            label = _require_text(option[0], "option label")
            text = _require_text(option[1], "option text")
            if label in seen_labels:
                raise DuplicateReferenceError("duplicate option label")
            seen_labels.add(label)
            normalized_options.append((label, text))
        if not normalized_options:
            raise BenchmarkAdapterError("options must not be empty")
        object.__setattr__(self, "options", tuple(normalized_options))
        object.__setattr__(self, "metadata", dict(_safe_metadata(self.metadata, "metadata")))

    @classmethod
    def from_record(
        cls,
        record: Mapping[str, Any],
        *,
        dataset: str,
        split: str,
        metadata: Optional[Mapping[str, Any]] = None,
    ) -> "MirageRuntimeSample":
        """Build a runtime sample from a gold-free record.

        The official benchmark record contains an answer key.  Callers must
        remove evaluator-only fields before this method; the method rejects
        them rather than accepting and silently discarding them.
        """

        if not isinstance(record, Mapping):
            raise BenchmarkAdapterError("sample record must be a mapping")
        _reject_forbidden_fields(record)
        allowed = {"id", "sample_id", "question", "question_text", "options"}
        unknown = set(record) - allowed
        if unknown:
            raise BenchmarkAdapterError(
                "unexpected runtime sample fields: "
                + ", ".join(sorted(str(item) for item in unknown))
            )
        sample_id = record.get("sample_id", record.get("id"))
        question_text = record.get("question_text", record.get("question"))
        if sample_id is None or question_text is None:
            raise BenchmarkAdapterError("sample_id and question are required")
        raw_options = record.get("options")
        if not isinstance(raw_options, Mapping):
            raise BenchmarkAdapterError("options must be a mapping")
        options = tuple(
            (label, raw_options[label])
            for label in sorted(raw_options, key=lambda value: str(value))
        )
        return cls(
            sample_id=sample_id,
            dataset=dataset,
            split=split,
            question_text=question_text,
            options=options,
            metadata={} if metadata is None else metadata,
        )

    @property
    def option_labels(self) -> Tuple[str, ...]:
        return tuple(label for label, _ in self.options)

    @property
    def option_map(self) -> Mapping[str, str]:
        return dict(self.options)

    def to_choice_task(self) -> MultipleChoiceTask:
        """Return generator-only options; this object is never a retriever query."""

        return MultipleChoiceTask(
            options=tuple(
                ChoiceOption(label=label, text=text) for label, text in self.options
            )
        )

    @property
    def retrieval_query(self) -> str:
        """The only query text supplied to the retriever."""

        return self.question_text

    def to_runtime_question(self, run_id: Optional[str] = None) -> RuntimeQuestion:
        return RuntimeQuestion(
            run_id=self.sample_id if run_id is None else _require_text(run_id, "run_id"),
            question_text=self.question_text,
        )


class ChoiceOutputMapper:
    """Map only an explicit structured choice (or an exact label) to a label."""

    @staticmethod
    def map_answer(answer: AnswerObservation, task: MultipleChoiceTask) -> str:
        if not isinstance(answer, AnswerObservation):
            raise ChoiceOutputError("answer is not a typed observation")
        if not isinstance(task, MultipleChoiceTask):
            raise ChoiceOutputError("choice task is not typed")
        candidate = answer.choice_label
        if candidate is None:
            # Legacy/synthetic compatibility is intentionally strict: a full
            # prose answer is ambiguous and is not guessed into a choice.
            exact_text = answer.text.strip()
            if exact_text in task.labels:
                candidate = exact_text
        if candidate not in task.labels:
            raise ChoiceOutputError("missing_or_ambiguous_choice")
        return candidate


@dataclass(frozen=True)
class MirageSnippet:
    """Corpus-facing snippet record with explicit source identity."""

    snippet_id: str
    text: str
    source_ref: str
    document_id: str
    retrieval_round: int
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for value, name in (
            (self.snippet_id, "snippet_id"),
            (self.text, "text"),
            (self.source_ref, "source_ref"),
            (self.document_id, "document_id"),
        ):
            _require_text(value, name)
        if type(self.retrieval_round) is not int or self.retrieval_round < 1:
            raise BenchmarkAdapterError("retrieval_round must be a positive integer")
        object.__setattr__(
            self, "metadata", dict(_safe_metadata(self.metadata, "snippet metadata"))
        )

    @classmethod
    def from_record(
        cls,
        record: Mapping[str, Any],
        *,
        retrieval_round: int,
    ) -> "MirageSnippet":
        if not isinstance(record, Mapping):
            raise BenchmarkAdapterError("snippet record must be a mapping")
        _reject_forbidden_fields(record)
        allowed = {"id", "snippet_id", "text", "source_ref", "document_id", "metadata"}
        unknown = set(record) - allowed
        if unknown:
            raise BenchmarkAdapterError(
                "unexpected snippet fields: "
                + ", ".join(sorted(str(item) for item in unknown))
            )
        snippet_id = record.get("snippet_id", record.get("id"))
        required = {
            "snippet_id": snippet_id,
            "text": record.get("text"),
            "source_ref": record.get("source_ref"),
            "document_id": record.get("document_id"),
        }
        if any(value is None for value in required.values()):
            raise BenchmarkAdapterError("snippet id, text, source_ref and document_id are required")
        return cls(
            snippet_id=snippet_id,
            text=required["text"],
            source_ref=required["source_ref"],
            document_id=required["document_id"],
            retrieval_round=retrieval_round,
            metadata=record.get("metadata", {}),
        )


@dataclass(frozen=True)
class MirageEvidenceAdapter:
    """Convert corpus snippets to canonical, auditable evidence."""

    corpus_id: str
    provider_id: str = "mirage-medrag"

    def __post_init__(self) -> None:
        _require_text(self.corpus_id, "corpus_id")
        _require_text(self.provider_id, "provider_id")

    def evidence_id(self, snippet_id: str) -> str:
        return f"{self.corpus_id}:{_require_text(snippet_id, 'snippet_id')}"

    def to_evidence_item(self, snippet: MirageSnippet) -> EvidenceItem:
        if not isinstance(snippet, MirageSnippet):
            raise BenchmarkAdapterError("expected MirageSnippet")
        metadata = dict(snippet.metadata)
        metadata.update(
            {
                "corpus_id": self.corpus_id,
                "document_id": snippet.document_id,
                "snippet_id": snippet.snippet_id,
            }
        )
        return EvidenceItem(
            evidence_id=self.evidence_id(snippet.snippet_id),
            text=snippet.text,
            source_ref=snippet.source_ref,
            provenance=Provenance(
                provider_id=self.provider_id,
                locator=f"{snippet.document_id}#snippet={snippet.snippet_id}",
                retrieval_round=snippet.retrieval_round,
            ),
            metadata=metadata,
        )

    def to_retrieval_result(
        self,
        snippets: Sequence[MirageSnippet],
        *,
        retrieval_round: int,
    ) -> RetrievalResult:
        if type(retrieval_round) is not int or retrieval_round < 1:
            raise BenchmarkAdapterError("retrieval_round must be a positive integer")
        items = []
        seen = set()
        for snippet in snippets:
            item = self.to_evidence_item(snippet)
            if item.evidence_id in seen:
                raise DuplicateReferenceError(
                    f"duplicate evidence reference: {item.evidence_id}"
                )
            seen.add(item.evidence_id)
            items.append(item)
        return RetrievalResult(items=tuple(items), retrieval_round=retrieval_round)


class MirageSnippetSource(Protocol):
    """Provider-neutral index boundary for a future local corpus."""

    def search(self, question_text: str, *, top_k: int) -> Sequence[MirageSnippet]:
        ...


@dataclass
class MirageCorpusRetriever:
    """Canonical Retriever wrapper around a local/provider-neutral snippet source.

    The source receives only ``RuntimeQuestion.question_text``.  Options and
    benchmark metadata remain outside this retrieval boundary, which is
    required for MIRAGE's QOR setting.
    """

    source: MirageSnippetSource
    evidence_adapter: MirageEvidenceAdapter
    top_k: int = 32
    backend_id: str = "mirage-corpus-retriever"

    def __post_init__(self) -> None:
        if type(self.top_k) is not int or self.top_k < 1:
            raise BenchmarkAdapterError("top_k must be a positive integer")

    def retrieve(
        self,
        question: RuntimeQuestion,
        plan: Plan,
        target_obligation_ids: Tuple[str, ...],
        memory: EvidenceMemoryView,
        source_policy: Optional[SourcePolicy] = None,
    ) -> RetrievalResult:
        del plan, target_obligation_ids, source_policy
        next_round = memory.retrieval_round + 1
        snippets = tuple(
            replace(snippet, retrieval_round=next_round)
            for snippet in self.source.search(question.question_text, top_k=self.top_k)
        )
        return self.evidence_adapter.to_retrieval_result(
            snippets,
            retrieval_round=next_round,
        )


@dataclass(frozen=True)
class MiragePrediction:
    """Gold-free prediction artifact for the external MIRAGE evaluator."""

    sample_id: str
    dataset: str
    split: str
    predicted_choice: Optional[str]
    abstained: bool
    evidence_ids: Tuple[str, ...] = ()
    terminal_reason: Optional[str] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _require_text(self.sample_id, "sample_id")
        _require_text(self.dataset, "dataset")
        _require_text(self.split, "split")
        if type(self.abstained) is not bool:
            raise BenchmarkAdapterError("abstained must be boolean")
        if self.predicted_choice is not None:
            _require_text(self.predicted_choice, "predicted_choice")
            if self.abstained:
                raise BenchmarkAdapterError(
                    "abstained prediction cannot contain predicted_choice"
                )
        elif not self.abstained:
            raise BenchmarkAdapterError(
                "non-abstained prediction requires predicted_choice"
            )
        object.__setattr__(
            self,
            "evidence_ids",
            _require_unique_ids(self.evidence_ids, "evidence ID"),
        )
        if self.terminal_reason is not None:
            _require_text(self.terminal_reason, "terminal_reason")
        object.__setattr__(
            self, "metadata", dict(_safe_metadata(self.metadata, "prediction metadata"))
        )

    @classmethod
    def from_sample(
        cls,
        sample: MirageRuntimeSample,
        *,
        predicted_choice: Optional[str],
        abstained: bool,
        evidence_ids: Sequence[str] = (),
        available_evidence_ids: Optional[Sequence[str]] = None,
        terminal_reason: Optional[str] = None,
        metadata: Optional[Mapping[str, Any]] = None,
    ) -> "MiragePrediction":
        if not isinstance(sample, MirageRuntimeSample):
            raise BenchmarkAdapterError("expected MirageRuntimeSample")
        if predicted_choice is not None and predicted_choice not in sample.option_labels:
            raise BenchmarkAdapterError("predicted_choice is not a sample option")
        normalized_ids = _require_unique_ids(evidence_ids, "evidence ID")
        if available_evidence_ids is not None:
            available = set(_require_unique_ids(available_evidence_ids, "available evidence ID"))
            missing = tuple(evidence_id for evidence_id in normalized_ids if evidence_id not in available)
            if missing:
                raise MissingReferenceError(
                    "prediction cites unavailable evidence: " + ", ".join(missing)
                )
        return cls(
            sample_id=sample.sample_id,
            dataset=sample.dataset,
            split=sample.split,
            predicted_choice=predicted_choice,
            abstained=abstained,
            evidence_ids=normalized_ids,
            terminal_reason=terminal_reason,
            metadata={} if metadata is None else metadata,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "abstained": self.abstained,
            "dataset": self.dataset,
            "evidence_ids": list(self.evidence_ids),
            "metadata": dict(self.metadata),
            "predicted_choice": self.predicted_choice,
            "sample_id": self.sample_id,
            "split": self.split,
            "terminal_reason": self.terminal_reason,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "MiragePrediction":
        if not isinstance(value, Mapping):
            raise BenchmarkAdapterError("prediction must be a mapping")
        _reject_forbidden_fields(value, path="prediction")
        required = {"sample_id", "dataset", "split", "predicted_choice", "abstained"}
        if not required.issubset(value):
            raise BenchmarkAdapterError("prediction is missing required fields")
        return cls(
            sample_id=value["sample_id"],
            dataset=value["dataset"],
            split=value["split"],
            predicted_choice=value["predicted_choice"],
            abstained=value["abstained"],
            evidence_ids=value.get("evidence_ids", ()),
            terminal_reason=value.get("terminal_reason"),
            metadata=value.get("metadata", {}),
        )

    @classmethod
    def from_json(cls, value: str) -> "MiragePrediction":
        try:
            decoded = json.loads(value)
        except (TypeError, json.JSONDecodeError) as exc:
            raise BenchmarkAdapterError("invalid prediction JSON") from exc
        return cls.from_dict(decoded)


class MirageBenchmarkAdapter:
    """Facade for the gold-free benchmark boundary used by Method Core."""

    @staticmethod
    def load_runtime_sample(
        record: Mapping[str, Any],
        *,
        dataset: str,
        split: str,
        metadata: Optional[Mapping[str, Any]] = None,
    ) -> MirageRuntimeSample:
        return MirageRuntimeSample.from_record(
            record,
            dataset=dataset,
            split=split,
            metadata=metadata,
        )

    @staticmethod
    def serialize_prediction(prediction: MiragePrediction) -> str:
        if not isinstance(prediction, MiragePrediction):
            raise BenchmarkAdapterError("expected MiragePrediction")
        return prediction.to_json()

    @staticmethod
    def render_evaluator_response(
        sample: MirageRuntimeSample,
        prediction: MiragePrediction,
    ) -> str:
        """Render one valid non-abstained response for MIRAGE's evaluator.

        The official evaluator parses an ``answer_choice`` field from the
        saved response text.  Abstention is intentionally not rendered here:
        MIRAGE's parser has a permissive fallback for malformed text, so
        sending an abstention marker through that path could become an
        implicit guessed choice.  The caller must retain the explicit
        ``MiragePrediction.abstained`` record and count it as incorrect in a
        strict score outside Method Core.
        """

        if not isinstance(sample, MirageRuntimeSample):
            raise BenchmarkAdapterError("expected MirageRuntimeSample")
        if not isinstance(prediction, MiragePrediction):
            raise BenchmarkAdapterError("expected MiragePrediction")
        if (
            prediction.sample_id != sample.sample_id
            or prediction.dataset != sample.dataset
            or prediction.split != sample.split
        ):
            raise BenchmarkAdapterError("prediction does not match sample")
        if prediction.abstained:
            raise ChoiceOutputError("abstention_has_no_answer_choice")
        if prediction.predicted_choice not in sample.option_labels:
            raise ChoiceOutputError("missing_or_invalid_choice")
        return json.dumps(
            {"answer_choice": prediction.predicted_choice},
            sort_keys=True,
        )

    @staticmethod
    def deserialize_prediction(value: str) -> MiragePrediction:
        return MiragePrediction.from_json(value)

    @staticmethod
    def prediction_from_state(
        sample: MirageRuntimeSample,
        state: ControllerState,
    ) -> MiragePrediction:
        """Convert only a terminal runtime outcome to a gold-free prediction."""

        if not isinstance(state, ControllerState):
            raise BenchmarkAdapterError("expected ControllerState")
        if state.terminal_reason is None:
            raise BenchmarkAdapterError("runtime state is not terminal")
        if state.terminal_reason == "accepted":
            if state.answer is None:
                raise ChoiceOutputError("accepted state has no answer")
            choice = ChoiceOutputMapper.map_answer(
                state.answer,
                sample.to_choice_task(),
            )
            return MiragePrediction.from_sample(
                sample,
                predicted_choice=choice,
                abstained=False,
                evidence_ids=state.answer.citation_evidence_ids,
                available_evidence_ids=tuple(
                    item.evidence_id for item in state.evidence.items
                ),
                terminal_reason=state.terminal_reason,
            )
        if state.terminal_reason.startswith("abstain:"):
            return MiragePrediction.from_sample(
                sample,
                predicted_choice=None,
                abstained=True,
                terminal_reason=state.terminal_reason,
            )
        raise BenchmarkAdapterError(
            "unknown terminal outcome: " + state.terminal_reason
        )
