"""Prospective structural POST grammar over unchanged scientific reducers.

Model judgments are never repaired. The old set/member/reference readers remain
the authority for semantic reduction and explicitly selected historical replay.
"""
from collections import defaultdict
from copy import deepcopy
from functools import lru_cache
from itertools import product
import re
import sys

from . import set_post as previous, scoped_pairs as pairs
from .span_registry import SpanRegistry, digest

VERSION=previous.VERSION
WIRE_VERSION='e1.post-coherent-labels-anchored-issues.v4'
PAIR_WIRE_VERSION=DIAGNOSIS_WIRE_VERSION=ASSESSMENT_WIRE_VERSION=WIRE_VERSION
PAIR_OPERATION=previous.PAIR_OPERATION
DIAGNOSIS_OPERATION=previous.DIAGNOSIS_OPERATION
ASSESSMENT_OPERATION=previous.ASSESSMENT_OPERATION
OPERATIONS=previous.OPERATIONS
checkpoint=previous.checkpoint
PAIR_INSTRUCTION=previous.PAIR_INSTRUCTION+(
    ' Put the same seven semantic labels inside semantic_judgment. Select one '
    'legal combination from the supplied grammar: evaluated comparisons require '
    'an actual comparability judgment; scope_excluded retains its separate '
    'unassessed relation. Relevance remains independent of a real conflict. '
    'The grammar expresses existing structural rules, never clinical truth.')
DIAGNOSIS_INSTRUCTION=previous.DIAGNOSIS_INSTRUCTION+(
    ' Every non-null issue record must explicitly identify at least one affected '
    'claim or obligation. This includes mandatory I-slots and additional issues. '
    'Select the real semantic scope from current inputs; do not invent anchors. '
    'Optional slots may remain null only under their existing no-finding rule.')
ASSESSMENT_INSTRUCTION=previous.ASSESSMENT_INSTRUCTION
LABELS=tuple(pairs.CODEBOOK)


def select_wire(version=None):
    if version in (None,previous.WIRE_VERSION):return previous
    if version==WIRE_VERSION:return sys.modules[__name__]
    if version=='e1.post-obligation-issue-registry.v5':
        from . import registered_post
        return registered_post
    if version=='e1.post-support-witness-coherence.v6':
        from . import witness_post
        return witness_post
    raise ValueError('UNKNOWN_POST_OUTPUT_WIRE_CONTRACT')


@lru_cache(maxsize=1)
def semantic_cubes():
    """Finite label domain from the actual guard, with no source-text heuristic.

    The two flags represent only presence of anchors/resolution witnesses. The
    original readers still check identities, grounding and clinical judgments.
    Coalescing equal suffix rectangles preserves exactly the enumerated domain.
    """
    groups=defaultdict(set)
    for values in product(*pairs.CODEBOOK.values()):
        row=dict(zip(LABELS,values));mask=0
        for index,(anchor,span) in enumerate(product((False,True),repeat=2)):
            try:pairs._coherent({**row,'claim_ids':['anchor'] if anchor else [],
                'obligation_ids':[],'resolution_spans':['witness'] if span else []})
            except pairs.PairContractError:continue
            mask|=1<<index
        if mask:groups[mask].add(tuple(frozenset((v,)) for v in values))
    if set(groups)!={8,10,12,15}:raise ValueError('POST_COHERENCE_DOMAIN_CHANGED')
    result={}
    for mask,cubes in groups.items():
        while True:
            count=len(cubes)
            for dimension in range(len(LABELS)):
                bins=defaultdict(list)
                for cube in cubes:bins[cube[:dimension]+cube[dimension+1:]].append(cube[dimension])
                cubes={key[:dimension]+(frozenset().union(*values),)+key[dimension:]
                    for key,values in bins.items()}
            if len(cubes)==count:break
        result[mask]=tuple(sorted(tuple(tuple(sorted(values)) for values in cube) for cube in cubes))
    return result


def _definitions():
    return {'J'+str(mask):{'anyOf':[pairs._object({name:{'type':'string','enum':list(values)}
        for name,values in zip(LABELS,cube)}) for cube in cubes]}
        for mask,cubes in semantic_cubes().items()}


def expanded_schema(schema):
    """Resolve only finite code-owned local definitions for the old validator."""
    definitions=schema.get('$defs',{})
    def expand(node,stack=()):
        if '$ref' in node:
            ref=node['$ref']
            if (set(node)!={'$ref'} or type(ref) is not str or not ref.startswith('#/$defs/')
                    or ref[8:] not in definitions or ref in stack):
                raise ValueError('INVALID_POST_SCHEMA_REFERENCE')
            return expand(definitions[ref[8:]],stack+(ref,))
        result={k:deepcopy(v) for k,v in node.items() if k!='$defs'}
        if 'properties' in result:result['properties']={k:expand(v,stack) for k,v in result['properties'].items()}
        if 'items' in result:result['items']=expand(result['items'],stack)
        if 'anyOf' in result:result['anyOf']=[expand(v,stack) for v in result['anyOf']]
        return result
    if type(definitions) is not dict:raise ValueError('INVALID_POST_SCHEMA_DEFINITIONS')
    # Validate every definition, including unused ones: dropping an unused bad
    # definition must not turn an unqualified wire into a qualified schema.
    for name in definitions:expand({'$ref':'#/$defs/'+name})
    return expand(schema)


def validate(value,schema):
    return previous.validate(value,expanded_schema(schema))


def _nonempty_selector(schema):
    result=deepcopy(schema);n=result.get('minLength')
    if type(n) is not int or n<=0 or result.get('maxLength')!=n:
        raise ValueError('EMPTY_POST_ANCHOR_DOMAIN')
    counts=[k for k in range(1,n+1) if re.fullmatch(result['pattern'],'1'*k+'0'*(n-k))]
    if not counts:raise ValueError('EMPTY_POST_ANCHOR_DOMAIN')
    result['pattern']=('^0*1[01]*$' if counts==list(range(1,n+1)) else
        '^(?:'+'|'.join('0*'+'10*'*k for k in counts)+')$')
    return result


def _anchor_branches(row,claim_field,obligation_field):
    branches=[]
    try:
        claim=deepcopy(row);claim['properties'][claim_field]=_nonempty_selector(row['properties'][claim_field])
        branches.append(claim)
    except ValueError:pass
    try:
        obligation=deepcopy(row)
        obligation['properties'][obligation_field]=_nonempty_selector(row['properties'][obligation_field])
        n=row['properties'][claim_field]['minLength']
        obligation['properties'][claim_field]['pattern']='^0{'+str(n)+'}$'
        branches.append(obligation)
    except ValueError:pass
    if not branches:raise ValueError('EMPTY_POST_ANCHOR_DOMAIN')
    return branches


def anchored_issue(schema):
    if schema.get('type')=='null':return deepcopy(schema)
    if 'anyOf' in schema:
        branches=[]
        for branch in schema['anyOf']:
            try:branches.append(anchored_issue(branch))
            except ValueError as exc:
                if str(exc)!='EMPTY_POST_ANCHOR_DOMAIN':raise
        if not branches:raise ValueError('EMPTY_POST_ANCHOR_DOMAIN')
        return {'anyOf':branches}
    return {'anyOf':_anchor_branches(schema,'claim_ids','obligation_ids')}


def _seal(payload,schema,stage):
    p,s=deepcopy(payload),deepcopy(schema)
    binding=digest({'wire_version':WIRE_VERSION,'stage':stage,
        'parent_binding':p['set_reference_wire']['binding'],'schema':s})
    p['set_reference_wire'].update(version=WIRE_VERSION,binding=binding)
    container='pair_reference_execution' if stage=='pair' else 'reference_execution'
    p[container].update(binding=binding,set_wire_version=WIRE_VERSION)
    s['properties']['request_binding_sha256']={'type':'string','enum':[binding]}
    return p,s


def pair_request(inventory,indices,registry):
    p,s=previous.pair_request(inventory,indices,registry)
    s['$defs']=_definitions()
    for slot,original in s['properties']['pairs']['properties'].items():
        branches=[]
        for allocation in original['anyOf']:
            for mask in semantic_cubes():
                row=deepcopy(allocation)
                for field in LABELS:row['properties'].pop(field)
                row['properties']['semantic_judgment']={'$ref':'#/$defs/J'+str(mask)}
                row['required']=list(row['properties'])
                if mask in (8,10):
                    try:row['properties']['resolution_span_ids']=_nonempty_selector(row['properties']['resolution_span_ids'])
                    except ValueError:continue
                if mask in (8,12):
                    try:branches.extend(_anchor_branches(row,'claim_refs','obligation_refs'))
                    except ValueError as exc:
                        if str(exc)!='EMPTY_POST_ANCHOR_DOMAIN':raise
                else:branches.append(row)
        s['properties']['pairs']['properties'][slot]={'anyOf':branches}
    p['pair_semantic_wire']={'version':WIRE_VERSION,'field':'semantic_judgment',
        'labels':list(LABELS),'meaning':'UNCHANGED_MODEL_JUDGMENTS_CANONICAL_GUARDS_RETAINED'}
    return _seal(p,s,'pair')


def diagnosis_request(ledger,context,source_sha256,registry):
    p,s=previous.diagnosis_request(ledger,context,source_sha256,registry)
    for key,row in s['properties']['discrepancy_observations']['properties'].items():
        s['properties']['discrepancy_observations']['properties'][key]=anchored_issue(row)
    additional=s['properties']['additional_discrepancies']
    additional['items']=anchored_issue(additional['items'])
    return _seal(p,s,'diagnosis')


def assessment_request(diagnosis,envelope,registry):
    return _seal(*previous.assessment_request(diagnosis,envelope,registry),'remedies')


def encode_model_response(payload,raw):
    """Fictional-client/replay representation helper; not runtime output repair."""
    result=previous.encode_model_response(payload,raw)
    if 'pairs' in result:
        for row in result['pairs'].values():row['semantic_judgment']={k:row.pop(k) for k in LABELS}
    return result


def decode_pairs(inventory,indices,registry,raw):
    p,s=pair_request(inventory,indices,registry)
    result=previous.open_response(p,expanded_schema(s),raw)
    for row in result['pairs'].values():row.update(row.pop('semantic_judgment'))
    return previous.previous.decode_pairs(inventory,indices,registry,result)


def decode_diagnosis(ledger,context,source_sha256,registry,raw):
    p,s=diagnosis_request(ledger,context,source_sha256,registry)
    return previous.previous.decode_diagnosis(ledger,context,source_sha256,registry,
        previous.open_response(p,s,raw))


def decode_assessment(diagnosis,envelope,registry,raw):
    p,s=assessment_request(diagnosis,envelope,registry)
    return previous.previous.decode_assessment(diagnosis,envelope,registry,
        previous.open_response(p,s,raw))


def contract():
    return {**previous.contract(),'prospective_wire':WIRE_VERSION,
        'semantic_domain':'EXACT_FINITE_DOMAIN_OF_UNCHANGED_SCOPED_PAIR_GUARD',
        'semantic_domain_sha256':digest(semantic_cubes()),
        'issue_scope':'EXPLICIT_NONEMPTY_CLAIM_OR_OBLIGATION_FOR_EVERY_NONNULL_ISSUE',
        'output_repair':'NONE','historical_reader':previous.WIRE_VERSION}
