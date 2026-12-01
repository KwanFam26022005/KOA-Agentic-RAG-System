"""Prospective M4 wire only; v3 readers and scientific reducers are unchanged."""
from copy import deepcopy
from . import compact_post as v3, referenced_post as refs, scoped_pairs as pairs
from . import answer_correctness as correctness
from .span_registry import SpanRegistry, digest

VERSION = 'e1.member-bound-staged-post.v4'
LEGACY_PAIR_WIRE_VERSION = 'e1.member-pair-wire.per-member.v1'
PAIR_WIRE_VERSION = 'e1.member-pair-wire.joint-bound.v2'
PAIR_OPERATION = refs.PAIR_OPERATION
DIAGNOSIS_OPERATION = refs.DIAGNOSIS_OPERATION
ASSESSMENT_OPERATION = refs.ASSESSMENT_OPERATION
OPERATIONS = refs.OPERATIONS
checkpoint = refs.checkpoint
decode_legacy_diagnosis = refs.decode_diagnosis
decode_assessment = refs.decode_assessment
DIAGNOSIS_WIRE_VERSION = 'e1.diagnosis-id-aliases.v1'
DIAGNOSIS_INSTRUCTION = refs.DIAGNOSIS_INSTRUCTION + (
    ' Identity aliases are code-owned and resolve through diagnosis_identity_aliases. '
    'Use the supplied aliases exactly; never invent or mix original IDs. '
    'known_issue_registry is a catalog of eligible issue identities, NOT a checklist '
    'requiring a discrepancy row for every pair. Report every anchored blocking '
    'issue and hard constraint, and every genuine nonblocking or indeterminate '
    'finding; do not echo catalog entries without a semantic finding. '
    'Keep rationales concise without dropping necessary clinical qualifiers.')
PAIR_INSTRUCTION = v3.PAIR_INSTRUCTION + (
    ' For each assigned pair choose member_a_span_refs ONLY from member A and '
    'member_b_span_refs ONLY from member B. Both nonempty, including scope_excluded. '
    'Their combined maximum is four spans. Claim and obligation references are '
    'sets: never repeat an identifier. Provenance does not prove semantic support.')
PAIR_INSTRUCTION += (
    ' Never repeat a span ID within member_a_span_refs, member_b_span_refs or '
    'resolution_span_ids. Each array is a unique set; do not pad it by repeating '
    'a selected span. Duplicate, unknown or wrong-member references are rejected.')
ASSESSMENT_INSTRUCTION = v3.ASSESSMENT_INSTRUCTION + (
    ' target_envelope.registry_refs resolves each original registry identity through '
    'a section/index into the supplied semantic records. No evidence or comparison '
    'is removed. Resolve these references before judging each original target.')


class MemberReferenceError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def diagnosis_aliases(context):
    """Injective code-owned identity map; no text, evidence or judgment is removed."""
    groups=(('CL',context.claim_ids),('EV',context.memory_ids),('OB',context.obligation_ids))
    result={}
    for prefix,values in groups:
        for i,value in enumerate(values):
            if value in result:
                raise ValueError('DIAGNOSIS_IDENTITY_DOMAIN_COLLISION')
            result[value]=prefix+str(i)
    if set(result)&set(result.values()):
        raise ValueError('DIAGNOSIS_ALIAS_IDENTITY_COLLISION')
    return result


def translate_diagnosis_ids(value,mapping):
    """Lossless exact-value substitution; never substring-rewrite source text."""
    if isinstance(value,dict):return {k:translate_diagnosis_ids(v,mapping) for k,v in value.items()}
    if isinstance(value,list):return [translate_diagnosis_ids(v,mapping) for v in value]
    if isinstance(value,str):return mapping.get(value,value)
    return value


def diagnosis_request(ledger,context,source_sha256,registry):
    payload,schema=refs.diagnosis_request(ledger,context,source_sha256,registry)
    aliases=diagnosis_aliases(context)
    # Reject any pre-existing literal that would make inverse translation ambiguous.
    def literals(value):
        if isinstance(value,dict):
            for child in value.values():yield from literals(child)
        elif isinstance(value,list):
            for child in value:yield from literals(child)
        elif isinstance(value,str):yield value
    if set(aliases.values())&set(literals(payload)):
        raise ValueError('DIAGNOSIS_ALIAS_LITERAL_COLLISION')
    binding=digest({'wire_version':DIAGNOSIS_WIRE_VERSION,
        'legacy_binding':payload['reference_execution']['binding'],'aliases':aliases})
    payload=translate_diagnosis_ids(payload,aliases)
    schema=translate_diagnosis_ids(schema,aliases)
    payload['diagnosis_identity_aliases']={v:k for k,v in aliases.items()}
    payload['reference_execution'].update(wire_version=DIAGNOSIS_WIRE_VERSION,binding=binding)
    schema['properties']['request_binding_sha256']['enum']=[binding]
    schema['properties']['discrepancy_observations']['maxItems']=len(refs.staged._known_ids(ledger,context))
    return payload,schema


def decode_diagnosis(ledger,context,source_sha256,registry,raw):
    payload,schema=diagnosis_request(ledger,context,source_sha256,registry)
    correctness._check(raw,schema)
    if raw.get('request_binding_sha256')!=payload['reference_execution']['binding']:
        raise ValueError('SPAN_DIAGNOSIS_REQUEST_BINDING_MISMATCH')
    result=translate_diagnosis_ids(raw,{v:k for k,v in diagnosis_aliases(context).items()})
    original,_=refs.diagnosis_request(ledger,context,source_sha256,registry)
    result['request_binding_sha256']=original['reference_execution']['binding']
    return refs.decode_diagnosis(ledger,context,source_sha256,registry,result)


def contract():
    return {**v3.contract(), 'version': VERSION,
        'pair_representation': 'EXACT_MEMBER_A_AND_MEMBER_B_REFERENCES',
        'diagnosis_wire': DIAGNOSIS_WIRE_VERSION,
        'diagnosis_capacity': '8192_CEILING_NO_RETRY_NO_INCOMPLETE_REPAIR',
        'remedy_context': 'LOSSLESS_REGISTRY_REFERENCES_V1',
        'remedy_capacity': '4096_UP_TO_8_TARGETS_OTHERWISE_8192_CEILING_NO_RETRY'}


def legacy_pair_request(inventory, indices, registry):
    """Original v4 request bytes/identity for explicitly selected historical replay."""
    payload, schema = v3.pair_request(inventory, indices, registry)
    binding = digest({'version': VERSION, 'v3_binding': payload['pair_reference_execution']['binding']})
    for slot, entry in payload['pair_reference_execution']['assigned_pairs'].items():
        row = schema['properties']['pairs']['properties'][slot]
        row['properties'].pop('relation_span_ids')
        for label, eid in zip(('a', 'b'), entry['evidence_ids']):
            choices = [s['span_id'] for s in registry.comparison_spans if s['evidence_id'] == eid]
            row['properties']['member_'+label+'_span_refs'] = {**refs.refs_schema(choices, 3), 'minItems': 1}
        row['required'] = list(row['properties'])
    payload['pair_reference_execution'].update(version=VERSION, binding=binding)
    schema['properties']['request_binding_sha256']['enum'] = [binding]
    return payload, schema


def joint_span_schema(schema):
    """Encode precisely the original nonempty A+B<=4 domain, including 1+3/3+1."""
    result = deepcopy(schema)
    for slot, row in result['properties']['pairs']['properties'].items():
        branches = []
        for a_count in (1, 2, 3):
            branch = deepcopy(row)
            branch['properties']['member_a_span_refs'].update(minItems=a_count, maxItems=a_count)
            branch['properties']['member_b_span_refs'].update(minItems=1, maxItems=4-a_count)
            branches.append(branch)
        result['properties']['pairs']['properties'][slot] = {'anyOf': branches}
    return result


def pair_request(inventory, indices, registry):
    payload, schema = legacy_pair_request(inventory, indices, registry)
    binding = digest({'wire_version': PAIR_WIRE_VERSION,
        'original_binding': payload['pair_reference_execution']['binding']})
    payload['pair_reference_execution'].update(wire_version=PAIR_WIRE_VERSION, binding=binding)
    schema['properties']['request_binding_sha256']['enum'] = [binding]
    return payload, joint_span_schema(schema)


def validate_pair_wire(value, schema):
    """Validate the closed pair vocabulary locally, without changing old readers."""
    if 'anyOf' in schema:
        for branch in schema['anyOf']:
            try:
                validate_pair_wire(value, branch)
                return
            except MemberReferenceError:
                pass
        raise MemberReferenceError('PAIR_WIRE_SCHEMA_INVALID')
    kind = schema['type']
    if type(value) is not {'object': dict, 'array': list, 'string': str}[kind]:
        raise MemberReferenceError('PAIR_WIRE_SCHEMA_INVALID')
    if 'enum' in schema and value not in schema['enum']:
        raise MemberReferenceError('PAIR_WIRE_SCHEMA_INVALID')
    if kind == 'object':
        if set(value) != set(schema['properties']):
            raise MemberReferenceError('PAIR_WIRE_SCHEMA_INVALID')
        for key, item in value.items():
            validate_pair_wire(item, schema['properties'][key])
    elif kind in {'array', 'string'}:
        minimum, maximum = ('minItems', 'maxItems') if kind == 'array' else ('minLength', 'maxLength')
        if not schema.get(minimum, 0) <= len(value) <= schema.get(maximum, float('inf')):
            raise MemberReferenceError('PAIR_WIRE_SCHEMA_INVALID')
        if kind == 'array':
            for item in value:
                validate_pair_wire(item, schema['items'])


def decode_pairs(inventory, indices, registry, raw, *, wire_version=PAIR_WIRE_VERSION):
    if wire_version not in {PAIR_WIRE_VERSION, LEGACY_PAIR_WIRE_VERSION}:
        raise MemberReferenceError('UNKNOWN_PAIR_WIRE_VERSION')
    legacy = wire_version == LEGACY_PAIR_WIRE_VERSION
    payload, schema = (legacy_pair_request if legacy else pair_request)(inventory, indices, registry)
    pairs._closed(raw, ('request_binding_sha256', 'pairs'))
    pairs._closed(raw['pairs'], payload['pair_reference_execution']['assigned_pairs'])
    translated = deepcopy(raw)
    for slot, entry in payload['pair_reference_execution']['assigned_pairs'].items():
        row = translated['pairs'][slot]
        for field, code in [('claim_refs', 'DUPLICATE_CLAIM_REFERENCE'),
                            ('obligation_refs', 'DUPLICATE_OBLIGATION_REFERENCE')]:
            values = row.get(field)
            if type(values) is list and all(isinstance(x,str) for x in values) and len(set(values)) != len(values):
                raise MemberReferenceError(code)
        combined = []
        for label, eid in zip(('a', 'b'), entry['evidence_ids']):
            values = row.pop('member_'+label+'_span_refs', None)
            if type(values) is not list or not values:
                raise MemberReferenceError('PAIR_MEMBER_NOT_GROUNDED')
            for value in values:
                if not isinstance(value,str) or value not in registry._records:
                    raise MemberReferenceError('UNKNOWN_SPAN_REFERENCE')
                record = registry._resolve(value, 'evidence')
                if record['evidence_id'] != eid:
                    raise MemberReferenceError('PAIR_MEMBER_NOT_GROUNDED')
            registry.resolve_evidence_ids(values, allowed_evidence={eid}, pair_relation=True)
            combined.extend(values)
        if len(combined) > 4:
            raise MemberReferenceError('PAIR_RELATION_SPAN_LIMIT_EXCEEDED')
        row['relation_span_ids'] = combined
    (correctness._check if legacy else validate_pair_wire)(raw, schema)
    translated['request_binding_sha256'] = v3.pair_binding(inventory, indices, registry)
    return v3.decode_pairs(inventory, indices, registry, translated)


def _sections(payload):
    return {'answer': [payload['answer']], 'claims': payload['claims'],
        'obligations': payload.get('plan', {}).get('obligations', []),
        'complete_grounded_pair_observations': payload['complete_grounded_pair_observations']}


def compact_assessment_payload(original):
    payload = deepcopy(original)
    registries = payload['target_envelope'].pop('registries')
    sections = _sections(payload)
    sections['additional_registry_records'] = []
    references = {}
    for kind, records in registries.items():
        references[kind] = {}
        for identity, record in records.items():
            found = next(({'section': section, 'index': i}
                for section, items in sections.items() for i, item in enumerate(items) if item == record), None)
            if found is None:
                found = {'section':'additional_registry_records', 'index':len(sections['additional_registry_records'])}
                sections['additional_registry_records'].append(record)
            references[kind][identity] = found
    payload['target_envelope'].update(registry_refs=references, registries_sha256=digest(registries))
    payload['additional_registry_records'] = sections['additional_registry_records']
    payload['payload_encoding'] = VERSION
    return payload


def expand_assessment_payload(compact):
    payload = deepcopy(compact)
    if payload.pop('payload_encoding', None) != VERSION:
        raise ValueError('M4_PAYLOAD_ENCODING_INVALID')
    sections = _sections(payload)
    sections['additional_registry_records'] = payload.pop('additional_registry_records')
    envelope = payload['target_envelope']
    references = envelope.pop('registry_refs')
    expected = envelope.pop('registries_sha256')
    registries = {}
    for kind, records in references.items():
        registries[kind] = {}
        for identity, reference in records.items():
            pairs._closed(reference, ('section', 'index'))
            section, i = reference['section'], reference['index']
            if section not in sections or type(i) is not int or not 0 <= i < len(sections[section]):
                raise ValueError('M4_REGISTRY_REFERENCE_INVALID')
            registries[kind][identity] = deepcopy(sections[section][i])
    if digest(registries) != expected:
        raise ValueError('M4_REGISTRY_CONTENT_TAMPERED')
    envelope['registries'] = registries
    return payload


def assessment_request(diagnosis, envelope, registry):
    payload, schema = v3.assessment_request(diagnosis, envelope, registry)
    compact = compact_assessment_payload(payload)
    if expand_assessment_payload(compact) != payload:
        raise ValueError('M4_PAYLOAD_NOT_LOSSLESS')
    return compact, schema


def remedies_output_limit(payload, ceiling):
    """Observed <=8 targets fit 4096; 11/19 did not. Not a fit guarantee."""
    count = len(payload['target_envelope']['targets'])
    return min(ceiling, 4096 if count <= 8 else 8192)
