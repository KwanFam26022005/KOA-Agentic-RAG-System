
"""Deterministic action selection, guarding, and state transitions."""

from __future__ import annotations

from dataclasses import replace
from typing import FrozenSet, Optional, Sequence

from .contracts import (
    ActionExecutor,
    ActionKind,
    AnswerCoverage,
    AnswerObservation,
    AtomicClaim,
    AuthorityBindingStatus,
    BudgetState,
    ClaimSupport,
    ControllerDecision,
    ControllerState,
    DecisionView,
    DecisionPolicy,
    DecisionProposal,
    EvidenceBundle,
    EvidenceCoverage,
    GuardResult,
    ObligationDecisionSummary,
    PlanStatus,
    PostVerificationObservation,
    PostVerificationStatus,
    PreVerificationObservation,
    PolicyTelemetry,
    ProposalStatus,
    ProviderError,
    Plan,
    RunManifest,
    RuntimePhase,
    RuntimeQuestion,
    SourcePolicy,
    SourceValidity,
    VerificationObservation,
    VerificationStatus,
    derive_preverification_status,
)


class PolicyProviderError(RuntimeError):
    """A provider-neutral policy failure that keeps its safe metadata."""

    def __init__(self, error: ProviderError) -> None:
        super().__init__(error.safe_message)
        self.error = error


def _has_usable_plan(state: ControllerState) -> bool:
    obligation_ids = [
        obligation.obligation_id for obligation in state.plan.obligations
    ]
    return (
        state.plan.status is PlanStatus.COMPLETE
        and bool(state.plan.obligations)
        and len(set(obligation_ids)) == len(obligation_ids)
        and all(
            bool(obligation.obligation_id) and bool(obligation.description)
            for obligation in state.plan.obligations
        )
    )


def _expected_obligation_ids(state: ControllerState) -> FrozenSet[str]:
    return frozenset(
        obligation.obligation_id for obligation in state.plan.obligations
    )


def _pre_ready_for_state(state: ControllerState) -> bool:
    pre = state.pre_verification
    if not _has_usable_plan(state) or pre is None or not pre.is_ready:
        return False
    expected = _expected_obligation_ids(state)
    observed = frozenset(item.obligation_id for item in pre.observations)
    return (
        derive_preverification_status(
            tuple(expected),
            pre.observations,
            pre.uncovered_obligation_ids,
            pre.unresolved_discrepancy_ids,
        )
        is VerificationStatus.READY
        and expected == observed
        and len(pre.observations) == len(observed)
        and all(
            _pre_observation_references_are_valid(state, observation)
            for observation in pre.observations
        )
    )


def _retry_allowed(state: ControllerState) -> bool:
    return state.last_error is None or state.last_error.retryable


def _item_has_valid_provenance(item: object, state: ControllerState) -> bool:
    evidence_id = getattr(item, "evidence_id", None)
    text = getattr(item, "text", None)
    source_ref = getattr(item, "source_ref", None)
    provenance = getattr(item, "provenance", None)
    if not isinstance(evidence_id, str) or not evidence_id:
        return False
    if not isinstance(text, str) or not text:
        return False
    if not isinstance(source_ref, str) or not source_ref:
        return False
    if provenance is None:
        return False
    if not isinstance(getattr(provenance, "provider_id", None), str):
        return False
    if not provenance.provider_id:
        return False
    if state.source_policy.require_locator and not isinstance(
        getattr(provenance, "locator", None), str
    ):
        return False
    if state.source_policy.require_locator and not provenance.locator:
        return False
    if type(getattr(provenance, "retrieval_round", None)) is not int:
        return False
    if provenance.retrieval_round < 0:
        return False
    allowed = state.source_policy.allowed_source_refs
    return allowed is None or source_ref in allowed


def _evidence_references_are_valid(
    references: Sequence[str],
    state: ControllerState,
    *,
    require_nonempty: bool = False,
) -> bool:
    """Validate references against the current state, never a prior trace."""

    normalized = tuple(references)
    if require_nonempty and not normalized:
        return False
    if any(type(reference) is not str or not reference for reference in normalized):
        return False
    if len(normalized) != len(set(normalized)):
        return False
    evidence_by_id = {
        item.evidence_id: item for item in state.evidence.items
    }
    if any(reference not in evidence_by_id for reference in normalized):
        return False
    return all(
        _item_has_valid_provenance(evidence_by_id[reference], state)
        for reference in normalized
    )


def _pre_observation_references_are_valid(
    state: ControllerState, observation: VerificationObservation
) -> bool:
    if not _evidence_references_are_valid(
        observation.evidence_ids,
        state,
        require_nonempty=observation.coverage
        in {EvidenceCoverage.COVERED, EvidenceCoverage.PARTIAL},
    ):
        return False
    binding = state.authority_bindings.get(observation.obligation_id)
    if binding is None or binding.status is AuthorityBindingStatus.NONE_REQUIRED:
        return True
    if binding.status is not AuthorityBindingStatus.RESOLVED:
        return False
    by_id = {item.evidence_id: item for item in state.evidence.items}
    return all(by_id[reference].source_ref == binding.source_id
               for reference in observation.evidence_ids)


def _post_observation_references_are_valid(
    state: ControllerState, observation: object
) -> bool:
    support = getattr(observation, "support", None)
    return _evidence_references_are_valid(
        getattr(observation, "evidence_ids", ()),
        state,
        require_nonempty=support
        in {ClaimSupport.SUPPORTED, ClaimSupport.PARTIAL},
    )


def _all_evidence_has_valid_provenance(state: ControllerState) -> bool:
    if (
        type(state.evidence.retrieval_round) is not int
        or state.evidence.retrieval_round < 0
        or not state.evidence.items
    ):
        return False
    evidence_ids = [
        getattr(item, "evidence_id", None) for item in state.evidence.items
    ]
    if len(set(evidence_ids)) != len(evidence_ids):
        return False
    return all(
        _item_has_valid_provenance(item, state) for item in state.evidence.items
    )


def _references_resolve(
    references: Sequence[str], state: ControllerState
) -> bool:
    return _evidence_references_are_valid(
        references,
        state,
        require_nonempty=True,
    )


def _claims_cover_obligations(state: ControllerState) -> bool:
    covered = frozenset(
        obligation_id
        for claim in state.claims
        for obligation_id in claim.obligation_ids
    )
    return _expected_obligation_ids(state).issubset(covered)


def _acceptance_ready(state: ControllerState) -> bool:
    post = state.post_verification
    from .post_decision import CanonicalPostVerificationObservation, validate_canonical_post
    if isinstance(post, CanonicalPostVerificationObservation):
        validate_canonical_post(post, plan=state.plan, claims=state.claims, memory=state.evidence,
            question=getattr(state, "question", None), answer=state.answer, source_policy=state.source_policy)
    if (
        state.phase is not RuntimePhase.POST_VERIFICATION
        or state.answer is None
        or not state.answer.text
        or not state.claims
        or post is None
        or post.status != PostVerificationStatus.PASS
        or post.answer_coverage is not AnswerCoverage.ADDRESSED
        or post.unaddressed_obligation_ids
        or post.unresolved_hard_failure_ids
        or state.last_error is not None
        or not _has_usable_plan(state)
        or not _all_evidence_has_valid_provenance(state)
        or not _claims_cover_obligations(state)
    ):
        return False

    claim_ids = [claim.claim_id for claim in state.claims]
    observed_ids = [observation.claim_id for observation in post.claim_observations]
    if not claim_ids or len(set(claim_ids)) != len(claim_ids):
        return False
    if len(observed_ids) != len(set(observed_ids)):
        return False
    if set(observed_ids) != set(claim_ids):
        return False
    if any(
        observation.support is not ClaimSupport.SUPPORTED
        for observation in post.claim_observations
    ):
        return False
    if any(
        not _post_observation_references_are_valid(state, observation)
        for observation in post.claim_observations
    ):
        return False

    if state.source_policy.require_citations:
        if not _references_resolve(state.answer.citation_evidence_ids, state):
            return False
        if any(
            not _references_resolve(claim.evidence_ids, state)
            for claim in state.claims
        ):
            return False
    else:
        all_references = tuple(
            state.answer.citation_evidence_ids
        ) + tuple(
            evidence_id
            for claim in state.claims
            for evidence_id in claim.evidence_ids
        )
        if all_references and not _references_resolve(all_references, state):
            return False
    if not _t16_citation_contract_ready(state):
        return False
    return True


def _t16_citation_contract_ready(state: ControllerState) -> bool:
    """TASK 16 C1: released prose must carry resolvable inline citations on every segment,
    consistent with the structured list. Structural only; never a semantic-support claim."""
    from .t16 import profile as _t16
    if not _t16.enabled("C1"):
        return True
    from .t16.citation_contract import citation_report
    report = citation_report(state.answer.text, state.answer.citation_evidence_ids,
                             [item.evidence_id for item in state.evidence.items])
    return report["status"] == "PASS"


class ValidActionSet:
    """Compute legal action kinds without consulting any policy backend."""

    @staticmethod
    def compute(state: ControllerState) -> FrozenSet[ActionKind]:
        if state.phase is RuntimePhase.TERMINAL:
            return frozenset()
        if not state.budget.is_well_formed():
            return frozenset({ActionKind.ABSTAIN})
        if state.budget.no_progress_steps >= state.budget.no_progress_limit:
            return frozenset({ActionKind.ABSTAIN})

        actions = {ActionKind.ABSTAIN}

        if state.phase is RuntimePhase.EVIDENCE_ACQUISITION:
            if (
                _has_usable_plan(state)
                and state.budget.can_retrieve()
                and _retry_allowed(state)
            ):
                actions.add(ActionKind.RETRIEVE)
            return frozenset(actions)

        if state.phase is RuntimePhase.PRE_VERIFICATION:
            pre = state.pre_verification
            if pre is None or pre.status is VerificationStatus.ERROR:
                return frozenset(actions)
            if _pre_ready_for_state(state):
                if (
                    state.budget.can_model_call()
                    and _all_evidence_has_valid_provenance(state)
                    and _retry_allowed(state)
                ):
                    actions.add(ActionKind.GENERATE)
            elif (
                _has_usable_plan(state)
                and state.budget.can_retrieve()
                and _retry_allowed(state)
            ):
                actions.add(ActionKind.RETRIEVE)
            return frozenset(actions)

        if state.phase is RuntimePhase.GENERATION:
            return frozenset(actions)

        if state.phase is RuntimePhase.POST_VERIFICATION:
            post = state.post_verification
            from .post_decision import CanonicalPostVerificationObservation, validate_canonical_post
            if isinstance(post, CanonicalPostVerificationObservation):
                validate_canonical_post(post, plan=state.plan, claims=state.claims, memory=state.evidence,
                    question=getattr(state, "question", None), answer=state.answer, source_policy=state.source_policy)
            if post is None or post.status is PostVerificationStatus.ERROR:
                return frozenset(actions)
            if (
                post.status == PostVerificationStatus.PASS
                and post.answer_coverage is AnswerCoverage.ADDRESSED
                and not post.unresolved_hard_failure_ids
            ):
                actions.add(ActionKind.ACCEPT)
            if (
                post.status == PostVerificationStatus.NEEDS_REVISION
                and state.answer is not None
                and post.revision_possible
                and state.budget.can_revise()
                and state.budget.can_model_call()
                and _retry_allowed(state)
            ):
                actions.add(ActionKind.REVISE)
            return frozenset(actions)

        # PLANNING is intentionally fail-closed. A planner result must first
        # move the state to EVIDENCE_ACQUISITION.
        return frozenset(actions)


class DeterministicRulesPolicy:
    """The F0 default policy. It only selects from a precomputed action set."""

    backend_id = "rules"

    def __init__(self, *, authorization_profile=None):
        self.authorization_profile = authorization_profile

    def propose(
        self, view: DecisionView, valid_actions: FrozenSet[ActionKind]
    ) -> DecisionProposal:
        return self.propose_view(view, valid_actions)

    def propose_view(
        self, view: DecisionView, valid_actions: FrozenSet[ActionKind]
    ) -> DecisionProposal:
        if not isinstance(view, DecisionView) or view.valid_actions != valid_actions:
            raise ValueError("policy requires DecisionView and matching valid actions")
        if self.authorization_profile is not None and not self.authorization_profile.canonical_full:
            progress = valid_actions - {ActionKind.ABSTAIN}
            if len(progress) > 1:
                raise ValueError("profile workflow must expose at most one progress action")
            return DecisionProposal(next(iter(progress), ActionKind.ABSTAIN if ActionKind.ABSTAIN in valid_actions else None),
                                    self.backend_id, "explicit_profile_actions")
        action: Optional[ActionKind] = None
        reason = "no_legal_progress"

        if view.phase is RuntimePhase.EVIDENCE_ACQUISITION:
            if ActionKind.RETRIEVE in valid_actions:
                action = ActionKind.RETRIEVE
                reason = "acquire_initial_evidence"
        elif view.phase is RuntimePhase.PRE_VERIFICATION:
            if (
                ActionKind.GENERATE in valid_actions
                and view.pre_ready
            ):
                action = ActionKind.GENERATE
                reason = "evidence_ready"
            elif ActionKind.RETRIEVE in valid_actions:
                action = ActionKind.RETRIEVE
                reason = "evidence_not_ready"
        elif view.phase is RuntimePhase.POST_VERIFICATION:
            if ActionKind.ACCEPT in valid_actions:
                action = ActionKind.ACCEPT
                reason = "post_verification_pass"
            elif ActionKind.REVISE in valid_actions:
                action = ActionKind.REVISE
                reason = "post_verification_needs_revision"

        if action is None and ActionKind.ABSTAIN in valid_actions:
            action = ActionKind.ABSTAIN

        return DecisionProposal(
            action=action,
            backend_id=self.backend_id,
            reason_code=reason,
        )


class FakeDecisionPolicy:
    """Offline fake that can return an illegal proposal or a provider error."""

    def __init__(
        self,
        proposal: Optional[DecisionProposal] = None,
        error: Optional[ProviderError] = None,
        raise_error: bool = False,
        backend_id: str = "fake",
    ) -> None:
        self.proposal = proposal
        self.error = error
        self.raise_error = raise_error
        self.backend_id = backend_id

    def propose(
        self, view: DecisionView, valid_actions: FrozenSet[ActionKind]
    ) -> DecisionProposal:
        if not isinstance(view, DecisionView):
            raise ValueError("policy requires DecisionView")
        if self.raise_error:
            error = self.error or ProviderError(
                stage="decision_policy",
                provider_id=self.backend_id,
                code="fake_exception",
                retryable=False,
                attempt=1,
                safe_message="synthetic policy failure",
            )
            raise PolicyProviderError(error)
        if self.error is not None:
            return DecisionProposal(
                action=None,
                backend_id=self.backend_id,
                reason_code="provider_error",
                status=ProposalStatus.ERROR,
                error=self.error,
            )
        if self.proposal is None:
            return DecisionProposal(
                action=None,
                backend_id=self.backend_id,
                reason_code="malformed_fake_proposal",
            )
        return replace(self.proposal, backend_id=self.backend_id)


class PolicyGuard:
    """Deterministic, fail-closed validation independent of policy choice."""

    def profile_actions(self, state):
        """Canonical authorization for explicitly adjudicated non-FULL profiles.

        FULL callers must project a real ControllerState and use check(). This
        entry point never synthesizes a plan or a verification observation.
        """
        from .authorization import ProfileAuthorizationState
        from .runner_workflow import StepKind, compile_workflow
        if not isinstance(state, ProfileAuthorizationState) or state.profile.canonical_full:
            raise ValueError("FULL authorization requires canonical ControllerState")
        from .post_decision import CanonicalPostVerificationObservation, validate_canonical_post
        if isinstance(state.post_verification, CanonicalPostVerificationObservation):
            validate_canonical_post(state.post_verification, plan=state.plan, claims=state.claims, memory=state.evidence,
                question=getattr(state, "question", None), answer=state.answer, source_policy=state.source_policy)
        v, step = state.profile.variant, state.step
        if state.phase is RuntimePhase.TERMINAL:
            return frozenset()
        legal = {ActionKind.ABSTAIN} if v.abstention else set()
        if (not state.budget.is_well_formed() or not _retry_allowed(state)
                or state.budget.no_progress_steps >= state.budget.no_progress_limit):
            return frozenset(legal)
        declared = {entry.kind for entry in compile_workflow(v)}
        if v.post_verification_revision:
            declared.add(StepKind.REVISE)
        if step.kind not in declared:
            return frozenset()
        if not v.material_obligation_planner and state.plan is not None:
            return frozenset()
        from .variants import PlannerTiming
        plan_required = v.material_obligation_planner and not (
            v.planner_timing is PlannerTiming.POST_GENERATION
            and step.kind in {StepKind.INITIAL_RETRIEVAL, StepKind.GENERATE})
        if plan_required and (state.plan is None or not _has_usable_plan(state)):
            return frozenset()
        action = {
            StepKind.INITIAL_RETRIEVAL: ActionKind.RETRIEVE,
            StepKind.CORRECTIVE_RETRIEVAL: ActionKind.RETRIEVE,
            StepKind.GENERATE: ActionKind.GENERATE,
            StepKind.REVISE: ActionKind.REVISE,
            StepKind.EMIT_ANSWER: ActionKind.ACCEPT,
        }.get(step.kind)
        if action is not None and self._profile_action_ready(state, action):
            legal.add(action)
        return frozenset(legal)

    def check_profile(self, state, proposal, valid_actions):
        try:
            expected = self.profile_actions(state)
            if frozenset(valid_actions) != expected:
                return GuardResult(False, "valid_action_set_mismatch")
            if state.phase is RuntimePhase.TERMINAL:
                return GuardResult(False, "terminal_state")
            if not isinstance(proposal, DecisionProposal) or proposal.status is not ProposalStatus.READY:
                return GuardResult(False, "malformed_proposal")
            if not isinstance(proposal.action, ActionKind) or proposal.action not in expected:
                return GuardResult(False, "action_not_valid")
            if not state.budget.is_well_formed():
                return GuardResult(False, "malformed_budget")
            obligations = set() if state.plan is None else {o.obligation_id for o in state.plan.obligations}
            if (not set(proposal.target_obligation_ids) <= obligations
                    or not set(proposal.target_claim_ids) <= {c.claim_id for c in state.claims}):
                return GuardResult(False, "unknown_target")
            return GuardResult(True, "profile_authorized")
        except Exception:
            return GuardResult(False, "guard_evaluation_error")

    @staticmethod
    def _profile_action_ready(state, action):
        from .contracts import RetrievalMode
        from .runner_workflow import StepKind
        from .variants import CorrectionKind, EvidenceGate, PlannerTiming
        v, step, budget = state.profile.variant, state.step, state.budget
        if action is ActionKind.RETRIEVE:
            initial = step.kind is StepKind.INITIAL_RETRIEVAL
            mode = RetrievalMode.INITIAL if initial else RetrievalMode.CORRECTIVE
            if not budget.can_retrieve(mode):
                return False
            if initial:
                return state.phase is RuntimePhase.EVIDENCE_ACQUISITION and state.answer is None
            if step.correction_strategy is not v.correction_strategy:
                return False
            if v.correction_strategy is CorrectionKind.VERSION1_CLAIM_TRIGGERED:
                post = state.post_verification
                return (state.phase is RuntimePhase.POST_VERIFICATION and state.answer is not None
                    and bool(state.claims) and post is not None
                    and post.status is not PostVerificationStatus.ERROR
                    and len(post.claim_observations) == len(state.claims)
                    and {c.claim_id for c in state.claims} == {o.claim_id for o in post.claim_observations}
                    and any(o.support is not ClaimSupport.SUPPORTED for o in post.claim_observations))
            if state.phase is not RuntimePhase.PRE_VERIFICATION:
                return False
            if v.generic_gap_state:
                return state.generic is not None and not state.generic.sufficient and bool(state.generic.missing_information)
            return (state.pre_verification is not None
                and state.pre_verification.status is not VerificationStatus.ERROR
                and not _pre_ready_for_state(state))
        if not _all_evidence_has_valid_provenance(state):
            return False
        pre_ready = state.generic.sufficient if state.generic is not None else (
            state.plan is not None and _pre_ready_for_state(state))
        if action is ActionKind.GENERATE:
            if (state.phase is not RuntimePhase.GENERATION or state.answer is not None
                    or budget.retrieval.initial_retrievals_used != 1 or not budget.can_model_call()):
                return False
            if v.planner_timing is PlannerTiming.POST_GENERATION and state.plan is not None:
                return False
            if v.pre_generation_verification and (state.generic is None and state.pre_verification is None):
                return False
            return v.evidence_gate not in {EvidenceGate.PRE_GENERATION, EvidenceGate.DUAL} or pre_ready
        if action is ActionKind.REVISE:
            if (state.answer is None or not budget.can_revise() or not budget.can_model_call()):
                return False
            if v.revise_after_new_evidence:
                return (state.phase is RuntimePhase.PRE_VERIFICATION and state.new_evidence
                    and budget.retrieval.corrective_retrievals_used == 1 and pre_ready)
            return v.post_verification_revision and PolicyGuard._check_revise(state).allowed
        if action is ActionKind.ACCEPT:
            if state.phase is not RuntimePhase.POST_VERIFICATION or state.answer is None or not state.answer.text.strip():
                return False
            if not _evidence_references_are_valid(state.answer.citation_evidence_ids, state,
                                                  require_nonempty=state.source_policy.require_citations):
                return False
            if v.evidence_obligation_mapper and state.pre_verification is not None and not pre_ready:
                return False
            if v.obligation_answer_completeness:
                return _acceptance_ready(state)
            if v.atomic_post_verifier:
                post = state.post_verification
                from .post_decision import CanonicalPostVerificationObservation, validate_canonical_post
                canonical_post = isinstance(post, CanonicalPostVerificationObservation)
                if canonical_post:
                    validate_canonical_post(post, claims=state.claims, memory=state.evidence,
                        question=getattr(state, "question", None), answer=state.answer, source_policy=state.source_policy)
                return (post is not None and post.status == PostVerificationStatus.PASS
                    and not post.unresolved_hard_failure_ids and bool(state.claims)
                    and len({c.claim_id for c in state.claims}) == len(state.claims)
                    and len(post.claim_observations) == len(state.claims)
                    and {o.claim_id for o in post.claim_observations} == {c.claim_id for c in state.claims}
                    and all(o.support is ClaimSupport.SUPPORTED and (canonical_post or not o.discrepancy_ids)
                            and _post_observation_references_are_valid(state, o) for o in post.claim_observations)
                    and all(_evidence_references_are_valid(c.evidence_ids, state, require_nonempty=True)
                            for c in state.claims))
            return True
        return False

    def check(
        self,
        state: ControllerState,
        proposal: object,
        valid_actions: FrozenSet[ActionKind],
    ) -> GuardResult:
        try:
            expected_actions = ValidActionSet.compute(state)
            supplied_actions = frozenset(valid_actions)
        except Exception:
            return GuardResult(False, "malformed_valid_action_set")
        if supplied_actions != expected_actions:
            return GuardResult(False, "valid_action_set_mismatch")
        if state.phase is RuntimePhase.TERMINAL:
            return GuardResult(False, "terminal_state")
        if not isinstance(proposal, DecisionProposal):
            return GuardResult(False, "malformed_proposal")
        if proposal.status is not ProposalStatus.READY:
            return GuardResult(False, "policy_provider_error")
        if not isinstance(proposal.action, ActionKind):
            return GuardResult(False, "unknown_action")
        if proposal.action not in expected_actions:
            return GuardResult(False, "action_not_valid")
        if not state.budget.is_well_formed():
            return GuardResult(False, "malformed_budget")
        if not self._target_ids_are_valid(state, proposal):
            return GuardResult(False, "unknown_target")

        action = proposal.action
        if action is ActionKind.ABSTAIN:
            return GuardResult(True, "abstain")
        try:
            if action is ActionKind.RETRIEVE:
                return self._check_retrieve(state)
            if action is ActionKind.GENERATE:
                return self._check_generate(state)
            if action is ActionKind.REVISE:
                return self._check_revise(state)
            if action is ActionKind.ACCEPT:
                return self._check_accept(state)
        except Exception:
            return GuardResult(False, "guard_evaluation_error")
        return GuardResult(False, "unknown_action")

    @staticmethod
    def _target_ids_are_valid(
        state: ControllerState, proposal: DecisionProposal
    ) -> bool:
        try:
            target_obligations = tuple(proposal.target_obligation_ids)
            target_claims = tuple(proposal.target_claim_ids)
            if any(type(item) is not str for item in target_obligations):
                return False
            if any(type(item) is not str for item in target_claims):
                return False
            obligation_ids = _expected_obligation_ids(state)
            claim_ids = frozenset(claim.claim_id for claim in state.claims)
            return (
                set(target_obligations).issubset(obligation_ids)
                and set(target_claims).issubset(claim_ids)
            )
        except Exception:
            return False

    @staticmethod
    def _check_retrieve(state: ControllerState) -> GuardResult:
        if state.phase not in {
            RuntimePhase.EVIDENCE_ACQUISITION,
            RuntimePhase.PRE_VERIFICATION,
        }:
            return GuardResult(False, "retrieve_wrong_phase")
        if not _has_usable_plan(state):
            return GuardResult(False, "empty_or_unavailable_plan")
        if not state.budget.can_retrieve():
            return GuardResult(False, "retrieval_budget_exhausted")
        if not _retry_allowed(state):
            return GuardResult(False, "non_retryable_provider_error")
        return GuardResult(True, "retrieve_allowed")

    @staticmethod
    def _check_generate(state: ControllerState) -> GuardResult:
        if state.phase is not RuntimePhase.PRE_VERIFICATION:
            return GuardResult(False, "generate_wrong_phase")
        if not _pre_ready_for_state(state):
            return GuardResult(False, "evidence_not_ready")
        if not state.budget.can_model_call():
            return GuardResult(False, "model_call_ceiling_exhausted")
        if not _all_evidence_has_valid_provenance(state):
            return GuardResult(False, "invalid_evidence_provenance")
        if not _retry_allowed(state):
            return GuardResult(False, "non_retryable_provider_error")
        return GuardResult(True, "generate_allowed")

    @staticmethod
    def _check_revise(state: ControllerState) -> GuardResult:
        post = state.post_verification
        from .post_decision import CanonicalPostVerificationObservation, validate_canonical_post
        if isinstance(post, CanonicalPostVerificationObservation):
            validate_canonical_post(post, plan=state.plan, claims=state.claims, memory=state.evidence,
                question=getattr(state, "question", None), answer=state.answer, source_policy=state.source_policy)
        if state.phase is not RuntimePhase.POST_VERIFICATION:
            return GuardResult(False, "revise_wrong_phase")
        if state.answer is None:
            return GuardResult(False, "answer_required_for_revision")
        if (
            post is None
            or post.status != PostVerificationStatus.NEEDS_REVISION
            or not post.revision_possible
        ):
            return GuardResult(False, "revision_not_allowed")
        if not state.budget.can_revise():
            return GuardResult(False, "revision_budget_exhausted")
        if not state.budget.can_model_call():
            return GuardResult(False, "model_call_ceiling_exhausted")
        if not _all_evidence_has_valid_provenance(state):
            return GuardResult(False, "invalid_evidence_provenance")
        if not _retry_allowed(state):
            return GuardResult(False, "non_retryable_provider_error")
        return GuardResult(True, "revise_allowed")

    @staticmethod
    def _check_accept(state: ControllerState) -> GuardResult:
        if not _acceptance_ready(state):
            return GuardResult(False, "acceptance_hard_guard_failed")
        return GuardResult(True, "accept_allowed")


def _next_phase_for_action(action: ActionKind) -> RuntimePhase:
    if action is ActionKind.RETRIEVE:
        return RuntimePhase.PRE_VERIFICATION
    if action in {ActionKind.GENERATE, ActionKind.REVISE}:
        return RuntimePhase.GENERATION
    return RuntimePhase.TERMINAL


class Controller:
    """Core decision and transition engine; role providers remain injected."""

    def __init__(
        self,
        policy: DecisionPolicy,
        guard: Optional[PolicyGuard] = None,
        fallback_policy: Optional[DecisionPolicy] = None,
        bypass_single_action: bool = False,
    ) -> None:
        self.policy = policy
        self.guard = guard or PolicyGuard()
        self.fallback_policy = fallback_policy or DeterministicRulesPolicy()
        self.bypass_single_action = bypass_single_action

    @staticmethod
    def initial_state(
        question: RuntimeQuestion,
        manifest: RunManifest,
        budget: BudgetState,
        source_policy: SourcePolicy,
    ) -> ControllerState:
        plan = Plan(
            plan_id=f"{question.run_id}:plan",
            run_id=question.run_id,
            status=PlanStatus.UNAVAILABLE,
            obligations=(),
        )
        return ControllerState(
            manifest=manifest,
            question=question,
            plan=plan,
            evidence=EvidenceBundle(),
            budget=budget,
            phase=RuntimePhase.PLANNING,
            source_policy=source_policy,
        )

    @staticmethod
    def decision_view(
        state: ControllerState,
        valid_actions: Optional[FrozenSet[ActionKind]] = None,
    ) -> DecisionView:
        """Project current state into the canonical policy-facing view."""

        actions = (
            ValidActionSet.compute(state)
            if valid_actions is None
            else frozenset(valid_actions)
        )
        observations = {
            observation.obligation_id: observation
            for observation in (
                state.pre_verification.observations
                if state.pre_verification is not None
                else ()
            )
        }
        summaries = tuple(
            ObligationDecisionSummary(
                obligation_id=obligation.obligation_id,
                coverage=(
                    observations[obligation.obligation_id].coverage
                    if obligation.obligation_id in observations
                    else EvidenceCoverage.MISSING
                ),
                source_validity=(
                    observations[obligation.obligation_id].source_validity
                    if obligation.obligation_id in observations
                    else SourceValidity.UNKNOWN
                ),
                evidence_ids=(
                    observations[obligation.obligation_id].evidence_ids
                    if obligation.obligation_id in observations
                    else ()
                ),
                discrepancy_ids=(
                    observations[obligation.obligation_id].discrepancy_ids
                    if obligation.obligation_id in observations
                    else ()
                ),
            )
            for obligation in state.plan.obligations
        )
        prior_action = (
            state.trace.events[-1].action if state.trace.events else None
        )
        return DecisionView(
            phase=state.phase,
            valid_actions=actions,
            obligation_summaries=summaries,
            pre_status=(
                state.pre_verification.status
                if state.pre_verification is not None
                else None
            ),
            pre_ready=_pre_ready_for_state(state),
            post_verification=state.post_verification,
            answer_exists=state.answer is not None,
            claims_exist=bool(state.claims),
            budget=state.budget,
            prior_action=prior_action,
            no_progress_steps=state.budget.no_progress_steps,
            last_error=state.last_error,
        )

    @staticmethod
    def after_planning(state: ControllerState, plan: Plan) -> ControllerState:
        if state.phase is not RuntimePhase.PLANNING:
            raise ValueError("planning result requires planning phase")
        if (
            plan.status is PlanStatus.COMPLETE
            and plan.obligations
            and all(
                obligation.obligation_id and obligation.description
                for obligation in plan.obligations
            )
        ):
            return replace(
                state,
                plan=plan,
                phase=RuntimePhase.EVIDENCE_ACQUISITION,
                terminal_reason=None,
            )
        reason = (
            "empty_plan"
            if plan.status is PlanStatus.EMPTY
            else "planner_error"
            if plan.status is PlanStatus.UNAVAILABLE
            else "empty_plan"
        )
        return replace(
            state,
            plan=plan,
            phase=RuntimePhase.TERMINAL,
            terminal_reason=reason,
        )

    def decide(self, state: ControllerState) -> ControllerDecision:
        valid_actions = ValidActionSet.compute(state)
        if state.phase is RuntimePhase.TERMINAL:
            proposal = DecisionProposal(
                action=None,
                backend_id="controller",
                reason_code="terminal_state",
            )
            return ControllerDecision(
                proposal=proposal,
                valid_actions=valid_actions,
                approved_action=None,
                guard_passed=False,
                reason_code="terminal_state",
                next_phase=RuntimePhase.TERMINAL,
            )

        provider_error: Optional[ProviderError] = None
        fallback_used = False
        proposal: object
        policy_telemetry: Optional[PolicyTelemetry] = None
        view = self.decision_view(state, valid_actions)
        if self.bypass_single_action and len(valid_actions) == 1:
            only_action = next(iter(valid_actions))
            proposal = DecisionProposal(
                action=only_action,
                backend_id="controller-single-action",
                reason_code="single_valid_action",
            )
        else:
            try:
                propose_view = getattr(self.policy, "propose_view", None)
                if callable(propose_view):
                    proposal = propose_view(view, valid_actions)
                else:
                    proposal = self.policy.propose(view, valid_actions)
            except PolicyProviderError as exc:
                provider_error = exc.error
                proposal = None
            except Exception as exc:  # fail closed at the provider boundary
                provider_error = ProviderError(
                    stage="decision_policy",
                    provider_id=getattr(self.policy, "backend_id", "unknown"),
                    code="policy_exception",
                    retryable=False,
                    attempt=1,
                    safe_message=type(exc).__name__,
                )
                proposal = None

        if isinstance(proposal, DecisionProposal):
            policy_telemetry = proposal.telemetry

        if isinstance(proposal, DecisionProposal) and proposal.status is ProposalStatus.ERROR:
            provider_error = proposal.error or ProviderError(
                stage="decision_policy",
                provider_id=proposal.backend_id,
                code="policy_error",
                retryable=False,
                attempt=1,
                safe_message="policy returned an error proposal",
            )
            proposal = None

        if proposal is None:
            fallback_used = True
            try:
                propose_view = getattr(self.fallback_policy, "propose_view", None)
                if callable(propose_view):
                    proposal = propose_view(view, valid_actions)
                else:
                    proposal = self.fallback_policy.propose(view, valid_actions)
            except Exception as exc:  # the safe fallback must also fail closed
                provider_error = provider_error or ProviderError(
                    stage="decision_policy",
                    provider_id=getattr(
                        self.fallback_policy, "backend_id", "rules"
                    ),
                    code="fallback_policy_exception",
                    retryable=False,
                    attempt=1,
                    safe_message=type(exc).__name__,
                )
                proposal = DecisionProposal(
                    action=ActionKind.ABSTAIN
                    if ActionKind.ABSTAIN in valid_actions
                    else None,
                    backend_id="controller-fallback",
                    reason_code="safe_abstain_after_policy_error",
                )

            if (
                isinstance(proposal, DecisionProposal)
                and policy_telemetry is not None
            ):
                proposal = replace(proposal, telemetry=policy_telemetry)

        # A failed policy backend must never turn into an implicit acceptance.
        # The fallback remains useful for retrieval/generation/revision, while
        # ACCEPT requires an explicit successful policy proposal.
        if (
            fallback_used
            and isinstance(proposal, DecisionProposal)
            and proposal.action is ActionKind.ACCEPT
        ):
            proposal = DecisionProposal(
                action=ActionKind.ABSTAIN
                if ActionKind.ABSTAIN in valid_actions
                else None,
                backend_id="controller-fallback",
                reason_code="safe_abstain_after_policy_error",
            )

        if not isinstance(proposal, DecisionProposal):
            proposal = DecisionProposal(
                action=None,
                backend_id=getattr(self.policy, "backend_id", "unknown"),
                reason_code="malformed_proposal",
                status=ProposalStatus.ERROR,
                error=provider_error,
            )

        guard_result = self.guard.check(state, proposal, valid_actions)
        if not guard_result.allowed:
            return ControllerDecision(
                proposal=proposal,
                valid_actions=valid_actions,
                approved_action=None,
                guard_passed=False,
                reason_code=guard_result.reason_code,
                next_phase=RuntimePhase.TERMINAL,
                fallback_used=fallback_used,
                provider_error=provider_error,
                telemetry=policy_telemetry,
            )

        assert proposal.action is not None
        reason_code = (
            "policy_fallback"
            if fallback_used
            else guard_result.reason_code
        )
        return ControllerDecision(
            proposal=proposal,
            valid_actions=valid_actions,
            approved_action=proposal.action,
            guard_passed=True,
            reason_code=reason_code,
            next_phase=_next_phase_for_action(proposal.action),
            fallback_used=fallback_used,
            provider_error=provider_error,
            telemetry=policy_telemetry or proposal.telemetry,
        )

    def transition(
        self,
        state: ControllerState,
        decision: ControllerDecision,
        progressed: Optional[bool] = True,
    ) -> ControllerState:
        if state.phase is RuntimePhase.TERMINAL:
            return state

        if not isinstance(decision, ControllerDecision):
            return self._terminal(
                state,
                reason="abstain:malformed_decision",
                backend_id="controller",
                guard_passed=False,
            )

        current_actions = ValidActionSet.compute(state)
        if decision.valid_actions != current_actions:
            return self._terminal(
                state,
                reason="abstain:stale_or_invalid_decision",
                backend_id=(
                    decision.proposal.backend_id
                    if isinstance(decision.proposal, DecisionProposal)
                    else "controller"
                ),
                guard_passed=False,
                provider_error=decision.provider_error,
                telemetry=decision.telemetry,
            )

        if not decision.guard_passed or decision.approved_action is None:
            return self._terminal(
                state,
                reason=f"abstain:{decision.reason_code}",
                backend_id=(
                    decision.proposal.backend_id
                    if isinstance(decision.proposal, DecisionProposal)
                    else "controller"
                ),
                guard_passed=False,
                provider_error=decision.provider_error,
                telemetry=decision.telemetry,
            )

        if not isinstance(decision.proposal, DecisionProposal):
            return self._terminal(
                state,
                reason="abstain:malformed_decision",
                backend_id="controller",
                guard_passed=False,
                provider_error=decision.provider_error,
                telemetry=decision.telemetry,
            )

        if not isinstance(decision.approved_action, ActionKind):
            return self._terminal(
                state,
                reason="abstain:unknown_action",
                backend_id=decision.proposal.backend_id,
                guard_passed=False,
                provider_error=decision.provider_error,
                telemetry=decision.telemetry,
            )

        if decision.proposal.action is not decision.approved_action:
            return self._terminal(
                state,
                reason="abstain:decision_action_mismatch",
                backend_id=decision.proposal.backend_id,
                guard_passed=False,
                provider_error=decision.provider_error,
                telemetry=decision.telemetry,
            )

        # Recompute the guard at execution time.  A caller-controlled
        # guard_passed flag or a decision from an earlier state is never
        # sufficient authorization for a transition.
        try:
            guard_result = self.guard.check(
                state, decision.proposal, current_actions
            )
        except Exception:
            return self._terminal(
                state,
                reason="abstain:guard_evaluation_error",
                backend_id=decision.proposal.backend_id,
                guard_passed=False,
                provider_error=decision.provider_error,
                telemetry=decision.telemetry,
            )
        if not guard_result.allowed:
            return self._terminal(
                state,
                reason=f"abstain:{guard_result.reason_code}",
                backend_id=decision.proposal.backend_id,
                guard_passed=False,
                provider_error=decision.provider_error,
                telemetry=decision.telemetry,
            )

        action = decision.approved_action
        expected_actions = current_actions
        if action not in expected_actions:
            return self._terminal(
                state,
                reason="abstain:stale_or_invalid_decision",
                backend_id=decision.proposal.backend_id,
                guard_passed=False,
                provider_error=decision.provider_error,
                telemetry=decision.telemetry,
            )
        if decision.next_phase is not _next_phase_for_action(action):
            return self._terminal(
                state,
                reason="abstain:invalid_transition",
                backend_id=decision.proposal.backend_id,
                guard_passed=False,
                provider_error=decision.provider_error,
                telemetry=decision.telemetry,
            )

        try:
            budget = state.budget
            if action is ActionKind.RETRIEVE:
                budget = budget.consume_retrieval(budget.retrieval.next_mode)
                if progressed is not None:
                    budget = budget.record_progress(progressed)
            elif action is ActionKind.GENERATE:
                budget = budget.consume_model_call()
                if progressed is not None:
                    budget = budget.record_progress(progressed)
            elif action is ActionKind.REVISE:
                budget = budget.consume_revision().consume_model_call()
                if progressed is not None:
                    budget = budget.record_progress(progressed)
        except ValueError:
            return self._terminal(
                state,
                reason="abstain:budget_rejected",
                backend_id=decision.proposal.backend_id,
                guard_passed=False,
                provider_error=decision.provider_error,
                telemetry=decision.telemetry,
            )

        next_phase = _next_phase_for_action(action)
        next_state = replace(state, budget=budget, phase=next_phase)
        if action is ActionKind.RETRIEVE:
            next_state = replace(next_state, pre_verification=None)
        elif action is ActionKind.GENERATE and state.answer is None:
            next_state = replace(next_state, post_verification=None)
        elif action is ActionKind.ACCEPT:
            next_state = replace(next_state, terminal_reason="accepted")
        elif action is ActionKind.ABSTAIN:
            next_state = replace(
                next_state,
                terminal_reason=f"abstain:{decision.reason_code}",
            )
        return self._with_event(
            next_state,
            phase_before=state.phase,
            action=action,
            reason_code=decision.reason_code,
            backend_id=decision.proposal.backend_id,
            guard_passed=True,
            progressed=progressed,
            provider_error=decision.provider_error,
            telemetry=decision.telemetry,
        )

    @staticmethod
    def record_retrieval_result(
        state: ControllerState,
        evidence: EvidenceBundle,
        pre_verification: PreVerificationObservation,
    ) -> ControllerState:
        if state.phase not in {
            RuntimePhase.EVIDENCE_ACQUISITION,
            RuntimePhase.PRE_VERIFICATION,
        }:
            raise ValueError("retrieval result requires evidence phase")
        return replace(
            state,
            evidence=evidence,
            pre_verification=pre_verification,
            phase=RuntimePhase.PRE_VERIFICATION,
            last_error=None,
        )

    @staticmethod
    def record_generation_result(
        state: ControllerState,
        answer: AnswerObservation,
        claims: Sequence[AtomicClaim],
        post_verification: PostVerificationObservation,
    ) -> ControllerState:
        if state.phase is not RuntimePhase.GENERATION:
            raise ValueError("generation result requires generation phase")
        return replace(
            state,
            answer=answer,
            claims=tuple(claims),
            post_verification=post_verification,
            phase=RuntimePhase.POST_VERIFICATION,
            last_error=None,
        )

    @staticmethod
    def record_provider_error(
        state: ControllerState,
        error: ProviderError,
        failed_action: ActionKind,
    ) -> ControllerState:
        if failed_action is ActionKind.RETRIEVE:
            pre = state.pre_verification or PreVerificationObservation(
                status=VerificationStatus.NOT_READY,
                observations=tuple(
                    VerificationObservation(
                        obligation_id=obligation.obligation_id,
                        coverage=EvidenceCoverage.MISSING,
                        source_validity=SourceValidity.UNKNOWN,
                    )
                    for obligation in state.plan.obligations
                ),
                uncovered_obligation_ids=tuple(
                    obligation.obligation_id
                    for obligation in state.plan.obligations
                ),
            )
            return replace(
                state,
                phase=RuntimePhase.PRE_VERIFICATION,
                pre_verification=pre,
                last_error=error,
            )
        if failed_action is ActionKind.GENERATE:
            return replace(
                state,
                phase=RuntimePhase.PRE_VERIFICATION,
                last_error=error,
            )
        if failed_action is ActionKind.REVISE:
            return replace(
                state,
                phase=RuntimePhase.POST_VERIFICATION,
                last_error=error,
            )
        return replace(
            state,
            phase=RuntimePhase.POST_VERIFICATION,
            post_verification=PostVerificationObservation(
                status=PostVerificationStatus.ERROR
            ),
            last_error=error,
        )

    @staticmethod
    def record_operation_event(
        state: ControllerState,
        *,
        operation: str,
        backend_id: Optional[str],
        authorized: bool = True,
        provider_error: Optional[ProviderError] = None,
        telemetry: Optional[PolicyTelemetry] = None,
    ) -> ControllerState:
        """Append a trace event for a phase-internal provider operation.

        Planner/verifier/role calls are not controller actions, so they use
        ``action=None``.  The event still records whether the operation had
        an explicit phase/budget authorization and any sanitized failure.
        """

        if type(operation) is not str or not operation:
            raise ValueError("operation must be a non-empty string")
        return Controller._with_event(
            state,
            phase_before=state.phase,
            action=None,
            reason_code=operation,
            backend_id=backend_id,
            guard_passed=authorized,
            progressed=None,
            provider_error=provider_error,
            telemetry=telemetry,
        )

    @staticmethod
    def _with_event(
        state: ControllerState,
        phase_before: RuntimePhase,
        action: Optional[ActionKind],
        reason_code: str,
        backend_id: Optional[str],
        guard_passed: bool,
        progressed: Optional[bool],
        provider_error: Optional[ProviderError] = None,
        telemetry: Optional[PolicyTelemetry] = None,
    ) -> ControllerState:
        from .contracts import TraceEvent

        event = TraceEvent(
            step=len(state.trace.events),
            phase_before=phase_before,
            phase_after=state.phase,
            action=action,
            reason_code=reason_code,
            backend_id=backend_id,
            guard_passed=guard_passed,
            progressed=progressed,
            provider_error=provider_error,
            telemetry=telemetry,
        )
        return replace(state, trace=state.trace.append(event))

    def _terminal(
        self,
        state: ControllerState,
        reason: str,
        backend_id: Optional[str],
        guard_passed: bool,
        provider_error: Optional[ProviderError] = None,
        telemetry: Optional[PolicyTelemetry] = None,
    ) -> ControllerState:
        if state.phase is RuntimePhase.TERMINAL:
            return state
        next_state = replace(
            state,
            phase=RuntimePhase.TERMINAL,
            terminal_reason=reason,
        )
        return self._with_event(
            next_state,
            phase_before=state.phase,
            action=ActionKind.ABSTAIN,
            reason_code=reason,
            backend_id=backend_id,
            guard_passed=guard_passed,
            progressed=None,
            provider_error=provider_error,
            telemetry=telemetry,
        )


class DeterministicActionExecutor:
    """Small injected executor for the core transition surface."""

    def __init__(self, controller: Controller) -> None:
        self.controller = controller

    def execute(
        self,
        state: ControllerState,
        decision: ControllerDecision,
        progressed: Optional[bool] = True,
    ) -> ControllerState:
        return self.controller.transition(state, decision, progressed=progressed)
