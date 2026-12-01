"""rc0.2.0 connection using hash-pinned benchmark-owned schemas and validator."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Mapping, Optional

from . import benchmark_koa as b

IDENTITY_FILE = Path(__file__).resolve().parents[1] / 'benchmarks/releases.json'
ATTESTED_MODE = 'koa.rc02.owner-attested-inference.v1'
# Trust is inherited from the already researcher-approved owner release, not
# from a digest or an ownership claim supplied by a caller/receipt. A new
# release needs a new reviewed source identity. This is not a digital signature.
OWNER_RELEASE_SHA256 = 'eda0e26c1832f41150b37da7780076f9ea04f55927765faaee3b4a2047e5985b'
ATTESTED_RUNTIME_FILES = (
    'RUNTIME_EXPOSURE_CONTRACT.json', 'data/splits/dev.json',
    'data/sufficiency/dev_pairs.jsonl', 'data/recovery/dev_cases.jsonl',
    'data/knowledge/evidence_units.jsonl', 'data/knowledge/semantic_intents.jsonl',
    'data/knowledge/sources.jsonl',
    'schemas/runtime_evidence_unit.schema.json', 'schemas/runtime_recovery_input.schema.json',
    'schemas/runtime_semantic_intent.schema.json', 'schemas/runtime_source.schema.json',
    'schemas/runtime_split.schema.json', 'schemas/runtime_sufficiency_input.schema.json',
)


def _require(condition, message):
    if not condition:
        raise b.BenchmarkValidationError(message)


def _verified(root, relative, expected):
    raw = b._read_root_file(root, relative)
    _require(b._sha256(raw) == expected, f'Hash mismatch: {relative}')
    return raw


def run_deep_validation(root: Path, release: Mapping, environment: Mapping):
    """Run only the released inference validator; never import evaluator code."""
    inv_raw = _verified(root, 'VALIDATION_INVENTORY.json', release['inventory_sha256']['validation'])
    inv = b._json_object(inv_raw, 'VALIDATION_INVENTORY.json')['asset_sha256']
    relative = 'validation/validate_koa_runtime_release.py'
    validator = _verified(root, relative, inv['validate_koa_runtime_release.py'])
    python = Path(environment.get('KOA_VALIDATION_PYTHON', sys.executable))
    _require(python.is_absolute() and python.is_file(), 'KOA_VALIDATION_PYTHON must be an explicit existing Python executable')
    # Code is loaded from a verified byte string via stdin; -B prevents any
    # __pycache__ mutations in the immutable benchmark. -I ignores PYTHONPATH.
    bootstrap = (
        "import json,sys; from pathlib import Path; "
        "scope={'__name__':'koa_owned_runtime_validation'}; "
        "exec(compile(sys.stdin.read(),'<hash-pinned-benchmark-validator>','exec'),scope); "
        "print(json.dumps(scope['validate_runtime'](Path(sys.argv[1]),sys.argv[2])))"
    )
    try:
        process = subprocess.run([str(python), '-I', '-B', '-c', bootstrap,
                                  str(root / 'runtime'), release['runtime_manifest_sha256']],
                                 input=validator.decode('utf-8'), text=True, encoding='utf-8',
                                 capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise b.BenchmarkValidationError('Benchmark-owned deep validator could not run') from exc
    _require(process.returncode == 0, 'Runtime contract NOT READY: ' + process.stderr[-1800:])
    try:
        result = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise b.BenchmarkValidationError('Malformed deep validation receipt') from exc
    _require(result.get('status') == 'PASS', 'Runtime deep validation did not PASS')
    _require(result.get('runtime_manifest_sha256') == release['runtime_manifest_sha256'], 'Deep receipt identity mismatch')
    for key in ('schema_validation', 'exposure_validation', 'reference_validation', 'hash_validation', 'test_isolation'):
        _require(result.get(key) == 'PASS', f'Deep validation failed: {key}')
    _require(result.get('reviewer_gold_read') is False and result.get('scoring_run') is False, 'Unsafe deep validation receipt')
    return result


def connect_rc02(root: Path, environment: Optional[Mapping[str, str]] = None):
    env = os.environ if environment is None else environment
    mode = env.get('KOA_RC02_ADMISSION_MODE', 'RELEASED_DEEP_VALIDATION')
    if mode == ATTESTED_MODE:
        return connect_rc02_attested(root)
    _require(mode == 'RELEASED_DEEP_VALIDATION', 'Unsupported rc0.2.0 admission mode')
    pinned = json.loads(IDENTITY_FILE.read_text(encoding='utf-8'))['rc0.2.0']
    raw = _verified(root, 'REVIEW_RELEASE_MANIFEST.json', pinned['release_manifest_sha256'])
    release = b._json_object(raw, 'REVIEW_RELEASE_MANIFEST.json')
    _require(release['review_release_version'] == 'rc0.2.0' and release['benchmark_name'] == b.BENCHMARK_NAME, 'Wrong benchmark identity')
    _require(release['runtime_contract_status'] == 'BENCHMARK_RUNTIME_CONTRACT_READY', 'Release runtime contract is not ready')
    _require(release['predecessor']['release_manifest_sha256'] == pinned['predecessor_release_manifest_sha256'], 'Predecessor identity lost')
    runtime_raw = _verified(root, 'runtime/BENCHMARK_MANIFEST.json', release['runtime_manifest_sha256'])
    runtime = b._json_object(runtime_raw, 'runtime manifest')
    inventory_raw = _verified(root, 'RUNTIME_INVENTORY.json', release['inventory_sha256']['runtime'])
    inventory = b._json_object(inventory_raw, 'runtime inventory')['asset_sha256']
    expected = {**runtime['asset_sha256'], 'BENCHMARK_MANIFEST.json': release['runtime_manifest_sha256']}
    _require(inventory == expected, 'Runtime inventory/manifest disagreement')
    _require(release['exposure_contract_sha256'] == inventory['RUNTIME_EXPOSURE_CONTRACT.json'], 'Exposure contract binding mismatch')
    # Validate allowed runtime paths before passing the root to external code.
    for relative in inventory:
        b._contained_file(root / 'runtime', relative)
    result = run_deep_validation(root, release, env)
    descriptors = {}
    for relative, digest in inventory.items():
        path = b._contained_file(root / 'runtime', relative)
        descriptors[relative] = b.ContractFile(relative, digest, path.stat().st_size)
    assignment = b._json_object(_verified(root, 'runtime/data/splits/dev.json', inventory['data/splits/dev.json']), 'DEV split')
    instances = assignment['evaluation_instances']
    dev = b.DevAssignment('dev', 'split_v0.1.0', 'FROZEN_ASSIGNMENTS_PRESERVED_BY_RC02',
                          b._unique_text_ids(instances['evidence_sufficiency'], 'DEV pairs'),
                          b._unique_text_ids(instances['recovery_evidence_gating'], 'DEV cases'))
    evaluator_inv = b._json_object(_verified(root, 'EVALUATOR_INVENTORY.json', release['inventory_sha256']['evaluator']), 'evaluator inventory')['asset_sha256']
    # Fixed output contracts only. No labels, evaluator records or full schemas
    # of scientific records are deserialized into method runtime.
    prediction_descriptors = {}
    for relative in ('schemas/evidence_sufficiency_prediction.schema.json', 'schemas/recovery_prediction.schema.json'):
        content = _verified(root, 'evaluator/' + relative, evaluator_inv[relative])
        prediction_descriptors[relative] = b.ContractFile('evaluator/' + relative, evaluator_inv[relative], len(content))
    contracts = []
    for task_id, relative in b._TASK_FILES.items():
        content = _verified(root, 'evaluator/' + relative, evaluator_inv[relative])
        contracts.append(b._parse_task_contract(content, expected_task_id=task_id,
                                              runtime_version='v0.1.0_normalized', schemas=prediction_descriptors))
    evaluator_path = 'evaluator/evaluation/evaluate.py'
    evaluator_bytes = _verified(root, evaluator_path, release['evaluator_sha256'])
    identity = b.BenchmarkIdentity(b.BENCHMARK_NAME, 'rc0.2.0', root / 'runtime',
                                   root / 'REVIEW_RELEASE_MANIFEST.json', b._sha256(raw),
                                   b._sha256(runtime_raw), b._sha256(inventory_raw))
    assets = tuple(b.SharedAsset(Path(relative).stem, relative, descriptors[relative].sha256,
                                 descriptors[relative].size_bytes, result['counts'][relative]['count'])
                   for relative in ('data/knowledge/evidence_units.jsonl', 'data/knowledge/semantic_intents.jsonl', 'data/knowledge/sources.jsonl'))
    return b.BenchmarkConnection(identity, tuple(contracts),
        tuple(descriptors[r] for r in sorted(descriptors) if r.startswith('schemas/')),
        dev, tuple(descriptors[r] for r in b._DEV_INPUT_FILES), assets,
        b.ContractFile(evaluator_path, release['evaluator_sha256'], len(evaluator_bytes)),
        True, False, False, release['status'], True, True, result)


def connect_rc02_attested(root: Path):
    """Admit only the pinned owner's immutable release and its safe DEV subset.

    The owner validated the entire published snapshot. We authenticate that
    statement through the existing researcher-pinned release -> validation
    inventory -> receipt chain, then rehash EVERY inference-consumed asset.
    This does not attest the current protected TEST filesystem. No TEST path is
    opened or stat'ed, no owner validator/scorer executes, and no mutable/TTL
    attestation or caller-supplied replacement trust anchor is supported.
    """
    root = Path(root)
    try:
        pinned = json.loads(IDENTITY_FILE.read_text(encoding='utf-8'))['rc0.2.0']
        _require(pinned['status'] == 'RESEARCHER_AUTHORIZED_SUCCESSOR'
                 and pinned['release_manifest_sha256'] == OWNER_RELEASE_SHA256,
                 'Owner release trust anchor required')
        release_raw = _verified(root, 'REVIEW_RELEASE_MANIFEST.json', OWNER_RELEASE_SHA256)
        release = b._json_object(release_raw, 'owner release manifest')
        _require(release['review_release_version'] == 'rc0.2.0'
                 and release['benchmark_name'] == b.BENCHMARK_NAME
                 and release['runtime_contract_status'] == 'BENCHMARK_RUNTIME_CONTRACT_READY'
                 and release['runtime_manifest_sha256'] == pinned['runtime_manifest_sha256']
                 and release['predecessor']['release_manifest_sha256'] == pinned['predecessor_release_manifest_sha256'],
                 'Owner release/runtime identity mismatch')
        runtime_raw = _verified(root, 'runtime/BENCHMARK_MANIFEST.json', release['runtime_manifest_sha256'])
        runtime = b._json_object(runtime_raw, 'runtime manifest')
        inventory_raw = _verified(root, 'RUNTIME_INVENTORY.json', release['inventory_sha256']['runtime'])
        inventory = b._json_object(inventory_raw, 'runtime inventory')['asset_sha256']
        _require(inventory == {**runtime['asset_sha256'], 'BENCHMARK_MANIFEST.json': release['runtime_manifest_sha256']}
                 and release['exposure_contract_sha256'] == inventory['RUNTIME_EXPOSURE_CONTRACT.json'],
                 'Attested runtime inventory/exposure binding mismatch')
        validation_raw = _verified(root, 'VALIDATION_INVENTORY.json', release['inventory_sha256']['validation'])
        validation = b._json_object(validation_raw, 'validation inventory')['asset_sha256']
        receipt_raw = _verified(root, 'validation/RUNTIME_VALIDATION.json', validation['RUNTIME_VALIDATION.json'])
        receipt = b._json_object(receipt_raw, 'owner validation attestation')
        fields = {'counts', 'evidence_path_runtime_count', 'status', 'runtime_manifest_sha256',
                  'schema_validation', 'exposure_validation', 'reference_validation',
                  'hash_validation', 'test_isolation', 'reviewer_gold_read', 'scoring_run'}
        _require(set(receipt) == fields, 'Unsupported owner attestation/validity contract')
        _require(receipt['runtime_manifest_sha256'] == release['runtime_manifest_sha256'], 'Stale owner attestation')
        _require(all(receipt[k] == 'PASS' for k in ('status', 'schema_validation', 'exposure_validation',
                 'reference_validation', 'hash_validation', 'test_isolation'))
                 and receipt['reviewer_gold_read'] is False and receipt['scoring_run'] is False
                 and receipt['evidence_path_runtime_count'] == 0, 'Unsafe or unsuccessful owner attestation')
        descriptors = {}
        for relative in ATTESTED_RUNTIME_FILES:
            content = _verified(root, 'runtime/' + relative, inventory[relative])
            descriptors[relative] = b.ContractFile(relative, inventory[relative], len(content))
            if relative.startswith('data/') and relative != 'data/splits/dev.json':
                count = receipt['counts'][relative]
                _require(set(count) == {'count', 'valid', 'invalid'} and all(type(count[k]) is int for k in count)
                         and count['count'] >= 0 and count['valid'] == count['count'] and count['invalid'] == 0,
                         'Invalid owner attestation counts')
        assignment = b._json_object(_verified(root, 'runtime/data/splits/dev.json', inventory['data/splits/dev.json']), 'DEV split')
        instances = assignment['evaluation_instances']
        dev = b.DevAssignment('dev', 'split_v0.1.0', 'FROZEN_ASSIGNMENTS_PRESERVED_BY_RC02',
            b._unique_text_ids(instances['evidence_sufficiency'], 'DEV pairs'),
            b._unique_text_ids(instances['recovery_evidence_gating'], 'DEV cases'))
        evaluator_raw = _verified(root, 'EVALUATOR_INVENTORY.json', release['inventory_sha256']['evaluator'])
        evaluator = b._json_object(evaluator_raw, 'evaluator inventory')['asset_sha256']
        schemas = {}
        for relative in ('schemas/evidence_sufficiency_prediction.schema.json', 'schemas/recovery_prediction.schema.json'):
            content = _verified(root, 'evaluator/' + relative, evaluator[relative])
            schemas[relative] = b.ContractFile('evaluator/' + relative, evaluator[relative], len(content))
        contracts = []
        for task, relative in b._TASK_FILES.items():
            content = _verified(root, 'evaluator/' + relative, evaluator[relative])
            contracts.append(b._parse_task_contract(content, expected_task_id=task,
                runtime_version='v0.1.0_normalized', schemas=schemas))
        # Preserve the old evaluator CODE identity check; never execute/import it
        # or traverse evaluator data, labels or split assignments.
        evaluator_path = 'evaluator/evaluation/evaluate.py'
        evaluator_bytes = _verified(root, evaluator_path, release['evaluator_sha256'])
        identity = b.BenchmarkIdentity(b.BENCHMARK_NAME, 'rc0.2.0', root / 'runtime',
            root / 'REVIEW_RELEASE_MANIFEST.json', b._sha256(release_raw),
            b._sha256(runtime_raw), b._sha256(inventory_raw))
        assets = tuple(b.SharedAsset(Path(relative).stem, relative, descriptors[relative].sha256,
            descriptors[relative].size_bytes, receipt['counts'][relative]['count'])
            for relative in ('data/knowledge/evidence_units.jsonl', 'data/knowledge/semantic_intents.jsonl', 'data/knowledge/sources.jsonl'))
        result = {**receipt, 'attestation_admission': {'contract_version': ATTESTED_MODE,
            'trust_basis': 'RESEARCHER_PINNED_BENCHMARK_OWNER_RELEASE',
            'release_manifest_sha256': OWNER_RELEASE_SHA256,
            'owner_attestation_sha256': validation['RUNTIME_VALIDATION.json'],
            'validity': 'IMMUTABLE_RELEASE_SNAPSHOT_WITH_CURRENT_INFERENCE_ASSET_HASHES',
            'current_TEST_filesystem_verified': False, 'owner_signature_claimed': False,
            'verified_runtime_assets': {name: d.sha256 for name, d in descriptors.items()}}}
        connection = b.BenchmarkConnection(identity, tuple(contracts),
            tuple(descriptors[r] for r in sorted(descriptors) if r.startswith('schemas/')),
            dev, tuple(descriptors[r] for r in b._DEV_INPUT_FILES), assets,
            b.ContractFile(evaluator_path, release['evaluator_sha256'], len(evaluator_bytes)),
            False, False, release['public_release'], release['status'], True, True, result)
        # Native DEV projection/membership guards run before connection admission.
        b.KOABenchmarkAdapter(connection).load_dev_inputs()
        return connection
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, b.BenchmarkValidationError):
            raise
        raise b.BenchmarkValidationError('Invalid owner attestation contract') from exc
