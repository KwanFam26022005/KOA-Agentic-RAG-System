"""Provider-specific Jev DecisionPolicy adapter.

The adapter is deliberately limited to proposing a typed action from the
canonical DecisionView. Controller, ValidActionSet, PolicyGuard, and
ActionExecutor remain the authority for legality and execution.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from typing import Any, Optional

from .contracts import (
    ActionKind,
    DecisionProposal,
    DecisionView,
    PolicyRequestStatus,
    PolicyTelemetry,
    ProposalStatus,
    ProviderError,
)


QUESTION_ID = "next_action"

_ACTION_DESCRIPTIONS = {
    ActionKind.RETRIEVE: "Acquire more evidence for unresolved obligations.",
    ActionKind.GENERATE: "Generate an answer from ready evidence.",
    ActionKind.REVISE: "Revise the existing answer using available evidence.",
    ActionKind.ACCEPT: "Accept the verified answer.",
    ActionKind.ABSTAIN: "Stop safely without accepting the answer.",
}


class _JevResponseError(ValueError):
    def __init__(self, code: str, status: PolicyRequestStatus) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _read_field(value: Any, name: str) -> Any:
    if isinstance(value, Mapping):
        return value.get(name)
    return getattr(value, name, None)


def _wire_options(valid_actions: frozenset[ActionKind]) -> dict[str, str]:
    if not valid_actions or any(
        not isinstance(action, ActionKind) for action in valid_actions
    ):
        raise _JevResponseError(
            "invalid_valid_action_set",
            PolicyRequestStatus.INVALID_RESPONSE,
        )
    return {
        action.name: _ACTION_DESCRIPTIONS[action]
        for action in sorted(valid_actions, key=lambda item: item.value)
    }


def _parse_returned_model(response: Any) -> Optional[str]:
    value = _read_field(response, "model")
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise _JevResponseError(
            "malformed_returned_model",
            PolicyRequestStatus.MALFORMED_RESPONSE,
        )
    return value


def _parse_usage(response: Any) -> Optional[dict[str, int]]:
    usage = _read_field(response, "usage")
    if usage is None:
        return None
    if not isinstance(usage, Mapping) and not hasattr(usage, "input_tokens"):
        raise _JevResponseError(
            "malformed_usage",
            PolicyRequestStatus.MALFORMED_RESPONSE,
        )

    parsed: dict[str, int] = {}
    for field_name in ("input_tokens", "output_tokens"):
        value = _read_field(usage, field_name)
        if value is None:
            continue
        if type(value) is not int or value < 0:
            raise _JevResponseError(
                "malformed_usage",
                PolicyRequestStatus.MALFORMED_RESPONSE,
            )
        parsed[field_name] = value
    return parsed or None


def _parse_confidence(answer: Any) -> Optional[float]:
    value = _read_field(answer, "confidence")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _JevResponseError(
            "malformed_confidence",
            PolicyRequestStatus.MALFORMED_RESPONSE,
        )
    numeric = float(value)
    if not math.isfinite(numeric) or not 0.0 <= numeric <= 1.0:
        raise _JevResponseError(
            "malformed_confidence",
            PolicyRequestStatus.MALFORMED_RESPONSE,
        )
    return numeric


def _parse_probabilities(
    answer: Any,
    option_names: frozenset[str],
) -> dict[str, float]:
    value = _read_field(answer, "probabilities")
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise _JevResponseError(
            "malformed_probabilities",
            PolicyRequestStatus.MALFORMED_RESPONSE,
        )

    parsed: dict[str, float] = {}
    for name, probability in value.items():
        if (
            not isinstance(name, str)
            or name not in option_names
            or isinstance(probability, bool)
            or not isinstance(probability, (int, float))
        ):
            raise _JevResponseError(
                "malformed_probabilities",
                PolicyRequestStatus.MALFORMED_RESPONSE,
            )
        numeric = float(probability)
        if not math.isfinite(numeric) or not 0.0 <= numeric <= 1.0:
            raise _JevResponseError(
                "malformed_probabilities",
                PolicyRequestStatus.MALFORMED_RESPONSE,
            )
        parsed[name] = numeric
    return parsed


def _provider_error_code(error: Exception) -> str:
    name = type(error).__name__.lower()
    status = getattr(error, "status", None)
    if "timeout" in name:
        return "timeout"
    if status == 401 or "authentication" in name:
        return "authentication_error"
    if status == 403 or "permission" in name:
        return "permission_error"
    if status == 429 or "ratelimit" in name or "rate_limit" in name:
        return "rate_limit"
    if "connection" in name:
        return "connection_error"
    if isinstance(status, int) and status >= 400:
        return "api_error"
    return "provider_exception"


class JevDecisionPolicy:
    """TypeSafe Choice-backed policy using only the canonical DecisionView."""

    backend_id = "jev"

    def __init__(
        self,
        *,
        model: str,
        timeout: Optional[float] = None,
        client: Any = None,
        choice_factory: Optional[Callable[..., Any]] = None,
    ) -> None:
        if not isinstance(model, str) or not model:
            raise ValueError("model must be a nonempty string")
        if timeout is not None and timeout <= 0:
            raise ValueError("timeout must be greater than zero")

        from typesafe_sdk import Choice, RetryPolicy

        self.model = model
        self.timeout = timeout
        self._retry_policy = RetryPolicy(max_retries=0)
        self._choice_factory = choice_factory or Choice

        if client is None:
            from typesafe_sdk import TypeSafeClient

            client = TypeSafeClient(
                model=model,
                retry=self._retry_policy,
                timeout=timeout,
            )
        self._client = client

    @property
    def retry_policy(self) -> Any:
        return self._retry_policy

    def close(self) -> None:
        close = getattr(self._client, "close", None)
        if callable(close):
            close()

    def propose(
        self,
        view: DecisionView,
        valid_actions: frozenset[ActionKind],
    ) -> DecisionProposal:
        """Canonical view-only entry; full ControllerState is rejected."""
        return self.propose_view(view, valid_actions)

    def propose_view(
        self,
        view: DecisionView,
        valid_actions: frozenset[ActionKind],
    ) -> DecisionProposal:
        started = time.perf_counter()
        returned_model: Optional[str] = None
        usage: Optional[dict[str, int]] = None
        confidence: Optional[float] = None
        try:
            if not isinstance(view, DecisionView):
                raise _JevResponseError(
                    "malformed_decision_view",
                    PolicyRequestStatus.INVALID_RESPONSE,
                )
            actions = frozenset(valid_actions)
            if actions != view.valid_actions:
                raise _JevResponseError(
                    "valid_action_set_mismatch",
                    PolicyRequestStatus.INVALID_RESPONSE,
                )
            criteria = _wire_options(actions)
            question = self._choice_factory(
                instructions=(
                    "Choose the next controller action from the legal actions."
                ),
                criteria=criteria,
            )
            response = self._client.system_one(
                state=view.to_dict(),
                questions={QUESTION_ID: question},
                model=self.model,
                retry=self._retry_policy,
                timeout=self.timeout,
            )

            returned_model = _parse_returned_model(response)
            usage = _parse_usage(response)
            answers = _read_field(response, "answers")
            if not isinstance(answers, Mapping):
                raise _JevResponseError(
                    "malformed_answers",
                    PolicyRequestStatus.MALFORMED_RESPONSE,
                )
            answer = answers.get(QUESTION_ID)
            if answer is None:
                raise _JevResponseError(
                    "missing_choice_answer",
                    PolicyRequestStatus.MALFORMED_RESPONSE,
                )
            choice = _read_field(answer, "choice")
            if not isinstance(choice, str) or not choice:
                raise _JevResponseError(
                    "malformed_choice",
                    PolicyRequestStatus.MALFORMED_RESPONSE,
                )
            if choice not in criteria:
                raise _JevResponseError(
                    "invalid_action",
                    PolicyRequestStatus.INVALID_RESPONSE,
                )

            confidence = _parse_confidence(answer)
            probabilities = _parse_probabilities(
                answer, frozenset(criteria.keys())
            )
            telemetry = PolicyTelemetry(
                requested_model=self.model,
                returned_model=returned_model,
                usage=usage,
                latency_ms=(time.perf_counter() - started) * 1000.0,
                request_status=PolicyRequestStatus.SUCCESS,
                confidence=confidence,
            )
            return DecisionProposal(
                action=ActionKind[choice],
                backend_id=self.backend_id,
                reason_code="jev_choice",
                probabilities=probabilities,
                telemetry=telemetry,
            )
        except _JevResponseError as exc:
            return self._error_proposal(
                code=exc.code,
                status=exc.status,
                started=started,
                returned_model=returned_model,
                usage=usage,
                confidence=confidence,
            )
        except Exception as exc:
            return self._error_proposal(
                code=_provider_error_code(exc),
                status=PolicyRequestStatus.ERROR,
                started=started,
                returned_model=returned_model,
                usage=usage,
                confidence=confidence,
            )

    def _error_proposal(
        self,
        *,
        code: str,
        status: PolicyRequestStatus,
        started: float,
        returned_model: Optional[str] = None,
        usage: Optional[dict[str, int]] = None,
        confidence: Optional[float] = None,
    ) -> DecisionProposal:
        error = ProviderError(
            stage="decision_policy",
            provider_id=self.backend_id,
            code=code,
            retryable=False,
            attempt=1,
            safe_message=code,
        )
        telemetry = PolicyTelemetry(
            requested_model=self.model,
            returned_model=returned_model,
            usage=usage,
            latency_ms=(time.perf_counter() - started) * 1000.0,
            request_status=status,
            confidence=confidence,
        )
        return DecisionProposal(
            action=None,
            backend_id=self.backend_id,
            reason_code=code,
            status=ProposalStatus.ERROR,
            error=error,
            telemetry=telemetry,
        )


__all__ = ["JevDecisionPolicy", "QUESTION_ID"]
