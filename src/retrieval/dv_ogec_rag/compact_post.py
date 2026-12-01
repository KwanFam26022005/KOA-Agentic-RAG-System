"""Prospective compact wire representation over the same semantic POST engine.

The v2 adapter remains available for historical request interpretation. Full
registries, ledgers and diagnosis bindings stay authoritative in backend state.
No evidence, requirement, pair observation or semantic judgment is discarded.
"""
import json
from copy import deepcopy
from . import referenced_post as previous,staged_post as staged,scoped_pairs as pairs
from . import answer_correctness as correctness
from .span_registry import SpanRegistry,digest

VERSION='e1.compact-grounded-staged-post.v3'
PAIR_OPERATION=previous.PAIR_OPERATION
DIAGNOSIS_OPERATION=previous.DIAGNOSIS_OPERATION
ASSESSMENT_OPERATION=previous.ASSESSMENT_OPERATION
OPERATIONS=previous.OPERATIONS
checkpoint=previous.checkpoint
diagnosis_request=previous.diagnosis_request
decode_diagnosis=previous.decode_diagnosis
decode_assessment=previous.decode_assessment
DIAGNOSIS_INSTRUCTION=previous.DIAGNOSIS_INSTRUCTION
PAIR_INSTRUCTION=previous.PAIR_INSTRUCTION+(
    ' Compact output contract: use code-owned Pnnn pair slots, claim_refs Cn and '
    'obligation_refs On from pair_reference_execution. These are request-bound '
    'aliases of the exact original IDs, never model-generated indices. All '
    'semantic labels and exact evidence membership requirements remain unchanged.'
)
ASSESSMENT_INSTRUCTION=previous.ASSESSMENT_INSTRUCTION+(
    ' validated_diagnosis contains decoded observations, context and scope once. '
    'The complete current evidence, pair judgments, answer, claims, requirements '
    'and targets remain provided. The backend retains the original bound receipt; '
    'never infer semantic support or edit feasibility from a hash or reference.'
)


def contract():
    return {**previous.contract(),'version':VERSION,
        'pair_representation':'CODE_OWNED_PAIR_AND_CLAIM_ALIASES_EXACT_BACKEND_RESOLUTION',
        'remedy_context':'SEMANTIC_DIAGNOSIS_ONCE_FULL_LEDGER_BOUND_IN_BACKEND',
        'target_order':'VALIDATED_NUMERIC_tN',
        'historical_reader':'STRICT_NUMERIC_REPLAY_COMPATIBLE'}


def _aliases(inventory,indices):
    return ({'P'+str(i).zfill(3):inventory.entries[i]['pair_id'] for i in indices},
        {'C'+str(i):c['claim_id'] for i,c in enumerate(inventory.projection['claims'])},
        {'O'+str(i):o['obligation_id'] for i,o in enumerate(inventory.projection.get('plan',{}).get('obligations',[]))})


def pair_binding(inventory,indices,registry):
    return digest({'version':VERSION,'original_binding':previous.pair_binding(inventory,indices,registry),
        'aliases':_aliases(inventory,indices)})


def pair_request(inventory,indices,registry):
    payload,schema=previous.pair_request(inventory,indices,registry)
    slots,claims,obligations=_aliases(inventory,indices)
    assigned=payload['pair_reference_execution']['assigned_pairs']
    rows=schema['properties']['pairs']['properties'];new_rows={}
    for slot,original in slots.items():
        row=deepcopy(rows[original]);props=row['properties']
        props.pop('claim_ids');props.pop('obligation_ids')
        props['claim_refs']=previous.refs_schema(claims)
        props['obligation_refs']=previous.refs_schema(obligations)
        row['required']=list(props);new_rows[slot]=row
    binding=pair_binding(inventory,indices,registry)
    payload['pair_reference_execution'].update(version=VERSION,binding=binding,
        assigned_pairs={slot:assigned[original] for slot,original in slots.items()},
        claim_refs=claims,obligation_refs=obligations)
    return payload,pairs._object({'request_binding_sha256':{'type':'string','enum':[binding]},
        'pairs':pairs._object(new_rows)})


def decode_pairs(inventory,indices,registry,raw):
    _,schema=pair_request(inventory,indices,registry)
    correctness._check(raw,schema)
    slots,claims,obligations=_aliases(inventory,indices)
    translated={}
    for slot,original in slots.items():
        row=deepcopy(raw['pairs'][slot])
        row['claim_ids']=[claims[ref] for ref in row.pop('claim_refs')]
        row['obligation_ids']=[obligations[ref] for ref in row.pop('obligation_refs')]
        translated[original]=row
    return previous.decode_pairs(inventory,indices,registry,{
        'request_binding_sha256':previous.pair_binding(inventory,indices,registry),'pairs':translated})


def assessment_request(diagnosis,envelope,registry):
    payload,schema=previous.assessment_request(diagnosis,envelope,registry)
    # assessment_payload already checks the diagnosis/ledger/envelope identities.
    # Its pair ledger is duplicated as an escaped string in validated_diagnosis;
    # raw batches, nonce and inventory are mechanical replay inputs, not another
    # source of semantic evidence. Keep every semantic observation explicitly.
    payload['validated_diagnosis']={
        'representation':'DECODED_SEMANTIC_DIAGNOSIS_V1',
        'contract_version':diagnosis.contract_version,'source_sha256':diagnosis.source_sha256,
        'diagnosis_sha256':envelope['diagnosis_sha256'],
        'observations':json.loads(diagnosis.raw_json),
        'context':json.loads(diagnosis.base_context_json),
        'scope':json.loads(diagnosis.scope_json),
        'input_bindings':json.loads(diagnosis.input_bindings_json)}
    return payload,schema
