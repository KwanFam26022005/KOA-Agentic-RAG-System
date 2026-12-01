"""Prospectively approved qualification v2 admission; scientific logic unchanged.

This boundary never edits a v1 result, repairs a model observation, reads gold,
or calls a provider. All v2 proof is pinned and validated before admission.
"""
import hashlib
import json
from pathlib import Path

from .experiment import ConfigurationError

RETRIEVAL_MAPPING_SCHEMA = "medcpt.unchanged-contract-impact-mapping.v2"
CORRECTNESS_RETRIEVAL_MAPPING_SCHEMA = "medcpt.correctness-retrieval-mapping.v1"
RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v1"
ATTESTED_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v2"
ORACLE_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v3"
EQ012_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v4"
COVERAGE_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v5"
IDENTIFIER_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v6"
STAGED_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v7"
DUAL_BLOCKER_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v8"
COMMON_CHAIN_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v9"
B1_REMEDIATION_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v10"
OPERATION_CORRELATION_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v11"
ABSENCE_GRAMMAR_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v12"
SCOPE_SUPPORT_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v13"
CAUSAL_SCOPE_RETRIEVAL_EQUIVALENCE_SCHEMA = "medcpt.retrieval-equivalence.v14"
CAUSAL_SCOPE_SOURCE = "915d9f649e819e2da206be01750a78d60158cf2d52272e3e3088556f1b1385d1"
CAUSAL_SCOPE_BASELINE_PROOF_SHA256 = "e141ee672ddf2e2cd11ac65cd70154260fa1341af2740e9dd54dd4692366cfa2"
CAUSAL_SCOPE_AFTER_PINS = {
    "dv_ogec_rag/scoped_pairs.py": "9a4a5a9b1f06c610250d4af7636c748e8f52a72ca9fd08099bf92e3aadfd9ad6",
    "dv_ogec_rag/staged_post.py": "8790918dabd569613ef513b42d36d0cc241b448e35cc74fef6b0345f1ee85e16"}
SCOPE_SUPPORT_SOURCE = "d8eb04029ff2070348decb9ded250fa8ba4477e909adf4c1e5907039838481d2"
SCOPE_SUPPORT_BASELINE_PROOF_SHA256 = '0ec5e1a0ccf4d7d074028f2bd75acf1a542b9eeb422d2f20d6b7561723d1710c'
SCOPE_SUPPORT_AFTER_PINS = {'dv_ogec_rag/scoped_pairs.py': 'c048d0b11b303d5afa949dda28c89bc8ec282714c98fa4ad5d901b9dff0751db', 'dv_ogec_rag/staged_post.py': '1908a2d275b7335804ffb3c2496aecabba4a3c1d0b04725c24129686b71b6cf4'}
ABSENCE_GRAMMAR_SOURCE = "34b8d8b755e382417a6cc8729c2a8ebb915f78677a61e194f520bd5811ddae50"
ABSENCE_GRAMMAR_BASELINE_PROOF_SHA256 = "ec78aa8b4de6ab77e479545b8205e438bef632cd15b914f61c36f4207bc75bdf"
ABSENCE_GRAMMAR_AFTER_PINS = {"dv_ogec_rag/generic_qualification_v2.py": "28009bfcf9477bdb5bb724cb7215f22477b06450aaca24881ce71ded1f57ed77"}
OPERATION_CORRELATION_SOURCE = "14d81eb8a6e835569dd5f05f2f276f8342fbfd6e6686acc2c4c045f365e798c5"
OPERATION_CORRELATION_BASELINE_PROOF_SHA256 = "edbf34b97719f032423bc3a41af349a83e6399adb1df21949530c72d805b9dde"
OPERATION_CORRELATION_AFTER_PINS = {"dv_ogec_rag/provider_reproducibility.py": "4c9711d7a42b82aef0605aa5d7c467cd79e93e8f22fffcaf2c5f72c535696207"}
B1_REMEDIATION_SOURCE = "9d942d4db5354f71dedb7c42ac91d0494a7cc96e8e9e71ef8edbfcf7dfd81f4d"
B1_REMEDIATION_BASELINE_PROOF_SHA256 = "eb04b7f1f4fdf51dc6c3d034bf43609ea78d9e55a3e53e8e8ccc8037f459add5"
B1_REMEDIATION_AFTER_PINS = {
    "dv_ogec_rag/generic_qualification_v2.py": "6bb7ef5c33fe372bd5270dddaa8fe0a093e28d296b85ee05903dbbaf526866be",
    "dv_ogec_rag/provider_reproducibility.py": "9403f516d91805ff4d4973408134653fcdb81f07669c9e4d8861b0605e1720b3"}
COMMON_CHAIN_SOURCE = "dca37632d0de06ca583d2536008b0d05ce4b22703feff76e4dc46c90b8963d4e"
COMMON_CHAIN_BASELINE_PROOF_SHA256 = "0985e07bcd6fe36f2a000c785ae5bc2fc8b763942a72667add9faae89c42ebbe"
COMMON_CHAIN_AFTER_PINS = {
    "dv_ogec_rag/nonclinical_qualification.py": "08f21dad59b86187315bda4600ec7dbf17da1fa10ff82274353acbc962cfac3e"}
DUAL_BLOCKER_SOURCE = "70a6b55ce414d7478461e22ee291a93ee3e935c4c7c7b16c14e0ac423515f93a"
DUAL_BLOCKER_BASELINE_PROOF_SHA256 = "7ba32acc65dee41f327d403f498e7492ec4fb46ca345290bab6a8ef11b47ffb5"
# Exact reviewed telemetry-reader and diagnosis-instruction delta only.
# The admission reader remains the established separately reviewed exception.
DUAL_BLOCKER_AFTER_PINS = {'dv_ogec_rag/qualification_contract_v2.py': 'df40391cb96e94ab3e3d05146dc12b021cfa5e59d7e8118776984958cc4e20e4', 'dv_ogec_rag/staged_post.py': '3de5bc94104d53c37efcb13c5b75e5fd557226e4be740d6a047d33f31dcc1ef1'}
STAGED_REVIEW_SOURCE = "2e2d0b5bcf96b5f407cba8c5d07711ec49c8a1a54344590705ba0df7105eea10"
STAGED_BASELINE_PINS = {
    "baseline_proof_pin": "798d86773aafa1121e6b414d412204f8a6199fd2c0bb7906bd4422d547d9e028",
    "baseline_freeze_pin": "ccd3cabe7cfac35c40e0727715eed0959ca54d2c3dd3bf535f1caabbea7a755f",
    "baseline_native_verification_pin": "f64157931c299275f16c28508c6a0bc5407b216c9f8aef4ca1826c6980a385d6",
    "design_authority_pin": "38cfd8c3818fd201c77abe2adec5758a1bf71e4f5d5c72b1ffa303627956a1fe",
}
# Filled only after reviewed implementation is stable, before source lock.
# Per-file pins deliberately exclude this admission-only reader (no self hash).
STAGED_REVIEW_AFTER_PINS = {
    "dv_ogec_rag/answer_correctness.py": "8a350259670d829216cff7c4869c9d1405aa63c9ca8f51f11ebd02f90656250d",
    "dv_ogec_rag/llm.py": "b95809a8173812856c7dc74111fd220234549231f336fbc49134b53748fee2c9",
    "dv_ogec_rag/offline_readiness.py": "24e94032763f987694d7a9579593b09be0fd15dece8d154dc29f19ec71484fd8",
    "dv_ogec_rag/post_decision.py": "a081fdff58a353dc4fc22655205c42b724a3ec83ec34dc33d24cf8208037715a",
    "dv_ogec_rag/post_qualification.py": "0d0c932998f094f175d5075ee36bec5ea38ab9d8bf05e08ebfdedc6ada7ea3df",
    "dv_ogec_rag/qualification_contract_v2.py": "ec75a5dff3d4052399b755605936535d75de5aa93e453888219db8ab0995cf74",
    "dv_ogec_rag/real_construction.py": "2a8100c5c0f3646ae4d51402016ae9b24360b6294953c4f7b8cf5e3c11c54c59",
    "dv_ogec_rag/runner.py": "5d259cec1074b5b54e62fd1065d3c84f60d71684df6d689c9c2832e4166dd80a",
    "dv_ogec_rag/runtime_contracts.py": "13332a99e592c0531fb5bd03502fcc046acdf020e11359d694fcfd9a70347e7c",
    "dv_ogec_rag/staged_post.py": "c17a12314728a3fd78473672522667c9d0499d2f863d173d9b07b77e2ea39644"
}
IDENTIFIER_REVIEW_SOURCE = "dfc3e19591b8b0fe8db2481008e5ebe2dc7faf11999007c122a0bad9579dc8a1"
IDENTIFIER_REVIEW_PINS = {
    "baseline_source_pin": "a370225f0122902c5bfe760f983c94a38e7181cc8189ee07b13156d90f00b52d",
    "before_instruction_file_pin": "410660edc089fe5562f3d9253a40e4e6208f9fb99a114c22552e9ce03f8e7652",
    "after_instruction_file_pin": "da574a976957a436da049546fadd71a6dc012a31b3994bc6b9a370de4c008c1c",
    "instruction_diff_pin": "62301764de94a372a17dd4efa9d1ef6fea70e8b9e96674d492bae7af16484024",
}
# Prospective coverage/support clarification only; never attests POST behavior.
COVERAGE_REVIEW_SOURCE = "c655d9197bda6d8db0b33057a704fdb60c80d3dbd768e6482b70c58f5f9be828"
COVERAGE_REVIEW_PINS = {
    "baseline_source_pin": "a118a15a363899ed49aad9fb4ed515eb55b1d8ff322bd1c694415a198258d534",
    "before_instruction_file_pin": "c4cdcb330c167eb858ac5bdd37369cb5b3a8d69f345c86364a03738c2592e14c",
    "after_instruction_file_pin": "410660edc089fe5562f3d9253a40e4e6208f9fb99a114c22552e9ce03f8e7652",
    "instruction_diff_pin": "3bf1601fd160942d3226468881076b4f4737831d3ca02ad7b041805a082e36b6",
}
# Exact, reviewed EQ012 instruction delta; this profile conveys retrieval scope
# only. POST behavior still requires prospective provider qualification.
EQ012_REVIEW_SOURCE_BEFORE = "57b731eb6a0720565895be4739584e414a8ed58c58142c7015aa70069ea7893e"
EQ012_REVIEW_SOURCE_AFTER = "b3c3560f7f36d79a28b1cd3792e20b671969699dc4428918365b311e657c5ab1"
EQ012_REVIEW_PINS = {
    "before_source_pin": "992f1629a170dfb37006fca377bbdfb64da452d7bf45dc642a1c1189f7e11626",
    "after_source_pin": "c290d749af9700a832e25df6df4d8d2d2f5a758687e632e73edc83afdba7f688",
    "before_instruction_file_pin": "f0fe8760e385bd439af3938b34ca02821a60969e0ea48cedfe384803df4d2cc7",
    "after_instruction_file_pin": "c4cdcb330c167eb858ac5bdd37369cb5b3a8d69f345c86364a03738c2592e14c",
    "instruction_diff_pin": "9b3e1cab68b74cff5722d1aeaae266476dc8a0b40456b28f6a482c0a97ddfacd",
}
ORACLE_QUALIFICATION_READER_SHA256 = "cecd5e464638f540c6678ca00bb50f536b6b3c1db89115d27d92157b0b4d9b19"
# The separately versioned profile permits only this reviewed connector edit,
# not arbitrary changes in inference, retrieval, source eligibility or models.
ATTESTED_CONNECTOR_SHA256 = "5636e827244f83e9a08c8a32abe153e5b3f0313a4ff3042966bc7c3e1938f904"
# This is a reviewed retrieval-only bridge between two authentic snapshots,
# not a general assertion that arbitrary downstream changes are harmless.
RETRIEVAL_REVIEW_SOURCE = "02ab9a82f7c4e97243d0a9d1ce3258c15316bae86a474d413f99cfe542a6d98b"
RETRIEVAL_REVIEW_FREEZE = "01aadd9b3cfbe53b0fa89492017e476dff9d7f3a4289fe6801ea98921394f4ca"
RETRIEVAL_HISTORICAL_SOURCE = "56e0f4cf94d76d70c051616aed07dcfaf16b0c039e22248d8638e825c26394f9"


def validate_correctness_retrieval_mapping_identity(receipt, *, expected_source, contracts):
    """A new receipt namespace, never a relabelled historical qualification.

    Identity compatibility alone does not establish retrieval equivalence or
    current POST qualification. Both remain mandatory artifact dependencies.
    """
    from .runtime_contracts import FrozenRuntimeContract, QUERY_256_E1_VERSION
    from .post_qualification import correctness_runtime_binding
    from .qualification_contract_v2 import _sha, validate_pin
    from .runner_config import current_retrieval_contract
    fields = {"schema_version", "status", "source", "runtime_contract_hashes",
        "retrieval_contract", "historical_source", "historical_contracts",
        "prior_qualification_pin", "post_qualification_pin", "retrieval_equivalence_pin"}
    if (type(receipt) is not dict or set(receipt) != fields
            or receipt["schema_version"] != CORRECTNESS_RETRIEVAL_MAPPING_SCHEMA
            or receipt["status"] != "PASS" or receipt["source"] != _sha(expected_source)
            or _sha(receipt["historical_source"]) == expected_source
            or receipt["runtime_contract_hashes"] != correctness_runtime_binding(contracts)
            or receipt["retrieval_contract"] != current_retrieval_contract()
            or type(receipt["historical_contracts"]) is not dict
            or set(receipt["historical_contracts"]) != set(contracts)):
        raise ConfigurationError("CORRECTNESS_RETRIEVAL_MAPPING_IDENTITY_MISMATCH")
    for old in receipt["historical_contracts"].values():
        if FrozenRuntimeContract.from_dict(old).contract_version != QUERY_256_E1_VERSION:
            raise ConfigurationError("CORRECTNESS_RETRIEVAL_HISTORICAL_VERSION_MISMATCH")
    for key in ("prior_qualification_pin", "post_qualification_pin", "retrieval_equivalence_pin"):
        validate_pin(receipt[key])
    return receipt


def validate_correctness_retrieval_mapping_artifact(receipt, *, workspace, expected_source, contracts):
    from .offline_readiness import _read_pinned
    from .runtime_contracts import FrozenRuntimeContract
    from .retrieval_contracts import validate_retrieval_qualification_artifact
    validate_correctness_retrieval_mapping_identity(receipt,
        expected_source=expected_source, contracts=contracts)
    root = Path(workspace).resolve(strict=True)
    try:
        proof = _read_pinned(root, receipt["retrieval_equivalence_pin"])
    except OSError as exc:
        raise ConfigurationError("CORRECTNESS_RETRIEVAL_EQUIVALENCE_PROOF_REQUIRED") from exc
    validate_retrieval_equivalence(proof, workspace=root, receipt=receipt, contracts=contracts)
    prior = receipt["prior_qualification_pin"]
    _read_pinned(root, prior)
    old_contracts = {a:FrozenRuntimeContract.from_dict(v)
        for a,v in receipt["historical_contracts"].items()}
    validate_retrieval_qualification_artifact(root / prior["path"], prior["sha256"],
        workspace=root, expected_source=receipt["historical_source"],
        contracts=old_contracts, historical=True)
    # The current public reader owns correctness-v2, feedback, independent
    # adjudication and all nine behavioral categories. No legacy-schema test
    # here may contradict it or stand in for its mandatory live evidence.
    current = receipt["post_qualification_pin"]
    _read_pinned(root, current)
    validate_post_artifact(root / current["path"], current["sha256"], workspace=root,
        expected_source=expected_source, contracts=contracts)
    return receipt


def retrieval_dependency_projection(value):
    """Only the two E1 arms' PRE retrieval prefix is eligible for this proof.

    The compiled matched workflow cannot read Generator/POST/Reviser results
    before its sole correction. Their semantics are qualified separately.
    The source-profile check below also pins every inference source file, so
    deleting downstream role fields here cannot authorize new inference code.
    """
    value = json.loads(json.dumps(value))
    value.pop("contract_version")
    value["roles"] = {name: role for name, role in value["roles"].items()
                      if name in {"planner", "pre_verifier", "generic_judge", "policy"}}
    for name in ("post_verifier_decision", "pair_verification", "question_correctness"):
        value["boundary_contracts"].pop(name, None)
    # Planner + two PRE calls are the entire provider prefix before correction
    # is exhausted. The amended POST batching ceiling is not a retrieval budget.
    configs = [value["backend_config"]] + [role["settings"]["backend_config"]
        for role in value["roles"].values() if "backend_config" in role["settings"]]
    for config in configs:
        limit = config.pop("request_budget_limit")
        if limit is not None and (type(limit) is not int or limit < 3):
            raise ConfigurationError("RETRIEVAL_PREFIX_REQUEST_BUDGET_INSUFFICIENT")
    return value


def _retrieval_execution_surface(text):
    """Retain every envelope definition/constant; omit only admission readers."""
    import ast
    tree = ast.parse(text)
    tree.body = [node for node in tree.body if not isinstance(node, ast.FunctionDef)
        or node.name not in {"validate_retrieval_qualification_identity",
                             "validate_retrieval_qualification_artifact"}]
    return ast.dump(tree, include_attributes=False)


def _eq012_instruction_review(review, *, root, current):
    """Verify authentic snapshots and only the reviewed INSTRUCTION assignment.

    The current reader is already an admission-only file in the native bridge.
    Its own digest is validated by the current manifest, not embedded here,
    avoiding a circular final-source pin. All inference files remain exact.
    """
    import ast
    from .qualification_contract_v2 import _closed, _read_pin, validate_pin
    _closed(review, set(EQ012_REVIEW_PINS) | {"scope"})
    for key in EQ012_REVIEW_PINS:
        validate_pin(review[key])
    if (review["scope"] != "RETRIEVAL_ONLY_POST_BEHAVIOR_REQUIRES_LIVE_QUALIFICATION"
            or any(review[k]["sha256"] != h for k,h in EQ012_REVIEW_PINS.items())):
        raise ConfigurationError("RETRIEVAL_EQ012_REVIEW_MISMATCH")
    values = {k: _read_pin(root, review[k], json_value=k.endswith("source_pin"))
              for k in EQ012_REVIEW_PINS}
    before, after = values["before_source_pin"], values["after_source_pin"]
    for source, expected in ((before, EQ012_REVIEW_SOURCE_BEFORE),
                             (after, EQ012_REVIEW_SOURCE_AFTER)):
        names = source["source_files"]
        digest = hashlib.sha256("".join(
            f"{n}\0{source['file_hashes'][n]}\n" for n in names).encode("utf-8")).hexdigest()
        if (source["source_hash"] != expected or digest != expected
                or names != sorted(current["file_hashes"])
                or set(names) != set(source["file_hashes"])):
            raise ConfigurationError("RETRIEVAL_EQ012_SOURCE_REVIEW_MISMATCH")
    name = "dv_ogec_rag/answer_correctness.py"
    if ([p for p in before["source_files"]
         if before["file_hashes"][p] != after["file_hashes"][p]] != [name]
            or before["file_hashes"][name] != review["before_instruction_file_pin"]["sha256"]
            or after["file_hashes"][name] != review["after_instruction_file_pin"]["sha256"]):
        raise ConfigurationError("RETRIEVAL_EQ012_INSTRUCTION_ONLY_REQUIRED")
    trees = []
    for key in ("before_instruction_file_pin", "after_instruction_file_pin"):
        tree = ast.parse(values[key])
        assignments = [node for node in tree.body if isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "INSTRUCTION" for t in node.targets)]
        if len(assignments) != 1 or type(ast.literal_eval(assignments[0].value)) is not str:
            raise ConfigurationError("RETRIEVAL_EQ012_INSTRUCTION_ONLY_REQUIRED")
        tree.body.remove(assignments[0])
        trees.append(ast.dump(tree, include_attributes=False))
    if trees[0] != trees[1]:
        raise ConfigurationError("RETRIEVAL_EQ012_INSTRUCTION_ONLY_REQUIRED")
    return after["file_hashes"]


def _coverage_instruction_review(review, *, root, current, prior,
                                 review_pins=None, review_source=None):
    """Exact reviewed delta after v4; current admission reader remains excluded.

    External immutable pre-change pins avoid a circular final-source digest.
    All other inference files must still match the authentic c655 snapshot.
    """
    import ast
    import difflib
    from .qualification_contract_v2 import _closed, _read_pin, validate_pin
    pins = COVERAGE_REVIEW_PINS if review_pins is None else review_pins
    source_pin = COVERAGE_REVIEW_SOURCE if review_source is None else review_source
    _closed(review, set(pins) | {"scope"})
    for key in pins:
        validate_pin(review[key])
    if (review["scope"] != "RETRIEVAL_ONLY_POST_BEHAVIOR_REQUIRES_LIVE_QUALIFICATION"
            or any(review[k]["sha256"] != h for k,h in pins.items())):
        raise ConfigurationError("RETRIEVAL_COVERAGE_REVIEW_MISMATCH")
    values = {k: _read_pin(root, review[k], json_value=k == "baseline_source_pin")
              for k in pins}
    baseline = values["baseline_source_pin"]
    names = baseline["source_files"]
    digest = hashlib.sha256("".join(f"{n}\0{baseline['file_hashes'][n]}\n"
                                   for n in names).encode("utf-8")).hexdigest()
    reader = "dv_ogec_rag/qualification_admission_v2.py"
    name = "dv_ogec_rag/answer_correctness.py"
    if (baseline["source_hash"] != source_pin or digest != source_pin
            or names != sorted(current["file_hashes"]) or set(names) != set(baseline["file_hashes"])
            or any(baseline["file_hashes"][n] != h for n,h in prior.items() if n != reader)
            or baseline["file_hashes"][name] != review["before_instruction_file_pin"]["sha256"]):
        raise ConfigurationError("RETRIEVAL_COVERAGE_BASELINE_MISMATCH")
    trees = []
    for key in ("before_instruction_file_pin", "after_instruction_file_pin"):
        tree = ast.parse(values[key])
        assignments = [n for n in tree.body if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "INSTRUCTION" for t in n.targets)]
        if len(assignments) != 1 or type(ast.literal_eval(assignments[0].value)) is not str:
            raise ConfigurationError("RETRIEVAL_COVERAGE_INSTRUCTION_ONLY_REQUIRED")
        tree.body.remove(assignments[0])
        trees.append(ast.dump(tree, include_attributes=False))
    diff = "".join(difflib.unified_diff(values["before_instruction_file_pin"].splitlines(keepends=True),
        values["after_instruction_file_pin"].splitlines(keepends=True),
        fromfile="before/" + name, tofile="candidate/" + name))
    if trees[0] != trees[1] or diff != values["instruction_diff_pin"]:
        raise ConfigurationError("RETRIEVAL_COVERAGE_INSTRUCTION_ONLY_REQUIRED")
    expected = dict(baseline["file_hashes"])
    expected[name] = review["after_instruction_file_pin"]["sha256"]
    return expected


def validate_retrieval_equivalence(proof, *, workspace, receipt, contracts):
    """Replay a source-pinned, retrieval-only proof; never confer live admission.

    The reviewed baseline includes the approved correctness/revision changes.
    Subsequent inference edits need a new reviewed bridge, not this receipt.
    """
    if type(proof) is dict and proof.get("schema_version") in {STAGED_RETRIEVAL_EQUIVALENCE_SCHEMA,
            DUAL_BLOCKER_RETRIEVAL_EQUIVALENCE_SCHEMA, COMMON_CHAIN_RETRIEVAL_EQUIVALENCE_SCHEMA,
            B1_REMEDIATION_RETRIEVAL_EQUIVALENCE_SCHEMA, OPERATION_CORRELATION_RETRIEVAL_EQUIVALENCE_SCHEMA,
            ABSENCE_GRAMMAR_RETRIEVAL_EQUIVALENCE_SCHEMA, SCOPE_SUPPORT_RETRIEVAL_EQUIVALENCE_SCHEMA, CAUSAL_SCOPE_RETRIEVAL_EQUIVALENCE_SCHEMA}:
        return _validate_staged_retrieval_equivalence(proof, workspace=workspace, receipt=receipt, contracts=contracts)
    from .offline_readiness import _read_pinned
    from .qualification_contract_v2 import _closed, _read_pin, validate_source_manifest
    from .runtime_contracts import FrozenRuntimeContract
    from .experiment import build_source_identity
    root = Path(workspace).resolve(strict=True)
    identifier = isinstance(proof, dict) and proof.get("schema_version") == IDENTIFIER_RETRIEVAL_EQUIVALENCE_SCHEMA
    coverage = identifier or isinstance(proof, dict) and proof.get("schema_version") == COVERAGE_RETRIEVAL_EQUIVALENCE_SCHEMA
    eq012 = coverage or isinstance(proof, dict) and proof.get("schema_version") == EQ012_RETRIEVAL_EQUIVALENCE_SCHEMA
    oracle = eq012 or isinstance(proof, dict) and proof.get("schema_version") == ORACLE_RETRIEVAL_EQUIVALENCE_SCHEMA
    attested = oracle or isinstance(proof, dict) and proof.get("schema_version") == ATTESTED_RETRIEVAL_EQUIVALENCE_SCHEMA
    _closed(proof, {"schema_version", "scope", "source", "historical_source",
        "historical_freeze_pin", "reviewed_baseline_freeze_pin", "source_manifest_pin",
        "baseline_envelope_source_pin", "retrieval_asset_pins"} | ({"connector_review"} if attested else set())
        | ({"oracle_reader_pin"} if oracle else set())
        | ({"post_instruction_review"} if eq012 else set())
        | ({"coverage_instruction_review"} if coverage else set())
        | ({"identifier_instruction_review"} if identifier else set()))
    if (proof["schema_version"] not in {RETRIEVAL_EQUIVALENCE_SCHEMA, ATTESTED_RETRIEVAL_EQUIVALENCE_SCHEMA, ORACLE_RETRIEVAL_EQUIVALENCE_SCHEMA, EQ012_RETRIEVAL_EQUIVALENCE_SCHEMA, COVERAGE_RETRIEVAL_EQUIVALENCE_SCHEMA, IDENTIFIER_RETRIEVAL_EQUIVALENCE_SCHEMA}
            or proof["scope"] != "RETRIEVAL_ONLY_NOT_CURRENT_ROLE_QUALIFICATION"
            or proof["source"] != receipt["source"]
            or proof["historical_source"] != receipt["historical_source"]
            or proof["historical_source"] != RETRIEVAL_HISTORICAL_SOURCE
            or proof["reviewed_baseline_freeze_pin"]["sha256"] != RETRIEVAL_REVIEW_FREEZE):
        raise ConfigurationError("RETRIEVAL_EQUIVALENCE_PROFILE_MISMATCH")
    historical = _read_pinned(root, proof["historical_freeze_pin"])
    baseline = _read_pinned(root, proof["reviewed_baseline_freeze_pin"])
    if (historical["source_hash"] != proof["historical_source"]
            or historical["current_runtime_contracts"] != receipt["historical_contracts"]
            or historical["current_runtime_contract_hashes"] != {
                a: FrozenRuntimeContract.from_dict(v).fingerprint
                for a,v in receipt["historical_contracts"].items()}
            or baseline["source_hash"] != RETRIEVAL_REVIEW_SOURCE):
        raise ConfigurationError("RETRIEVAL_EQUIVALENCE_FREEZE_MISMATCH")
    source = _read_pinned(root, proof["source_manifest_pin"])
    validate_source_manifest(source, workspace=root, expected_source=receipt["source"])
    if build_source_identity(root).source_hash != source["source_hash"]:
        raise ConfigurationError("RETRIEVAL_EQUIVALENCE_CURRENT_SOURCE_DRIFT")
    previous = validate_reviewed_retrieval_source_profile(proof, root=root, baseline=baseline, source=source)
    envelope = proof["baseline_envelope_source_pin"]
    if envelope["sha256"] != previous["dv_ogec_rag/retrieval_contracts.py"]:
        raise ConfigurationError("RETRIEVAL_EQUIVALENCE_BASELINE_ENVELOPE_REQUIRED")
    if (_retrieval_execution_surface(_read_pin(root, envelope, json_value=False)) !=
            _retrieval_execution_surface((root / "dv_ogec_rag/retrieval_contracts.py").read_text(encoding="utf-8"))):
        raise ConfigurationError("RETRIEVAL_EQUIVALENCE_ENVELOPE_CODE_CHANGED")
    for arm, current in contracts.items():
        if (retrieval_dependency_projection(receipt["historical_contracts"][arm]) !=
                retrieval_dependency_projection(current.to_dict())):
            raise ConfigurationError("RETRIEVAL_DEPENDENCIES_NOT_EQUIVALENT")
    # Reuse only exact local model/index pins already in the reviewed baseline.
    inventory_pin = next(p for p in baseline["pins"] if Path(p["path"]).name == "BASELINE.json")
    inventory = _read_pinned(root, inventory_pin)["authorized_readonly_file_hashes"]
    assets = {Path(p).relative_to(root).as_posix(): h for p,h in inventory.items()
        if Path(p).is_relative_to(root / "artifacts/models")
        or Path(p).is_relative_to(root / "artifacts/indexes")}
    if proof["retrieval_asset_pins"] != assets or not assets:
        raise ConfigurationError("RETRIEVAL_EQUIVALENCE_ASSET_INVENTORY_MISMATCH")
    for name, expected in assets.items():
        path = (root / name).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ConfigurationError("RETRIEVAL_EQUIVALENCE_ASSET_OUTSIDE_WORKSPACE")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != expected:
            raise ConfigurationError("RETRIEVAL_EQUIVALENCE_ASSET_DRIFT")
    return proof


def _load(path, expected_hash, workspace):
    root = Path(workspace).resolve(strict=True)
    target = Path(path).resolve(strict=True)
    if not target.is_relative_to(root):
        raise ConfigurationError("QUALIFICATION_V2_OUTSIDE_WORKSPACE")
    raw = target.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_hash:
        raise ConfigurationError("QUALIFICATION_V2_ARTIFACT_DRIFT")
    return json.loads(raw)


def validate_reviewed_retrieval_source_profile(proof, *, root, baseline, source):
    """Pure historical source-review checkpoint; NOT complete admission.

    Complete admission separately requires current source bytes, actual assets,
    runtime projections and current POST qualification. Keeping this checkpoint
    pure permits exact immutable historical review replay after source changes.
    """
    from .qualification_contract_v2 import _closed, _read_pin
    identifier = proof.get("schema_version") == IDENTIFIER_RETRIEVAL_EQUIVALENCE_SCHEMA
    coverage = identifier or proof.get("schema_version") == COVERAGE_RETRIEVAL_EQUIVALENCE_SCHEMA
    eq012 = coverage or proof.get("schema_version") == EQ012_RETRIEVAL_EQUIVALENCE_SCHEMA
    oracle = eq012 or proof.get("schema_version") == ORACLE_RETRIEVAL_EQUIVALENCE_SCHEMA
    attested = oracle or proof.get("schema_version") == ATTESTED_RETRIEVAL_EQUIVALENCE_SCHEMA
    previous = baseline["source_identity"]["file_hashes"]
    if set(source["file_hashes"]) != set(previous):
        raise ConfigurationError("RETRIEVAL_EQUIVALENCE_SOURCE_INVENTORY_CHANGED")
    admission_only = {"dv_ogec_rag/qualification_admission_v2.py", "dv_ogec_rag/retrieval_contracts.py"}
    if oracle:
        name = "dv_ogec_rag/post_qualification.py"
        if (proof["oracle_reader_pin"]["sha256"] != ORACLE_QUALIFICATION_READER_SHA256
                or source["file_hashes"][name] != ORACLE_QUALIFICATION_READER_SHA256
                or hashlib.sha256(_read_pin(root, proof["oracle_reader_pin"], json_value=False).encode("utf-8")).hexdigest() != ORACLE_QUALIFICATION_READER_SHA256):
            raise ConfigurationError("RETRIEVAL_ORACLE_READER_REVIEW_MISMATCH")
        admission_only.add(name)
    if attested:
        review = proof["connector_review"]
        _closed(review, {"previous_connector_pin", "current_connector_pin", "purpose"})
        name = "dv_ogec_rag/benchmark_koa_rc02.py"
        if (review["purpose"] != "ATTESTATION_ADMISSION_ONLY_RETRIEVAL_AND_ELIGIBILITY_UNCHANGED"
                or review["previous_connector_pin"]["sha256"] != previous[name]
                or review["current_connector_pin"]["sha256"] != ATTESTED_CONNECTOR_SHA256
                or source["file_hashes"][name] != ATTESTED_CONNECTOR_SHA256
                or hashlib.sha256(_read_pin(root, review["previous_connector_pin"], json_value=False).encode("utf-8")).hexdigest() != previous[name]
                or hashlib.sha256(_read_pin(root, review["current_connector_pin"], json_value=False).encode("utf-8")).hexdigest() != ATTESTED_CONNECTOR_SHA256):
            raise ConfigurationError("RETRIEVAL_ATTESTED_CONNECTOR_REVIEW_MISMATCH")
        admission_only.add(name)
    expected = (_eq012_instruction_review(proof["post_instruction_review"], root=root, current=source)
                if eq012 else previous)
    if coverage:
        expected = _coverage_instruction_review(proof["coverage_instruction_review"], root=root,
                                               current=source, prior=expected)
    if identifier:
        expected = _coverage_instruction_review(proof["identifier_instruction_review"], root=root,
            current=source, prior=expected, review_pins=IDENTIFIER_REVIEW_PINS,
            review_source=IDENTIFIER_REVIEW_SOURCE)
    if any(source["file_hashes"][p] != h for p,h in expected.items() if p not in admission_only):
        raise ConfigurationError("RETRIEVAL_EQUIVALENCE_INFERENCE_SOURCE_CHANGED")
    return previous


def _validate_staged_retrieval_equivalence(proof, *, workspace, receipt, contracts):
    """Exact reviewed B+C execution delta: retrieval scope only, never POST proof.

    The authentic v6 proof/freeze/native-verdict bytes are pinned separately.
    New operational code has exact per-file pins; no global self-referential SHA.
    This file is the established admission-only exception, not an inference file.
    """
    import difflib
    from .qualification_contract_v2 import _closed, _read_pin, validate_source_manifest, digest
    from .experiment import build_source_identity
    from .runtime_contracts import FrozenRuntimeContract
    root = Path(workspace).resolve(strict=True)
    causal = proof.get("schema_version") == CAUSAL_SCOPE_RETRIEVAL_EQUIVALENCE_SCHEMA
    semantic = causal or proof.get("schema_version") == SCOPE_SUPPORT_RETRIEVAL_EQUIVALENCE_SCHEMA
    grammar = semantic or proof.get("schema_version") == ABSENCE_GRAMMAR_RETRIEVAL_EQUIVALENCE_SCHEMA
    correlation = grammar or proof.get("schema_version") == OPERATION_CORRELATION_RETRIEVAL_EQUIVALENCE_SCHEMA
    b1 = correlation or proof.get("schema_version") == B1_REMEDIATION_RETRIEVAL_EQUIVALENCE_SCHEMA
    common = b1 or proof.get("schema_version") == COMMON_CHAIN_RETRIEVAL_EQUIVALENCE_SCHEMA
    dual = common or proof.get("schema_version") == DUAL_BLOCKER_RETRIEVAL_EQUIVALENCE_SCHEMA
    after_pins = {**STAGED_REVIEW_AFTER_PINS, **DUAL_BLOCKER_AFTER_PINS} if dual else STAGED_REVIEW_AFTER_PINS
    if common:
        after_pins = {**after_pins, **COMMON_CHAIN_AFTER_PINS}
    if b1:
        after_pins = {**after_pins, **B1_REMEDIATION_AFTER_PINS}
    if correlation:
        after_pins = {**after_pins, **OPERATION_CORRELATION_AFTER_PINS}
    if grammar:
        after_pins = {**after_pins, **ABSENCE_GRAMMAR_AFTER_PINS}
    if semantic:
        after_pins = {**after_pins, **SCOPE_SUPPORT_AFTER_PINS}
    if causal:
        after_pins = {**after_pins, **CAUSAL_SCOPE_AFTER_PINS}
    _closed(proof, {"schema_version", "scope", "source", "historical_source", "source_manifest_pin",
        "baseline_source_pin", "reviewed_delta_pin", "retrieval_asset_pins"} | set(STAGED_BASELINE_PINS)
        | ({"dual_blocker_review_pin"} if dual else set()) | ({"common_chain_review_pin"} if common else set())
        | ({"b1_remediation_review_pin"} if b1 else set())
        | ({"operation_correlation_review_pin"} if correlation else set())
        | ({"absence_grammar_review_pin"} if grammar else set())
        | ({"scope_support_review_pin"} if semantic else set())
        | ({"causal_scope_review_pin"} if causal else set()))
    if (proof["schema_version"] not in {STAGED_RETRIEVAL_EQUIVALENCE_SCHEMA,
            DUAL_BLOCKER_RETRIEVAL_EQUIVALENCE_SCHEMA, COMMON_CHAIN_RETRIEVAL_EQUIVALENCE_SCHEMA,
            B1_REMEDIATION_RETRIEVAL_EQUIVALENCE_SCHEMA, OPERATION_CORRELATION_RETRIEVAL_EQUIVALENCE_SCHEMA,
            ABSENCE_GRAMMAR_RETRIEVAL_EQUIVALENCE_SCHEMA, SCOPE_SUPPORT_RETRIEVAL_EQUIVALENCE_SCHEMA, CAUSAL_SCOPE_RETRIEVAL_EQUIVALENCE_SCHEMA}
            or proof["scope"] != "RETRIEVAL_ONLY_NOT_CURRENT_ROLE_QUALIFICATION"
            or proof["source"] != receipt["source"] or proof["historical_source"] != receipt["historical_source"]):
        raise ConfigurationError("STAGED_RETRIEVAL_PROFILE_MISMATCH")
    for name,h in STAGED_BASELINE_PINS.items():
        if proof[name]["sha256"] != h:
            raise ConfigurationError("STAGED_RETRIEVAL_AUTHENTIC_BASELINE_REQUIRED")
        _read_pin(root, proof[name], json_value=name != "design_authority_pin")
    before = _read_pin(root, proof["baseline_source_pin"])
    names = before["source_files"]
    if (before["source_hash"] != STAGED_REVIEW_SOURCE or names != sorted(before["file_hashes"])
            or hashlib.sha256("".join(f"{n}\0{before['file_hashes'][n]}\n" for n in names).encode()).hexdigest() != STAGED_REVIEW_SOURCE):
        raise ConfigurationError("STAGED_RETRIEVAL_BASELINE_SOURCE_MISMATCH")
    freeze = _read_pin(root, proof["baseline_freeze_pin"])
    old = _read_pin(root, proof["baseline_proof_pin"])
    if (freeze["source_hash"] != STAGED_REVIEW_SOURCE or freeze["source_identity"] != before
            or old["source"] != STAGED_REVIEW_SOURCE or old["schema_version"] != IDENTIFIER_RETRIEVAL_EQUIVALENCE_SCHEMA
            or old["historical_source"] != proof["historical_source"]):
        raise ConfigurationError("STAGED_RETRIEVAL_BASELINE_CHAIN_MISMATCH")
    historical = _read_pin(root, old["historical_freeze_pin"])
    if historical["source_hash"] != proof["historical_source"] or historical["current_runtime_contracts"] != receipt["historical_contracts"]:
        raise ConfigurationError("STAGED_RETRIEVAL_HISTORICAL_BINDING_MISMATCH")
    source = _read_pin(root, proof["source_manifest_pin"])
    validate_source_manifest(source, workspace=root, expected_source=receipt["source"])
    if build_source_identity(root).source_hash != source["source_hash"]:
        raise ConfigurationError("RETRIEVAL_EQUIVALENCE_CURRENT_SOURCE_DRIFT")
    reader = "dv_ogec_rag/qualification_admission_v2.py"
    additions = {"dv_ogec_rag/staged_post.py"}
    if not after_pins or set(source["file_hashes"]) != set(before["file_hashes"]) | additions:
        raise ConfigurationError("STAGED_RETRIEVAL_UNREVIEWED_SOURCE_INVENTORY")
    expected = {**before["file_hashes"], **after_pins}
    if any(source["file_hashes"][n] != h for n,h in expected.items() if n != reader):
        raise ConfigurationError("STAGED_RETRIEVAL_UNREVIEWED_INFERENCE_SOURCE_CHANGED")
    review = _read_pin(root, proof["reviewed_delta_pin"])
    _closed(review, {"scope", "before_source", "design_authority_pin", "files"})
    if (review["scope"] != "EXACT_B_PLUS_C_DELTA_RETRIEVAL_ONLY_POST_REQUIRES_QUALIFICATION"
            or review["before_source"] != STAGED_REVIEW_SOURCE
            or review["design_authority_pin"] != proof["design_authority_pin"]
            or set(review["files"]) != set(after_pins) | {reader}):
        raise ConfigurationError("STAGED_RETRIEVAL_DELTA_REVIEW_REQUIRED")
    for name,row in review["files"].items():
        _closed(row, {"before_pin", "after_sha256", "diff_pin"})
        prior = "" if name in additions else _read_pin(root, row["before_pin"], json_value=False)
        if name in additions and row["before_pin"] is not None:
            raise ConfigurationError("STAGED_RETRIEVAL_ADDITION_PROVENANCE")
        if name not in additions and hashlib.sha256(prior.encode()).hexdigest() != before["file_hashes"][name]:
            raise ConfigurationError("STAGED_RETRIEVAL_BEFORE_BYTES_MISMATCH")
        current = (root/name).read_text(encoding="utf-8")
        # Diff uses raw decoded line endings, matching the exact stored snapshots.
        prior_lines = prior.splitlines(keepends=True)
        current_raw = (root/name).read_bytes().decode("utf-8")
        diff = "".join(difflib.unified_diff(prior_lines, current_raw.splitlines(keepends=True),
            fromfile="before/"+name, tofile="candidate/"+name))
        if (row["after_sha256"] != source["file_hashes"][name]
                or _read_pin(root, row["diff_pin"], json_value=False) != diff):
            raise ConfigurationError("STAGED_RETRIEVAL_EXACT_DIFF_MISMATCH")
    for arm,current in contracts.items():
        if semantic:
            # The authentic, hash-pinned historical freeze owns its old prompt
            # identity. Do not reinterpret it as a current role qualification.
            if digest(freeze["runtime_contracts"][arm]) != freeze["runtime_contract_hashes"][arm]:
                raise ConfigurationError("SCOPE_SUPPORT_HISTORICAL_RUNTIME_HASH_MISMATCH")
        else:
            FrozenRuntimeContract.from_dict(freeze["runtime_contracts"][arm])
        if (retrieval_dependency_projection(freeze["runtime_contracts"][arm]) != retrieval_dependency_projection(current.to_dict())
                or retrieval_dependency_projection(receipt["historical_contracts"][arm]) != retrieval_dependency_projection(current.to_dict())):
            raise ConfigurationError("RETRIEVAL_DEPENDENCIES_NOT_EQUIVALENT")
    if dual:
        delta = _read_pin(root, proof["dual_blocker_review_pin"])
        _closed(delta, {"scope", "baseline_source_pin", "baseline_proof_pin", "files"})
        if delta["baseline_proof_pin"]["sha256"] != DUAL_BLOCKER_BASELINE_PROOF_SHA256:
            raise ConfigurationError("DUAL_BLOCKER_AUTHENTIC_BASELINE_REQUIRED")
        previous = _read_pin(root, delta["baseline_source_pin"])
        prior_proof = _read_pin(root, delta["baseline_proof_pin"])
        names = sorted(previous["file_hashes"])
        if (delta["scope"] != "EXACT_DUAL_BLOCKER_DELTA_RETRIEVAL_ONLY_NOT_POST_EQUIVALENCE"
                or previous["source_hash"] != DUAL_BLOCKER_SOURCE or previous["source_files"] != names
                or hashlib.sha256("".join(n+"\0"+previous["file_hashes"][n]+"\n" for n in names).encode()).hexdigest() != DUAL_BLOCKER_SOURCE
                or prior_proof["source"] != DUAL_BLOCKER_SOURCE
                or prior_proof["schema_version"] != STAGED_RETRIEVAL_EQUIVALENCE_SCHEMA
                or _read_pin(root, prior_proof["source_manifest_pin"]) != previous
                or set(DUAL_BLOCKER_AFTER_PINS) != {"dv_ogec_rag/qualification_contract_v2.py", "dv_ogec_rag/staged_post.py"}
                or set(delta["files"]) != set(DUAL_BLOCKER_AFTER_PINS) | {reader}
                or set(names) != set(source["file_hashes"])
                or any(source["file_hashes"][n] != h for n,h in previous["file_hashes"].items()
                    if n not in delta["files"] and not (common and n in COMMON_CHAIN_AFTER_PINS)
                    and not (b1 and n in B1_REMEDIATION_AFTER_PINS)
                    and not (semantic and n in SCOPE_SUPPORT_AFTER_PINS))):
            raise ConfigurationError("DUAL_BLOCKER_REVIEW_MISMATCH")
        for name,row in delta["files"].items():
            _closed(row, {"before_pin", "after_sha256", "diff_pin"})
            previous_text = _read_pin(root,row["before_pin"],json_value=False)
            current_text = (root/name).read_bytes().decode("utf-8")
            exact_diff = "".join(difflib.unified_diff(previous_text.splitlines(keepends=True),current_text.splitlines(keepends=True),
                fromfile="before/"+name,tofile="candidate/"+name))
            if (hashlib.sha256(previous_text.encode()).hexdigest() != previous["file_hashes"][name]
                    or row["after_sha256"] != source["file_hashes"][name]
                    or _read_pin(root,row["diff_pin"],json_value=False) != exact_diff):
                raise ConfigurationError("DUAL_BLOCKER_EXACT_DELTA_MISMATCH")
    if common:
        delta = _read_pin(root, proof["common_chain_review_pin"])
        _closed(delta, {"scope", "baseline_source_pin", "baseline_proof_pin", "files"})
        if delta["baseline_proof_pin"]["sha256"] != COMMON_CHAIN_BASELINE_PROOF_SHA256:
            raise ConfigurationError("COMMON_CHAIN_AUTHENTIC_BASELINE_REQUIRED")
        previous = _read_pin(root, delta["baseline_source_pin"])
        prior_proof = _read_pin(root, delta["baseline_proof_pin"])
        names = sorted(previous["file_hashes"])
        if (delta["scope"] != "EXACT_COMMON_FACTORY_DELTA_RETRIEVAL_ONLY_NOT_POST_QUALIFICATION"
                or previous["source_hash"] != COMMON_CHAIN_SOURCE or previous["source_files"] != names
                or hashlib.sha256("".join(n+"\0"+previous["file_hashes"][n]+"\n" for n in names).encode()).hexdigest() != COMMON_CHAIN_SOURCE
                or prior_proof["source"] != COMMON_CHAIN_SOURCE
                or prior_proof["schema_version"] != DUAL_BLOCKER_RETRIEVAL_EQUIVALENCE_SCHEMA
                or _read_pin(root, prior_proof["source_manifest_pin"]) != previous
                or set(COMMON_CHAIN_AFTER_PINS) != {"dv_ogec_rag/nonclinical_qualification.py"}
                or set(delta["files"]) != set(COMMON_CHAIN_AFTER_PINS) | {reader}
                or set(names) != set(source["file_hashes"])
                or any(source["file_hashes"][n] != h for n,h in previous["file_hashes"].items()
                    if n not in delta["files"] and not (b1 and n in B1_REMEDIATION_AFTER_PINS)
                    and not (semantic and n in SCOPE_SUPPORT_AFTER_PINS))):
            raise ConfigurationError("COMMON_CHAIN_REVIEW_MISMATCH")
        for name,row in delta["files"].items():
            _closed(row, {"before_pin", "after_sha256", "diff_pin"})
            previous_text = _read_pin(root, row["before_pin"], json_value=False)
            current_text = (root/name).read_bytes().decode("utf-8")
            exact_diff = "".join(difflib.unified_diff(previous_text.splitlines(keepends=True), current_text.splitlines(keepends=True),
                fromfile="before/"+name, tofile="candidate/"+name))
            if (hashlib.sha256(previous_text.encode()).hexdigest() != previous["file_hashes"][name]
                    or row["after_sha256"] != source["file_hashes"][name]
                    or _read_pin(root, row["diff_pin"], json_value=False) != exact_diff):
                raise ConfigurationError("COMMON_CHAIN_EXACT_DELTA_MISMATCH")
    if b1:
        delta = _read_pin(root, proof["b1_remediation_review_pin"])
        _closed(delta, {"scope", "baseline_source_pin", "baseline_proof_pin", "files"})
        if delta["baseline_proof_pin"]["sha256"] != B1_REMEDIATION_BASELINE_PROOF_SHA256:
            raise ConfigurationError("B1_REMEDIATION_AUTHENTIC_BASELINE_REQUIRED")
        previous = _read_pin(root, delta["baseline_source_pin"])
        prior_proof = _read_pin(root, delta["baseline_proof_pin"])
        names = sorted(previous["file_hashes"])
        if (delta["scope"] != "EXACT_B1_MATCHER_AUDIT_DELTA_RETRIEVAL_ONLY_NOT_QUALIFICATION"
                or previous["source_hash"] != B1_REMEDIATION_SOURCE or previous["source_files"] != names
                or hashlib.sha256("".join(n+"\0"+previous["file_hashes"][n]+"\n" for n in names).encode()).hexdigest() != B1_REMEDIATION_SOURCE
                or prior_proof["schema_version"] != COMMON_CHAIN_RETRIEVAL_EQUIVALENCE_SCHEMA
                or prior_proof["source"] != B1_REMEDIATION_SOURCE
                or _read_pin(root,prior_proof["source_manifest_pin"]) != previous
                or set(delta["files"]) != set(B1_REMEDIATION_AFTER_PINS) | {reader}
                or set(names) != set(source["file_hashes"])
                or any(source["file_hashes"][n] != h for n,h in previous["file_hashes"].items() if n not in delta["files"] and not (correlation and n in OPERATION_CORRELATION_AFTER_PINS) and not (semantic and n in SCOPE_SUPPORT_AFTER_PINS))):
            raise ConfigurationError("B1_REMEDIATION_REVIEW_MISMATCH")
        for name,row in delta["files"].items():
            _closed(row, {"before_pin", "after_sha256", "diff_pin"})
            prior = _read_pin(root,row["before_pin"],json_value=False)
            current = (root/name).read_bytes().decode("utf-8")
            exact = "".join(difflib.unified_diff(prior.splitlines(keepends=True),current.splitlines(keepends=True),
                fromfile="before/"+name,tofile="candidate/"+name))
            if (hashlib.sha256(prior.encode()).hexdigest() != previous["file_hashes"][name]
                    or row["after_sha256"] != source["file_hashes"][name]
                    or _read_pin(root,row["diff_pin"],json_value=False) != exact):
                raise ConfigurationError("B1_REMEDIATION_EXACT_DELTA_MISMATCH")
    if correlation:
        delta = _read_pin(root, proof["operation_correlation_review_pin"])
        _closed(delta, {"scope", "baseline_source_pin", "baseline_proof_pin", "files"})
        if delta["baseline_proof_pin"]["sha256"] != OPERATION_CORRELATION_BASELINE_PROOF_SHA256:
            raise ConfigurationError("OPERATION_CORRELATION_AUTHENTIC_BASELINE_REQUIRED")
        previous = _read_pin(root, delta["baseline_source_pin"])
        prior_proof = _read_pin(root, delta["baseline_proof_pin"])
        names = sorted(previous["file_hashes"])
        if (delta["scope"] != "EXACT_OPERATION_CORRELATION_DELTA_RETRIEVAL_ONLY_NOT_QUALIFICATION"
                or previous["source_hash"] != OPERATION_CORRELATION_SOURCE or previous["source_files"] != names
                or hashlib.sha256("".join(n+"\0"+previous["file_hashes"][n]+"\n" for n in names).encode()).hexdigest() != OPERATION_CORRELATION_SOURCE
                or prior_proof["source"] != OPERATION_CORRELATION_SOURCE
                or prior_proof["schema_version"] != B1_REMEDIATION_RETRIEVAL_EQUIVALENCE_SCHEMA
                or _read_pin(root,prior_proof["source_manifest_pin"]) != previous
                or set(delta["files"]) != set(OPERATION_CORRELATION_AFTER_PINS) | {reader}
                or set(names) != set(source["file_hashes"])
                or any(source["file_hashes"][n] != h for n,h in previous["file_hashes"].items()
                    if n not in delta["files"] and not (grammar and n in ABSENCE_GRAMMAR_AFTER_PINS) and not (semantic and n in SCOPE_SUPPORT_AFTER_PINS))):
            raise ConfigurationError("OPERATION_CORRELATION_REVIEW_MISMATCH")
        for name,row in delta["files"].items():
            _closed(row, {"before_pin", "after_sha256", "diff_pin"})
            prior = _read_pin(root,row["before_pin"],json_value=False)
            current = (root/name).read_bytes().decode("utf-8")
            exact = "".join(difflib.unified_diff(prior.splitlines(keepends=True),current.splitlines(keepends=True),fromfile="before/"+name,tofile="candidate/"+name))
            if (hashlib.sha256(prior.encode()).hexdigest() != previous["file_hashes"][name]
                    or row["after_sha256"] != source["file_hashes"][name]
                    or _read_pin(root,row["diff_pin"],json_value=False) != exact):
                raise ConfigurationError("OPERATION_CORRELATION_EXACT_DELTA_MISMATCH")
    if grammar:
        delta = _read_pin(root, proof["absence_grammar_review_pin"])
        _closed(delta, {"scope", "baseline_source_pin", "baseline_proof_pin", "files"})
        if delta["baseline_proof_pin"]["sha256"] != ABSENCE_GRAMMAR_BASELINE_PROOF_SHA256:
            raise ConfigurationError("ABSENCE_GRAMMAR_AUTHENTIC_BASELINE_REQUIRED")
        previous = _read_pin(root, delta["baseline_source_pin"])
        prior_proof = _read_pin(root, delta["baseline_proof_pin"])
        names = sorted(previous["file_hashes"])
        if (delta["scope"] != "EXACT_ABSENCE_GRAMMAR_DELTA_RETRIEVAL_ONLY_NOT_QUALIFICATION"
                or previous["source_hash"] != ABSENCE_GRAMMAR_SOURCE or previous["source_files"] != names
                or hashlib.sha256("".join(n+"\0"+previous["file_hashes"][n]+"\n" for n in names).encode()).hexdigest() != ABSENCE_GRAMMAR_SOURCE
                or prior_proof["source"] != ABSENCE_GRAMMAR_SOURCE
                or prior_proof["schema_version"] != OPERATION_CORRELATION_RETRIEVAL_EQUIVALENCE_SCHEMA
                or _read_pin(root,prior_proof["source_manifest_pin"]) != previous
                or set(delta["files"]) != set(ABSENCE_GRAMMAR_AFTER_PINS) | {reader}
                or set(names) != set(source["file_hashes"])
                or any(source["file_hashes"][n] != h for n,h in previous["file_hashes"].items() if n not in delta["files"] and not (semantic and n in SCOPE_SUPPORT_AFTER_PINS))):
            raise ConfigurationError("ABSENCE_GRAMMAR_REVIEW_MISMATCH")
        for name,row in delta["files"].items():
            _closed(row, {"before_pin", "after_sha256", "diff_pin"})
            prior = _read_pin(root,row["before_pin"],json_value=False)
            current = (root/name).read_bytes().decode("utf-8")
            exact = "".join(difflib.unified_diff(prior.splitlines(keepends=True),current.splitlines(keepends=True),fromfile="before/"+name,tofile="candidate/"+name))
            if (hashlib.sha256(prior.encode()).hexdigest() != previous["file_hashes"][name]
                    or row["after_sha256"] != source["file_hashes"][name]
                    or _read_pin(root,row["diff_pin"],json_value=False) != exact):
                raise ConfigurationError("ABSENCE_GRAMMAR_EXACT_DELTA_MISMATCH")
    if semantic:
        delta = _read_pin(root, proof["scope_support_review_pin"])
        _closed(delta, {"scope", "baseline_source_pin", "baseline_proof_pin", "files"})
        if delta["baseline_proof_pin"]["sha256"] != SCOPE_SUPPORT_BASELINE_PROOF_SHA256:
            raise ConfigurationError("SCOPE_SUPPORT_AUTHENTIC_BASELINE_REQUIRED")
        previous = _read_pin(root, delta["baseline_source_pin"])
        prior_proof = _read_pin(root, delta["baseline_proof_pin"])
        names = sorted(previous["file_hashes"])
        if (delta["scope"] != "EXACT_SCOPE_SUPPORT_INSTRUCTION_DELTA_RETRIEVAL_ONLY_NOT_POST_EQUIVALENCE"
                or previous["source_hash"] != SCOPE_SUPPORT_SOURCE or previous["source_files"] != names
                or hashlib.sha256("".join(n+"\0"+previous["file_hashes"][n]+"\n" for n in names).encode()).hexdigest() != SCOPE_SUPPORT_SOURCE
                or prior_proof["source"] != SCOPE_SUPPORT_SOURCE
                or prior_proof["schema_version"] != ABSENCE_GRAMMAR_RETRIEVAL_EQUIVALENCE_SCHEMA
                or _read_pin(root,prior_proof["source_manifest_pin"]) != previous
                or set(delta["files"]) != set(SCOPE_SUPPORT_AFTER_PINS) | {reader}
                or set(names) != set(source["file_hashes"])
                or any(source["file_hashes"][n] != h for n,h in previous["file_hashes"].items() if n not in delta["files"])):
            raise ConfigurationError("SCOPE_SUPPORT_REVIEW_MISMATCH")
        for name,row in delta["files"].items():
            _closed(row, {"before_pin", "after_sha256", "diff_pin"})
            prior = _read_pin(root,row["before_pin"],json_value=False)
            current = (root/name).read_bytes().decode("utf-8")
            exact = "".join(difflib.unified_diff(prior.splitlines(keepends=True),current.splitlines(keepends=True),fromfile="before/"+name,tofile="candidate/"+name))
            if (hashlib.sha256(prior.encode()).hexdigest() != previous["file_hashes"][name]
                    or row["after_sha256"] != source["file_hashes"][name]
                    or _read_pin(root,row["diff_pin"],json_value=False) != exact):
                raise ConfigurationError("SCOPE_SUPPORT_EXACT_DELTA_MISMATCH")
            if name in SCOPE_SUPPORT_AFTER_PINS:
                import ast
                instruction = "PAIR_INSTRUCTION" if name.endswith("scoped_pairs.py") else "DIAGNOSIS_INSTRUCTION"
                def normalized(text):
                    tree = ast.parse(text)
                    for node in tree.body:
                        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id == instruction for t in node.targets):
                            node.value = ast.Constant(value="REVIEWED_INSTRUCTION")
                    return ast.dump(tree,include_attributes=False)
                if normalized(prior) != normalized(current):
                    raise ConfigurationError("SCOPE_SUPPORT_INSTRUCTION_ONLY_REQUIRED")
    if causal:
        delta = _read_pin(root, proof["causal_scope_review_pin"])
        _closed(delta, {"scope", "baseline_source_pin", "baseline_proof_pin", "files"})
        if delta["baseline_proof_pin"]["sha256"] != CAUSAL_SCOPE_BASELINE_PROOF_SHA256:
            raise ConfigurationError("CAUSAL_SCOPE_AUTHENTIC_BASELINE_REQUIRED")
        previous = _read_pin(root, delta["baseline_source_pin"])
        prior_proof = _read_pin(root, delta["baseline_proof_pin"])
        names = sorted(previous["file_hashes"])
        if (delta["scope"] != "EXACT_CAUSAL_SCOPE_INSTRUCTION_DELTA_RETRIEVAL_ONLY_NOT_POST_EQUIVALENCE"
                or previous["source_hash"] != CAUSAL_SCOPE_SOURCE or previous["source_files"] != names
                or hashlib.sha256("".join(n+"\0"+previous["file_hashes"][n]+"\n" for n in names).encode()).hexdigest() != CAUSAL_SCOPE_SOURCE
                or prior_proof["source"] != CAUSAL_SCOPE_SOURCE
                or prior_proof["schema_version"] != SCOPE_SUPPORT_RETRIEVAL_EQUIVALENCE_SCHEMA
                or _read_pin(root,prior_proof["source_manifest_pin"]) != previous
                or set(delta["files"]) != set(CAUSAL_SCOPE_AFTER_PINS) | {reader}
                or set(names) != set(source["file_hashes"])
                or any(source["file_hashes"][n] != h for n,h in previous["file_hashes"].items() if n not in delta["files"])):
            raise ConfigurationError("CAUSAL_SCOPE_REVIEW_MISMATCH")
        for name,row in delta["files"].items():
            _closed(row, {"before_pin", "after_sha256", "diff_pin"})
            prior = _read_pin(root,row["before_pin"],json_value=False)
            current = (root/name).read_bytes().decode("utf-8")
            exact = "".join(difflib.unified_diff(prior.splitlines(keepends=True),current.splitlines(keepends=True),fromfile="before/"+name,tofile="candidate/"+name))
            if (hashlib.sha256(prior.encode()).hexdigest() != previous["file_hashes"][name]
                    or row["after_sha256"] != source["file_hashes"][name]
                    or _read_pin(root,row["diff_pin"],json_value=False) != exact):
                raise ConfigurationError("CAUSAL_SCOPE_EXACT_DELTA_MISMATCH")
            if name in CAUSAL_SCOPE_AFTER_PINS:
                import ast
                instruction = "PAIR_INSTRUCTION" if name.endswith("scoped_pairs.py") else "DIAGNOSIS_INSTRUCTION"
                def normalized(text):
                    tree = ast.parse(text)
                    for node in tree.body:
                        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id == instruction for t in node.targets):
                            node.value = ast.Constant(value="REVIEWED_INSTRUCTION")
                    return ast.dump(tree,include_attributes=False)
                if normalized(prior) != normalized(current):
                    raise ConfigurationError("CAUSAL_SCOPE_INSTRUCTION_ONLY_REQUIRED")
    if proof["retrieval_asset_pins"] != old["retrieval_asset_pins"]:
        raise ConfigurationError("RETRIEVAL_EQUIVALENCE_ASSET_INVENTORY_MISMATCH")
    for name,h in proof["retrieval_asset_pins"].items():
        path = (root/name).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ConfigurationError("RETRIEVAL_EQUIVALENCE_ASSET_OUTSIDE_WORKSPACE")
        sha = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda:stream.read(1024*1024), b""):sha.update(chunk)
        if sha.hexdigest() != h:
            raise ConfigurationError("RETRIEVAL_EQUIVALENCE_ASSET_DRIFT")
    return proof


def validate_post_artifact(path, expected_hash, *, workspace, expected_source, contracts):
    """Dispatch only explicitly versioned proof; old validation stays intact."""
    from .qualification_contract_v2 import RECEIPT_SCHEMA, validate_qualification_artifact
    value = _load(path, expected_hash, workspace)
    from .runtime_contracts import CORRECTNESS_E1_VERSION, CORRECTNESS_VERIFIER_VERSION, STAGED_E1_VERSION
    from .post_qualification import CORRECTNESS_SCHEMA, ORACLE_SCHEMA, STAGED_SCHEMA, STAGED_ORACLE_SCHEMA
    staged = any(c.contract_version == STAGED_E1_VERSION for c in contracts.values())
    allowed = {STAGED_SCHEMA, STAGED_ORACLE_SCHEMA} if staged else {CORRECTNESS_SCHEMA, ORACLE_SCHEMA}
    if (any(c.contract_version in {CORRECTNESS_E1_VERSION, CORRECTNESS_VERIFIER_VERSION, STAGED_E1_VERSION} for c in contracts.values())
            and value.get("schema_version") not in allowed):
        raise ConfigurationError("CURRENT_CORRECTNESS_RECEIPT_REQUIRED")
    if value.get("schema_version") == RECEIPT_SCHEMA:
        return validate_qualification_artifact(path, expected_hash, workspace=workspace,
            expected_source=expected_source, contracts=contracts)
    from .post_qualification import validate_artifact
    return validate_artifact(path, expected_hash, workspace=workspace,
        expected_source=expected_source, contracts=contracts)


def validate_retrieval_mapping_identity(receipt, *, expected_source, contracts):
    from .runtime_contracts import FrozenRuntimeContract, QUERY_256_E1_VERSION
    from .runner_config import current_retrieval_contract
    from .post_qualification import unaffected_projection
    fields = {"schema_version", "status", "source", "runtime_contract_hashes",
        "retrieval_contract", "historical_source", "historical_contracts",
        "prior_qualification_pin", "post_qualification_pin"}
    if (type(receipt) is not dict or set(receipt) != fields
            or receipt["schema_version"] != RETRIEVAL_MAPPING_SCHEMA
            or receipt["status"] != "PASS" or receipt["source"] != expected_source
            or receipt["historical_source"] == expected_source
            or set(contracts) != {"METHOD_FULL_DVOGEC", "MATCHED_GENERIC_PRESTATE"}
            or receipt["runtime_contract_hashes"] != {a: c.fingerprint for a,c in contracts.items()}
            or receipt["retrieval_contract"] != current_retrieval_contract()
            or set(receipt["historical_contracts"]) != set(contracts)):
        raise ConfigurationError("V2_UNCHANGED_RETRIEVAL_MAPPING_IDENTITY_MISMATCH")
    for arm, current in contracts.items():
        old = FrozenRuntimeContract.from_dict(receipt["historical_contracts"][arm])
        if (old.contract_version != QUERY_256_E1_VERSION
                or unaffected_projection(old.to_dict()) != unaffected_projection(current.to_dict())):
            raise ConfigurationError("V2_UNCHANGED_RETRIEVAL_CONTRACT_NOT_PROVEN")
    return receipt


def validate_retrieval_mapping_artifact(receipt, *, workspace, expected_source, contracts):
    """Reuse actual unchanged retrieval evidence, require current v2 Post proof."""
    from .offline_readiness import _read_pinned
    from .retrieval_contracts import validate_retrieval_qualification_artifact
    from .runtime_contracts import FrozenRuntimeContract
    from .qualification_contract_v2 import RECEIPT_SCHEMA
    root = Path(workspace).resolve(strict=True)
    validate_retrieval_mapping_identity(receipt, expected_source=expected_source, contracts=contracts)
    prior = receipt["prior_qualification_pin"]
    _read_pinned(root, prior)
    old_contracts = {a: FrozenRuntimeContract.from_dict(c)
        for a,c in receipt["historical_contracts"].items()}
    validate_retrieval_qualification_artifact(root / prior["path"], prior["sha256"],
        workspace=root, expected_source=receipt["historical_source"],
        contracts=old_contracts, historical=True)
    current = receipt["post_qualification_pin"]
    proof = _read_pinned(root, current)
    if proof.get("schema_version") != RECEIPT_SCHEMA:
        raise ConfigurationError("V2_RETRIEVAL_REQUIRES_V2_POST_PROOF")
    validate_post_artifact(root / current["path"], current["sha256"], workspace=root,
        expected_source=expected_source, contracts=contracts)
    return receipt


def validate_generic_binding(runtime_manifest_path, *, workspace, expected_source, post_receipt):
    """A v2 Post policy also requires genuine v2 Generic semantic proof.

    The pinned policy comes from independently admitted Post evidence. It is
    never copied from a candidate Generic receipt as its expected authority.
    """
    from .provider_reproducibility import _resolve_child_artifact
    from .offline_readiness import _read_pinned
    from .generic_qualification_v2 import validate_generic_qualification_artifact
    root = Path(workspace).resolve(strict=True)
    manifest = json.loads(Path(runtime_manifest_path).read_bytes())
    matches = [b for b in manifest.get("role_bindings", []) if b.get("role") == "generic_judge"]
    if len(matches) != 1:
        raise ConfigurationError("V2_GENERIC_ROLE_BINDING_REQUIRED")
    child = _resolve_child_artifact(runtime_manifest_path, matches[0]["receipt_path"])
    raw = child.read_bytes()
    if hashlib.sha256(raw).hexdigest() != matches[0]["receipt_sha256"]:
        raise ConfigurationError("V2_GENERIC_ROLE_RECEIPT_DRIFT")
    role = json.loads(raw)
    pin = role.get("generic_behavior_qualification_pin")
    if pin is None:
        raise ConfigurationError("V2_GENERIC_SEMANTIC_QUALIFICATION_REQUIRED")
    _read_pinned(root, pin)
    return validate_generic_qualification_artifact(root / pin["path"], pin["sha256"],
        workspace=root, expected_source=expected_source,
        expected_policy_pin=post_receipt["qualification_policy_pin"])
