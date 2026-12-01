"""Single I5 run orchestration: canonical artifacts first, optional mirror second."""
import hashlib
import json
from dataclasses import replace
from pathlib import Path

from .experiment import ConfigurationError, ExecutionMode, RunAlreadyExistsError, RunLifecycleStatus, build_source_identity
from .runner import InfrastructureSample, RuntimeFactory, SampleStatus
from .runner_config import EffectiveRuntimeConfig, FROZEN_I4_MANIFEST, canonical
from .tracking import (
    ExperimentEvent, LocalArtifactObserver, LocalFirstObserver, MLflowObserver,
    NullObserver, TrackingRun,
)


def load_frozen_manifest(index_root: Path):
    """Read/hash only. Certified bytes cannot drift, including matrix and records."""
    root = Path(index_root).resolve(strict=True)
    data = (root / "manifest.json").read_bytes()
    manifest_hash = hashlib.sha256(data).hexdigest()
    if manifest_hash != FROZEN_I4_MANIFEST:
        raise ConfigurationError("index manifest drift")
    manifest = json.loads(data)
    for name in ("index.faiss", "embeddings.npy", "records.json"):
        path = (root / name).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ConfigurationError("index artifact path escapes frozen root")
        with path.open("rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
        if actual != manifest["artifact_hashes"][name]:
            raise ConfigurationError("frozen index artifact drift")
    return manifest, manifest_hash


class ExperimentRunner:
    """Creates new run identities only; no resume or evaluator dependency."""
    def __init__(self, workspace: Path, *, config, benchmark, index_root: Path,
                 dependencies, mirror_factory=None, prediction_adapter=None):
        self.workspace = Path(workspace).resolve(strict=True)
        expected_artifacts = (self.workspace / "experiments").resolve()
        if config.runner is None:
            raise ConfigurationError("runner settings required")
        configured_path = Path(config.runner.artifact_root)
        if not configured_path.is_absolute():
            configured_path = self.workspace / configured_path
        if configured_path.resolve() != expected_artifacts:
            raise ConfigurationError("canonical artifact root must resolve to workspace/experiments")
        self.source = build_source_identity(self.workspace, include_paths=(
            "dv_ogec_rag", "scripts", "requirements.txt", "requirements-tracking.txt"))
        manifest, manifest_hash = load_frozen_manifest(index_root)
        self.index_root = Path(index_root).resolve(strict=True)
        self.effective = EffectiveRuntimeConfig.resolve(config, index_manifest=manifest,
            index_manifest_hash=manifest_hash, benchmark=benchmark, source=self.source)
        self.dependencies, self.benchmark = dependencies, benchmark
        if prediction_adapter is not None:
            from .benchmark_prediction import BenchmarkPredictionAdapter
            if (type(prediction_adapter) is not BenchmarkPredictionAdapter
                    or prediction_adapter.pinned["release_manifest_sha256"] != benchmark.manifest_sha256
                    or prediction_adapter.pinned["runtime_manifest_sha256"] != benchmark.runtime_manifest_sha256
                    or benchmark.review_release != "rc0.2.0"
                    or prediction_adapter.root != benchmark.manifest_path.resolve().parent):
                raise ConfigurationError("prediction adapter/benchmark identity mismatch")
        self.prediction_adapter = prediction_adapter
        self.local = LocalArtifactObserver(self.workspace)
        if config.runner.observer_mode == "local_mlflow":
            mirror = (mirror_factory(self.local) if mirror_factory is not None else
                      MLflowObserver(self.local, tracking_uri=config.runner.mlflow_tracking_uri))
        else:
            if mirror_factory is not None:
                raise ConfigurationError("mirror injected but disabled by config")
            mirror = NullObserver()
        self.observer = LocalFirstObserver(self.local, mirror)

    def execute(self, run_id: str, samples: tuple[InfrastructureSample, ...]):
        from .sufficiency_outcome import SufficiencyTaskInput, SufficiencyTaskStatus
        from .dev_execution import DevSample, recovery_dev_inputs, experiment_status
        live = self.effective.config.execution_mode is ExecutionMode.SCIENTIFIC_DEV
        allowed = {DevSample} if live else {InfrastructureSample, SufficiencyTaskInput}
        if type(samples) is not tuple or not samples or any(type(s) not in allowed for s in samples):
            raise ConfigurationError("explicit nonempty synthetic sample tuple required")
        if live:
            from .benchmark_koa import KOABenchmarkAdapter
            from .dev_execution import require_live_authorization
            require_live_authorization(self.effective.config)
            if self.prediction_adapter is None:
                raise ConfigurationError("DEV requires benchmark-owned prediction validation")
            adapter = KOABenchmarkAdapter.connect()
            identity = adapter.connection.identity
            if (identity.manifest_sha256 != self.benchmark.manifest_sha256
                    or identity.runtime_manifest_sha256 != self.benchmark.runtime_manifest_sha256):
                raise ConfigurationError("DEV benchmark drift")
            expected = recovery_dev_inputs(adapter)
            if samples != expected or len(samples) != 16:
                raise ConfigurationError("EXP-0 requires the exact complete 16-case DEV Recovery assignment")
        if len({sample.sample_id for sample in samples}) != len(samples):
            raise ConfigurationError("duplicate sample IDs")
        # Reusing an existing run is forbidden independently of today's source.
        # Check before any construction/dispatch; the store still checks atomically
        # when preparing a new run, including concurrent-create races.
        if self.local.run_directory(run_id).exists():
            raise RunAlreadyExistsError(run_id)
        current_source = build_source_identity(self.workspace, include_paths=(
            "dv_ogec_rag", "scripts", "requirements.txt", "requirements-tracking.txt"))
        if current_source.source_hash != self.source.source_hash:
            raise ConfigurationError("source changed after configuration resolution")
        load_frozen_manifest(self.index_root)
        # Build before publishing a run; rejects DEV/TEST and wrong dependencies.
        runtimes = tuple(RuntimeFactory.build(self.effective, self.dependencies) for _ in samples)
        run = TrackingRun(run_id, self.effective.config, self.source, self.benchmark,
                          canonical(self.effective.to_dict()))
        self.observer.start(run)
        results = []
        try:
            for sequence, (sample, runtime) in enumerate(zip(samples, runtimes)):
                result = (runtime.run_evidence_sufficiency(sample) if type(sample) is SufficiencyTaskInput
                          else runtime.run_recovery(sample))
                result = replace(result, trajectory_json=canonical({
                    **json.loads(result.trajectory_json), "run_id": run_id}))
                results.append(result)
                usage = json.loads(result.resource_usage_json)
                diagnostics = {"initial_retrieval_calls": usage["initial_retrieval_calls"],
                    "corrective_retrieval_calls": usage["corrective_retrieval_calls"],
                    "model_calls": usage["model_calls"], "total_latency": usage["total_wall_seconds"],
                    "answered": int(result.status is SampleStatus.COMPLETED_ANSWER),
                    "abstained": int(result.status is SampleStatus.COMPLETED_ABSTAIN),
                    "unsupported_task": int(result.status is SufficiencyTaskStatus.UNSUPPORTED_TASK),
                    "failed": int(result.status.value.startswith("FAILED"))}
                for role, count in usage["calls"].items():
                    diagnostics[role + "_calls"] = count
                for role, elapsed in usage["latency_seconds"].items():
                    diagnostics[role + "_latency"] = elapsed
                for token_kind in ("input_tokens", "output_tokens", "estimated_input_tokens", "estimated_output_tokens"):
                    observed = [item[token_kind] for item in usage["token_usage"] if item[token_kind] is not None]
                    if observed:
                        diagnostics[token_kind] = sum(observed)
                self.observer.record(run_id, ExperimentEvent.create(sequence, "runner.sample_completed", {
                    "sample_id": sample.sample_id, "sample_status": result.status.value,
                    "trajectory_content_hash": json.loads(result.trajectory_json)["trajectory_content_hash"],
                    "diagnostics": diagnostics}, experiment_status=experiment_status(self.effective.config)))
                # Crash-safe per-sample payload; final JSONL is a canonical aggregate.
                self.local.store.write_json(run_id, f"samples/{sequence:08d}.json", {
                    "trajectory": json.loads(result.trajectory_json), "internal_output": result.internal_output(),
                    "resource_usage": usage})
            self.local.results(run_id, tuple(results))
            if self.prediction_adapter is not None:
                records = []
                for sample, result in zip(samples, results):
                    if result.status.value.startswith("FAILED") or result.status is SufficiencyTaskStatus.UNSUPPORTED_TASK:
                        continue
                    try:
                        if type(sample) is SufficiencyTaskInput:
                            record = self.prediction_adapter.serialize_sufficiency(result.outcome, binding=sample.binding)
                        else:
                            record = self.prediction_adapter.serialize_recovery(result.prediction,
                                case_id=sample.sample_id, method_variant=self.effective.variant.variant_id)
                        records.append(record)
                    except (ValueError, TypeError):
                        self.local.store.write_json(run_id, "prediction_validation_failure.json", {
                            "sample_id": sample.sample_id, "status": "FAILED_CONTRACT",
                            "diagnostic_code": "BENCHMARK_PREDICTION_CONTRACT_REJECTED"})
                        raise
                self.local.validated_predictions(run_id, self.prediction_adapter, tuple(records))
            self.local.store.write_json(run_id, "tracking_delivery.json", {
                "stage": "BEFORE_FINALIZATION", "delivery_errors": self.observer.delivery_errors})
            status = (RunLifecycleStatus.FAILED if any(r.status.value.startswith("FAILED") for r in results)
                      else RunLifecycleStatus.COMPLETED)
            self.observer.finish(run_id, status)
        except Exception:
            if self.local.store.load(run_id).status is RunLifecycleStatus.RUNNING:
                self.local.store.fail(run_id, "infrastructure_or_artifact_failure")
            raise
        # Transport acknowledgment is outside the immutable scientific bundle.
        receipt_dir = (self.workspace / "experiments/tracking_delivery").resolve()
        if not receipt_dir.is_relative_to(self.workspace):
            raise ConfigurationError("tracking receipt path escapes workspace")
        receipt_dir.mkdir(parents=True, exist_ok=True)
        with (receipt_dir / f"{run_id}.json").open("x", encoding="utf-8") as handle:
            handle.write(canonical({"run_id": run_id, "experiment_status": experiment_status(self.effective.config),
                                    "delivery_errors": self.observer.delivery_errors}))
        return tuple(results)
