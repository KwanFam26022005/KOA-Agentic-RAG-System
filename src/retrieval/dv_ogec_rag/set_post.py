"""Prospective lossless POST wire; original member readers/reducers stay intact.

An ordered code-owned domain plus a binary selector represents an unordered set.
The model still supplies every semantic judgment. No repair, retry or inference
from identifier existence occurs here. Archived array-wire receipts stay archived.
"""
from copy import deepcopy
import re
from . import member_post as previous, scoped_pairs as pairs, staged_post as staged
from .span_registry import digest, SpanRegistry

VERSION=previous.VERSION
WIRE_VERSION='e1.post-sets-required-slots-review-links-absence.v3'
PAIR_WIRE_VERSION=WIRE_VERSION
DIAGNOSIS_WIRE_VERSION=WIRE_VERSION
ASSESSMENT_WIRE_VERSION=WIRE_VERSION
PAIR_OPERATION=previous.PAIR_OPERATION
DIAGNOSIS_OPERATION=previous.DIAGNOSIS_OPERATION
ASSESSMENT_OPERATION=previous.ASSESSMENT_OPERATION
OPERATIONS=previous.OPERATIONS
checkpoint=previous.checkpoint
_SET_GUIDANCE=(
    ' Prospective set_reference_wire defines ordered domains by JSON path. '
    'For each such field return a binary STRING of exactly domain length: '
    'character i is 1 iff the ID at position i is selected, otherwise 0. '
    'Zero-based positions are code-owned; never output arrays or invent IDs. '
    'Respect nonempty/member/count limits. A zero-length domain uses the empty '
    'string. Selecting an ID never proves semantic support. Keep all semantic '
    'judgments, evidence provenance, scope and required qualifiers unchanged.')
PAIR_INSTRUCTION=previous.PAIR_INSTRUCTION+_SET_GUIDANCE
DIAGNOSIS_INSTRUCTION=previous.DIAGNOSIS_INSTRUCTION+_SET_GUIDANCE+(
    ' discrepancy_observations is now a closed object with code-owned I-index '
    'slots from diagnosis_slot_wire. Every required slot needs your full semantic '
    'record; never substitute a different slot or renumber them. Other slots '
    'may be null only when no finding is reported. Do not output issue_index; '
    'code binds that identity. Additional findings remain separately reportable. '
    'question_correctness.obligation_requirement_links uses the code-owned slots '
    'in obligation_review_wire. For each obligation return one binary string '
    'whose length equals your requirements array length, with bit i=1 exactly '
    'when requirement i is linked to that obligation. Each obligation must link '
    'at least one requirement; multiple links and requirements unrelated to a '
    'particular obligation are permitted. Do not put obligation_ids inside '
    'individual requirement records. These links are your semantic judgments; '
    'code never invents or repairs missing links.')
ASSESSMENT_INSTRUCTION=previous.ASSESSMENT_INSTRUCTION+_SET_GUIDANCE
_REFERENCE_FIELDS=frozenset(('claim_refs','obligation_refs','member_a_span_refs',
    'member_b_span_refs','resolution_span_ids','claim_ids','obligation_ids',
    'evidence_ids','evidence_span_ids','answer_span_ids','unaddressed_obligation_ids',
    'reviewed_evidence_ids','preserved_claim_ids','evidence_ids_set'))


class SetWireError(ValueError):
    def __init__(self,code):
        self.code=code
        super().__init__(code)


class _ImpossibleSelection(SetWireError):pass


def _evidence_keys(value,encode):
    """Encoded sets have a distinct field name from legacy array-registry fields."""
    old,new=('evidence_ids','evidence_ids_set') if encode else ('evidence_ids_set','evidence_ids')
    if isinstance(value,dict):return {(new if k==old else k):_evidence_keys(v,encode) for k,v in value.items()}
    if isinstance(value,list):return [_evidence_keys(v,encode) for v in value]
    return value


def _schema_evidence_keys(schema):
    result=deepcopy(schema)
    if 'properties' in result:
        result['properties']={('evidence_ids_set' if k=='evidence_ids' else k):_schema_evidence_keys(v)
            for k,v in result['properties'].items()}
        result['required']=list(result['properties'])
    if 'items' in result:result['items']=_schema_evidence_keys(result['items'])
    if 'anyOf' in result:result['anyOf']=[_schema_evidence_keys(s) for s in result['anyOf']]
    return result


def _compile_sets(schema,path=(),domains=None):
    domains={} if domains is None else domains
    result=deepcopy(schema)
    if 'anyOf' in result:
        branches=[]
        for branch in result['anyOf']:
            try:branches.append(_compile_sets(branch,path,domains))
            except _ImpossibleSelection:pass  # No legal unique set inhabits this branch.
        if not branches:raise _ImpossibleSelection('SET_WIRE_IMPOSSIBLE_CARDINALITY')
        result['anyOf']=branches
    elif result.get('type')=='object':
        result['properties']={k:_compile_sets(s,path+(k,),domains) for k,s in result['properties'].items()}
    elif result.get('type')=='array':
        item=result['items'];values=item.get('enum')
        if path and path[-1] in _REFERENCE_FIELDS and item.get('type')=='string' and (
                values is not None or result.get('maxItems')==0):
            values=list(values or [])
            if any(type(v) is not str for v in values) or len(set(values))!=len(values):
                raise SetWireError('SET_WIRE_DOMAIN_INVALID')
            key='/'.join(path)
            if key in domains and domains[key]!=values:raise SetWireError('SET_WIRE_AMBIGUOUS_DOMAIN')
            domains[key]=values
            n=len(values);lo=result.get('minItems',0);hi=min(result.get('maxItems',n),n)
            if not 0<=lo<=hi:raise _ImpossibleSelection('SET_WIRE_IMPOSSIBLE_CARDINALITY')
            pattern=('^[01]{'+str(n)+'}$' if lo==0 and hi==n else
                '^(?:'+'|'.join('0*'+'10*'*i for i in range(lo,hi+1))+')$')
            result={'type':'string','minLength':n,'maxLength':n,'pattern':pattern}
        else:result['items']=_compile_sets(item,path+('*',),domains)
    return result


def _translate_sets(value,domains,encode,path=()):
    key='/'.join(path)
    if key in domains:
        domain=domains[key]
        if encode:
            if type(value) is not list or any(type(v) is not str or v not in domain for v in value) or len(set(value))!=len(value):
                raise SetWireError('SET_WIRE_INVALID_OR_DUPLICATE_REFERENCE')
            return ''.join('1' if x in value else '0' for x in domain)
        if type(value) is not str or len(value)!=len(domain) or set(value)-{'0','1'}:
            raise SetWireError('SET_WIRE_INVALID_SELECTOR')
        return [x for x,bit in zip(domain,value) if bit=='1']
    if isinstance(value,dict):return {k:_translate_sets(v,domains,encode,path+(k,)) for k,v in value.items()}
    if isinstance(value,list):return [_translate_sets(v,domains,encode,path+('*',)) for v in value]
    return value


def validate(value,schema):
    """Closed local validator, including patterns/cardinality, also for fictional SDKs."""
    if 'anyOf' in schema:
        for s in schema['anyOf']:
            try:validate(value,s);return
            except ValueError:pass
        raise SetWireError('SET_WIRE_SCHEMA_INVALID')
    kind=schema['type']
    types={'object':dict,'array':list,'string':str,'integer':int,'number':float,'boolean':bool,'null':type(None)}
    if type(value) is not types[kind]:raise SetWireError('SET_WIRE_SCHEMA_INVALID')
    if 'enum' in schema and value not in schema['enum']:raise SetWireError('SET_WIRE_SCHEMA_INVALID')
    if kind=='object':
        if set(value)!=set(schema['properties']):raise SetWireError('SET_WIRE_CLOSED_RECORD_REQUIRED')
        for k,s in schema['properties'].items():validate(value[k],s)
    elif kind in ('array','string'):
        lo,hi=('minItems','maxItems') if kind=='array' else ('minLength','maxLength')
        if not schema.get(lo,0)<=len(value)<=schema.get(hi,float('inf')):raise SetWireError('SET_WIRE_LENGTH_INVALID')
        if kind=='array':
            for x in value:validate(x,schema['items'])
        elif 'pattern' in schema and re.fullmatch(schema['pattern'],value) is None:
            raise SetWireError('SET_WIRE_SELECTION_COUNT_INVALID')


def seal_request(payload,schema,stage):
    payload=deepcopy(payload);domains={};schema=_compile_sets(_schema_evidence_keys(schema),domains=domains)
    container='pair_reference_execution' if 'pair_reference_execution' in payload else 'reference_execution'
    old_binding=payload[container]['binding']
    binding=digest({'wire_version':WIRE_VERSION,'stage':stage,'previous_binding':old_binding,
        'schema':schema,'domains':domains,'diagnosis_slots':payload.get('diagnosis_slot_wire'),
        'obligation_review':payload.get('obligation_review_wire')})
    payload['set_reference_wire']={'version':WIRE_VERSION,'stage':stage,'domains':domains,
        'previous_binding':old_binding,'binding':binding}
    payload[container].update(binding=binding,set_wire_version=WIRE_VERSION)
    schema['properties']['request_binding_sha256']={'type':'string','enum':[binding]}
    schema['required']=list(schema['properties'])
    return payload,schema


def encode_model_response(payload,raw):
    """Test/fixture encoder. Actual provider decoding NEVER repairs array responses."""
    raw=deepcopy(raw)
    if 'obligation_review_wire' in payload:raw=encode_obligation_review(payload,raw)
    if 'diagnosis_slot_wire' in payload:
        slots=payload['diagnosis_slot_wire'];rows=raw.pop('discrepancy_observations')
        selected={}
        for row in rows:
            i=row['issue_index'];slot='I'+str(i)
            if slot not in slots['slots'] or slot in selected:raise SetWireError('SET_WIRE_UNKNOWN_OR_DUPLICATE_ISSUE')
            selected[slot]={k:v for k,v in row.items() if k!='issue_index'}
        if not set(slots['required_slots'])<=set(selected):raise SetWireError('SET_WIRE_BLOCKING_ISSUE_MISSING')
        raw['discrepancy_observations']={k:selected.get(k) for k in slots['slots']}
    result=_translate_sets(_evidence_keys(raw,True),payload['set_reference_wire']['domains'],True)
    result['request_binding_sha256']=payload['set_reference_wire']['binding']
    return result


def open_response(payload,schema,raw):
    validate(raw,schema)
    result=_evidence_keys(_translate_sets(raw,payload['set_reference_wire']['domains'],False),False)
    if 'obligation_review_wire' in payload:result=decode_obligation_review(payload,result)
    if 'diagnosis_slot_wire' in payload:
        result['discrepancy_observations']=[{'issue_index':index,**result['discrepancy_observations'][slot]}
            for slot,index in payload['diagnosis_slot_wire']['slots'].items()
            if result['discrepancy_observations'][slot] is not None]
    result['request_binding_sha256']=payload['set_reference_wire']['previous_binding']
    return result


def pair_request(inventory,indices,registry):
    return seal_request(*previous.pair_request(inventory,indices,registry),'pair')


def decode_pairs(inventory,indices,registry,raw):
    p,s=pair_request(inventory,indices,registry)
    return previous.decode_pairs(inventory,indices,registry,open_response(p,s,raw))


def diagnosis_request(ledger,context,source_sha256,registry):
    payload,schema=previous.diagnosis_request(ledger,context,source_sha256,registry)
    payload,schema=diagnosis_slots(payload,schema)
    payload,schema=require_obligation_review(payload,schema)
    schema=require_absence_review(schema)
    return seal_request(payload,schema,'diagnosis')


def require_absence_review(schema):
    """Encode the existing requirement invariant; do not infer absence or support.

    Keep identical ID domains in both branches so the lossless set compiler has
    one meaning per path. Apply after the obligation layout, before wire sealing.
    The unchanged semantic decoder still checks the complete current record.
    """
    schema=deepcopy(schema)
    requirements=schema['properties']['question_correctness']['properties']['requirements']
    original=requirements['items']
    refs=original['properties']['reviewed_evidence_ids']
    domain=refs['items'].get('enum',[])
    ordinary=deepcopy(original)
    ordinary['properties']['uses_bounded_snapshot_absence']['enum']=[False]
    ordinary['properties']['reviewed_evidence_ids'].update(minItems=0,maxItems=0)
    branches=[ordinary]
    if domain:
        absence=deepcopy(original)
        for name in ('uses_bounded_snapshot_absence','reports_missing_information',
                     'missing_information_answers_question'):
            absence['properties'][name]['enum']=[True]
        absence['properties']['reviewed_evidence_ids'].update(minItems=len(domain),maxItems=len(domain))
        branches.append(absence)
    requirements['items']={'anyOf':branches}
    return schema


def require_obligation_review(payload,schema):
    """Same coverage relation, transposed so each required obligation has a field."""
    payload,schema=deepcopy(payload),deepcopy(schema)
    domain=[o['obligation_id'] for o in payload.get('plan',{}).get('obligations',[])]
    slots={'O'+str(i):oid for i,oid in enumerate(domain)}
    review=schema['properties']['question_correctness']['properties']
    requirements=review['requirements'];requirements['minItems']=1
    requirements['items']['properties'].pop('obligation_ids')
    requirements['items']['required']=list(requirements['items']['properties'])
    review['obligation_requirement_links']=pairs._object({slot:{'type':'string','minLength':1,
        'pattern':'^0*1[01]*$'} for slot in slots})
    schema['properties']['question_correctness']['required']=list(review)
    payload['obligation_review_wire']={'slots':slots,'indexing':'ZERO_BASED_REQUIREMENT_ORDER',
        'coverage':'AT_LEAST_ONE_EXPLICIT_LINK_PER_PLAN_OBLIGATION'}
    return payload,schema


def encode_obligation_review(payload,raw):
    """Fictional/replay encoder only; a missing semantic link is rejected, not filled."""
    raw=deepcopy(raw);review=raw['question_correctness'];requirements=review['requirements']
    slots=payload['obligation_review_wire']['slots'];domain=set(slots.values())
    if not requirements:raise SetWireError('SET_WIRE_QUESTION_REQUIREMENTS_MISSING')
    for req in requirements:
        ids=req.get('obligation_ids')
        if type(ids) is not list or len(ids)!=len(set(ids)) or not set(ids)<=domain:
            raise SetWireError('SET_WIRE_INVALID_REVIEW_OBLIGATION_REFERENCE')
    links={slot:''.join('1' if oid in req['obligation_ids'] else '0' for req in requirements)
        for slot,oid in slots.items()}
    if any('1' not in mask for mask in links.values()):
        raise SetWireError('SET_WIRE_QUESTION_REVIEW_DROPPED_PLAN_REQUIREMENT')
    for req in requirements:req.pop('obligation_ids')
    review['obligation_requirement_links']=links
    return raw


def decode_obligation_review(payload,raw):
    result=deepcopy(raw);review=result['question_correctness'];requirements=review['requirements']
    slots=payload['obligation_review_wire']['slots'];links=review.pop('obligation_requirement_links')
    if set(links)!=set(slots):raise SetWireError('SET_WIRE_REVIEW_OBLIGATION_SLOTS_INVALID')
    if not requirements:raise SetWireError('SET_WIRE_QUESTION_REQUIREMENTS_MISSING')
    for mask in links.values():
        if type(mask) is not str or len(mask)!=len(requirements) or set(mask)-{'0','1'} or '1' not in mask:
            raise SetWireError('SET_WIRE_REVIEW_LINK_LENGTH_OR_COVERAGE_INVALID')
    for i,req in enumerate(requirements):
        req['obligation_ids']=[oid for slot,oid in slots.items() if links[slot][i]=='1']
    return result


def diagnosis_slots(payload,schema):
    """Transform a code-owned request; runtime always rebuilds it from the ledger."""
    payload,schema=deepcopy(payload),deepcopy(schema)
    known={row['issue_index']:row['discrepancy_id'] for row in payload['diagnosis_contract']['known_issue_registry']}
    required={t['target_id'] for t in payload['pair_acceptance_constraints']['revision_targets'] if t['kind']=='discrepancy'}
    if not required<=set(known.values()):raise SetWireError('SET_WIRE_REQUIRED_ISSUE_NOT_IN_CATALOG')
    issue=deepcopy(schema['properties']['discrepancy_observations']['items'])
    issue['properties'].pop('issue_index');issue['required']=list(issue['properties'])
    slots={'I'+str(i):i for i in sorted(known)}
    required_slots=[slot for slot,i in slots.items() if known[i] in required]
    schema['properties']['discrepancy_observations']=pairs._object({slot:deepcopy(issue) if slot in required_slots
        else {'anyOf':[deepcopy(issue),{'type':'null'}]} for slot in slots})
    payload['diagnosis_slot_wire']={'slots':slots,'required_slots':required_slots}
    return payload,schema


def decode_diagnosis(ledger,context,source_sha256,registry,raw):
    p,s=diagnosis_request(ledger,context,source_sha256,registry)
    return previous.decode_diagnosis(ledger,context,source_sha256,registry,open_response(p,s,raw))


def assessment_request(diagnosis,envelope,registry):
    return seal_request(*previous.assessment_request(diagnosis,envelope,registry),'remedies')


def decode_assessment(diagnosis,envelope,registry,raw):
    p,s=assessment_request(diagnosis,envelope,registry)
    return previous.decode_assessment(diagnosis,envelope,registry,open_response(p,s,raw))


def contract():
    return {**previous.contract(),'prospective_wire':WIRE_VERSION,
        'reference_sets':'REQUEST_BOUND_BINARY_SELECTORS_NO_REPETITIONS',
        'diagnosis_coverage':'CODE_OWNED_REQUIRED_BLOCKING_SLOTS',
        'absence_review':'DISJOINT_DECLARATIONS_EMPTY_OR_FULL_ELIGIBLE_SNAPSHOT_UNCHANGED_SEMANTICS',
        'legacy_array_reader':'EXPLICIT_UNCHANGED_MEMBER_POST'}
