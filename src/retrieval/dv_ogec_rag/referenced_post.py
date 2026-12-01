"""Prospective span-reference wire adapter to unchanged pair/correctness reducers.

The original historical validators remain available byte for byte. This adapter
owns no policy decision, retrieval, retry, clinical heuristic or gold scoring.
"""
from copy import deepcopy
from . import scoped_pairs as pairs, staged_post as staged
from .span_registry import SpanRegistry, unique_refs, digest
from . import answer_correctness as correctness

VERSION='e1.reference-grounded-staged-post.v2'
PAIR_OPERATION='post_verifier_pair_refs'
DIAGNOSIS_OPERATION='post_verifier_diagnosis_refs'
ASSESSMENT_OPERATION='post_verifier_remedies_refs'
OPERATIONS=(PAIR_OPERATION,DIAGNOSIS_OPERATION,ASSESSMENT_OPERATION)

REFERENCE_INSTRUCTION=(
    ' Use only code-supplied span IDs from span_registry. Do not reproduce quotes, '
    'answer text or offsets in reference fields. IDs resolve exact original Unicode '
    'and citation-bearing text; no text repair is performed. A valid reference proves '
    'provenance only, NEVER support, applicability, comparability or correctness. '
    'Assess those semantic judgments independently for each current claim and '
    'requirement. Reject unsupported claims even when their evidence span IDs exist. '
    'Select a narrow relevant span or multiple complementary spans, retaining all '
    'scope qualifiers required for the semantic judgment. Never substitute a '
    'similar evidence unit for an assigned pair member. References are unique sets.'
    ' Retained comparison-only spans may describe an exact assigned pair member, '
    'but are NEVER eligible support, conflict-resolution, diagnosis or remedy witnesses.'
)
PAIR_INSTRUCTION=(
    'Act as the shared atomic POST pairwise verifier. Return one explicit semantic '
    'record in each code-supplied pair slot, with the existing semantic labels. '
    'Assess every assigned unordered evidence pair. Relation spans must cover '
    'BOTH exact pair members; resolution spans may reference another eligible '
    'current source when it genuinely resolves the conflict. Claim and obligation '
    'IDs select the actual acceptance scope, never positional indices. '
    # Reuse the frozen semantic guidance, omitting only legacy wire instructions.
    + pairs.PAIR_INSTRUCTION.split('Return one compact column record')[0]
    + pairs.PAIR_INSTRUCTION.split('Apply this conceptual order:',1)[1].split('Select exact quotes copied',1)[0]
    + REFERENCE_INSTRUCTION +
    ' Return at most four relation span references and two resolution span '
    'references, with a rationale of at most 160 characters. No omitted pairs, '
    'invented evidence, changed claim-support judgments or workflow decisions.'
)
DIAGNOSIS_INSTRUCTION=staged.DIAGNOSIS_INSTRUCTION+REFERENCE_INSTRUCTION
ASSESSMENT_INSTRUCTION=staged.ASSESSMENT_INSTRUCTION+REFERENCE_INSTRUCTION


def contract():
    return {'version':VERSION,'registry':'e1.immutable-span-registry.v1',
        'semantic_reducers':staged.contract(),'pair_representation':'ONE_CODE_ASSIGNED_SLOT_PER_PAIR',
        'provenance':'EXACT_IMMUTABLE_SOURCE_AND_CURRENT_ANSWER_NO_FUZZY_MATCHING',
        'semantic_support':'MODEL_ASSESSED_NOT_PROVED_BY_IDENTIFIERS',
        'historical_reader':'UNCHANGED','scope':'IDENTICAL_FULL_GENERIC_EXPLORATORY_DEV'}


def refs_schema(values,maximum=None):
    values=list(values)
    result={'type':'array','items':{'type':'string','enum':values} if values else {'type':'string'}}
    if not values:result['maxItems']=0
    elif maximum is not None:result['maxItems']=maximum
    return result


# Explicit public codes from the frozen correctness guard. Keeping the allowlist
# in this adapter preserves the exact historical validator bytes and prevents
# arbitrary exception/model text from being promoted to diagnostic identifiers.
_CORRECTNESS_VIOLATIONS=frozenset('m1e_'+name for name in (
    'closed_record_required','array_required','primitive_type','unknown_value',
    'unknown_or_duplicate_reference','empty_required_text','invalid_ineligible_or_duplicate_witness',
    'invalid_input_bindings','invalid_code_scope','question_requirements_missing',
    'duplicate_or_unanchored_requirement','answer_span_not_current','absence_without_bounded_coverage',
    'unused_absence_coverage','question_review_dropped_plan_requirement','unresolvable_revision_target',
    'unknown_stale_or_duplicate_remedy_target','remedy_dropped_target_question_requirement',
    'empty_unresolved_issue','material_target_missing_remedy_assessment','base_request_binding_mismatch',
    'wrong_contract','canonical_result_tampered','stale_question','stale_plan','stale_memory',
    'stale_answer','stale_claims','stale_source_policy','stale_answer_projection',
    'stale_question_projection','stale_plan_constraints','code_scope_or_binding_tampered',
    'closed_receipt_required','receipt_tampered','revision_not_justified'))


def checkpoint(stage,function,*args):
    """Retain safe structural rejection codes without serializing model text."""
    try:return function(*args)
    except ValueError as exc:
        code=((str(exc) if isinstance(exc,correctness.PostDecisionContractError)
               and str(exc) in _CORRECTNESS_VIOLATIONS else None)
              or getattr(exc,'violation',None)
              or (str(exc) if str(exc).startswith('SPAN_') else getattr(exc,'code','reference_contract_invalid')))
        raise staged.StagedPostContractError('span_'+stage,code) from None


def pair_binding(inventory,indices,registry):
    return digest({'version':VERSION,'inventory':inventory.binding(indices),'registry':registry.binding})


def pair_request(inventory,indices,registry):
    assigned={entry['pair_id']:entry for i in indices for entry in [inventory.entries[i]]}
    claims=[c['claim_id'] for c in inventory.projection['claims']]
    obligations=[o['obligation_id'] for o in inventory.projection.get('plan',{}).get('obligations',[])]
    rows={}
    for identifier,entry in assigned.items():
        rows[identifier]=pairs._object({
            **{k:{'type':'string','enum':list(v)} for k,v in pairs.CODEBOOK.items()},
            'claim_ids':refs_schema(claims),'obligation_ids':refs_schema(obligations),
            'relation_span_ids':refs_schema([s['span_id'] for s in registry.comparison_spans if s['evidence_id'] in entry['evidence_ids']],4),
            'resolution_span_ids':refs_schema([s['span_id'] for s in registry.evidence_spans],2),
            'rationale':{'type':'string','minLength':1,'maxLength':160}})
    binding=pair_binding(inventory,indices,registry)
    payload={**inventory.projection,'span_registry':registry.payload(),
        'pair_reference_execution':{'version':VERSION,'binding':binding,'assigned_pairs':assigned,
            'semantic_definitions':pairs.SEMANTIC_DEFINITIONS}}
    return payload,pairs._object({'request_binding_sha256':{'type':'string','enum':[binding]},'pairs':pairs._object(rows)})


def decode_pairs(inventory,indices,registry,raw):
    pairs._closed(raw,('request_binding_sha256','pairs'))
    if raw['request_binding_sha256']!=pair_binding(inventory,indices,registry):
        raise ValueError('SPAN_PAIR_REQUEST_BINDING_MISMATCH')
    assigned={inventory.entries[i]['pair_id']:inventory.entries[i] for i in indices}
    pairs._closed(raw['pairs'],assigned)
    spans=[];scopes=[];rationales=[]
    columns={k+'_codes':[] for k in pairs.CODEBOOK}
    columns.update(pair_indices=[],scope_indices=[],rationale_indices=[],relation_span_indices=[],resolution_span_indices=[])
    claim_ids=[c['claim_id'] for c in inventory.projection['claims']]
    obligation_ids=[o['obligation_id'] for o in inventory.projection.get('plan',{}).get('obligations',[])]
    for identifier,entry in assigned.items():
        row=raw['pairs'][identifier]
        pairs._closed(row,(*pairs.CODEBOOK,'claim_ids','obligation_ids','relation_span_ids','resolution_span_ids','rationale'))
        unique_refs(row['claim_ids'],claim_ids);unique_refs(row['obligation_ids'],obligation_ids)
        for field,values in pairs.CODEBOOK.items():
            if row[field] not in values:raise ValueError('SPAN_INVALID_SEMANTIC_LABEL')
            columns[field+'_codes'].append(values.index(row[field]))
        columns['pair_indices'].append(entry['pair_index']);columns['scope_indices'].append(len(scopes));columns['rationale_indices'].append(len(rationales))
        scopes.append({'claim_indices':[claim_ids.index(c) for c in row['claim_ids']],
                       'obligation_indices':[obligation_ids.index(o) for o in row['obligation_ids']]})
        rationales.append(row['rationale'])
        for kind,allowed in [('relation',set(entry['evidence_ids'])),('resolution',None)]:
            witnesses=registry.resolve_evidence_ids(row[kind+'_span_ids'],allowed_evidence=allowed,
                pair_relation=kind=='relation');selected=[]
            for witness in witnesses:
                if witness not in spans:spans.append(witness)
                selected.append(spans.index(witness))
            columns[kind+'_span_indices'].append(selected)
    legacy={'contract_version':pairs.PAIR_VERSION,'request_binding_sha256':inventory.binding(indices),
        'pair_count':len(indices),'source_spans':spans,'scope_pool':scopes,'rationale_pool':rationales,'columns':columns}
    pairs.decode_batch(inventory,indices,legacy)  # Semantic coherence remains mandatory.
    return legacy


def _binding(stage,ledger,registry,identity):
    return digest({'version':VERSION,'stage':stage,'ledger':ledger,'registry':registry.binding,'identity':identity})


def diagnosis_request(ledger,context,source_sha256,registry):
    schema=deepcopy(staged.diagnosis_schema(ledger,context))
    props=schema['properties']
    for row in props['claim_observations']['properties'].values():
        item=row['properties'];item.pop('evidence_ids')
        item['evidence_span_ids']=refs_schema(s['span_id'] for s in registry.evidence_spans)
        row['required']=list(item)
    req=props['question_correctness']['properties']['requirements']['items'];item=req['properties']
    for field in ('question_span','answer_spans','witnesses'):item.pop(field)
    item['question_span_id']={'type':'string','enum':[s['span_id'] for s in registry.question_spans]}
    item['answer_span_ids']=refs_schema(s['span_id'] for s in registry.answer_spans)
    item['evidence_span_ids']=refs_schema(s['span_id'] for s in registry.evidence_spans)
    req['required']=list(item)
    binding=_binding('diagnosis',ledger,registry,source_sha256)
    props['request_binding_sha256']={'type':'string','enum':[binding]};schema['required']=list(props)
    payload={**staged.diagnosis_payload(ledger,context,source_sha256),
        'span_registry':registry.payload(),'reference_execution':{'version':VERSION,'binding':binding,'operation':DIAGNOSIS_OPERATION}}
    return payload,schema


def decode_diagnosis(ledger,context,source_sha256,registry,raw):
    _,schema=diagnosis_request(ledger,context,source_sha256,registry)
    correctness._check(raw,schema)
    if raw['request_binding_sha256']!=_binding('diagnosis',ledger,registry,source_sha256):
        raise ValueError('SPAN_DIAGNOSIS_REQUEST_BINDING_MISMATCH')
    result=deepcopy(raw);result.pop('request_binding_sha256')
    for row in result['claim_observations'].values():
        witnesses=registry.resolve_evidence_ids(row.pop('evidence_span_ids'))
        row['evidence_ids']=list(dict.fromkeys(w['evidence_id'] for w in witnesses))
    for row in result['question_correctness']['requirements']:
        row['question_span']=registry.resolve_question(row.pop('question_span_id'))
        row['answer_spans']=registry.resolve_answer_ids(row.pop('answer_span_ids'))
        row['witnesses']=registry.resolve_evidence_ids(row.pop('evidence_span_ids'))
    correctness._check(result,staged.diagnosis_schema(ledger,context))
    correctness.validate_requirements(result['question_correctness'],ledger['projection'],
        set(context.eligible_evidence_ids),context.obligation_ids)
    return result


def assessment_request(diagnosis,envelope,registry):
    schema=deepcopy(staged.assessment_schema(envelope))
    for row in schema['properties']['assessments']['properties'].values():
        item=row['properties'];item.pop('witnesses')
        item['evidence_span_ids']=refs_schema(s['span_id'] for s in registry.evidence_spans)
        row['required']=list(item)
    binding=_binding('remedies',json_ledger(diagnosis),registry,envelope)
    schema['properties']['request_binding_sha256']={'type':'string','enum':[binding]}
    schema['required']=list(schema['properties'])
    return {**staged.assessment_payload(diagnosis,envelope),'span_registry':registry.payload(),
        'reference_execution':{'version':VERSION,'binding':binding,'operation':ASSESSMENT_OPERATION}},schema


def json_ledger(diagnosis):
    import json
    return json.loads(diagnosis.pair_coverage_json)


def decode_assessment(diagnosis,envelope,registry,raw):
    _,schema=assessment_request(diagnosis,envelope,registry)
    correctness._check(raw,schema)
    if raw['request_binding_sha256']!=_binding('remedies',json_ledger(diagnosis),registry,envelope):
        raise ValueError('SPAN_REMEDY_REQUEST_BINDING_MISMATCH')
    result=deepcopy(raw);result.pop('request_binding_sha256')
    for row in result['assessments'].values():
        row['witnesses']=registry.resolve_evidence_ids(row.pop('evidence_span_ids'))
    correctness._check(result,staged.assessment_schema(envelope))
    return result
