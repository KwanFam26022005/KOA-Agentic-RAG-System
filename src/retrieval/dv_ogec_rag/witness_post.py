"""Prospective support/witness grammar; semantic labels and guards unchanged."""
from copy import deepcopy
from . import registered_post as parent,coherent_post
from .span_registry import digest

VERSION=parent.VERSION
WIRE_VERSION='e1.post-support-witness-coherence.v6'
WITNESS_CONTRACT='post.support-required-witness.v1'
PAIR_WIRE_VERSION=DIAGNOSIS_WIRE_VERSION=ASSESSMENT_WIRE_VERSION=WIRE_VERSION
DIAGNOSIS_CONTRACT_VERSION=parent.DIAGNOSIS_CONTRACT_VERSION
PAIR_OPERATION=parent.PAIR_OPERATION
DIAGNOSIS_OPERATION=parent.DIAGNOSIS_OPERATION
ASSESSMENT_OPERATION=parent.ASSESSMENT_OPERATION
OPERATIONS=parent.OPERATIONS
SpanRegistry=parent.SpanRegistry
checkpoint=parent.checkpoint
validate=parent.validate
encode_model_response=parent.encode_model_response
PAIR_INSTRUCTION=parent.PAIR_INSTRUCTION
ASSESSMENT_INSTRUCTION=parent.ASSESSMENT_INSTRUCTION
DIAGNOSIS_INSTRUCTION=parent.DIAGNOSIS_INSTRUCTION+(
    ' The wire enforces the existing canonical rule that supported/partial '
    'claim observations require a nonempty selection of eligible evidence spans. '
    'Selecting a reference does not establish support or clinical correctness; '
    'never invent a witness or select irrelevant evidence to satisfy the grammar.')


def support_witness_schema(row):
    """Intersect the old claim grammar with its existing witness requirement."""
    branches=[]
    labels=row['properties']['support']['enum']
    positive=[label for label in labels if label in ('supported','partial')]
    other=[label for label in labels if label not in positive]
    if positive:
        try:selector=coherent_post._nonempty_selector(row['properties']['evidence_span_ids'])
        except ValueError as exc:
            if str(exc)!='EMPTY_POST_ANCHOR_DOMAIN':raise
        else:
            branch=deepcopy(row);branch['properties']['support']['enum']=positive
            branch['properties']['evidence_span_ids']=selector;branches.append(branch)
    if other:
        branch=deepcopy(row);branch['properties']['support']['enum']=other;branches.append(branch)
    if not branches:raise ValueError('NO_LEGAL_SUPPORT_WITNESS_STATE')
    return {'anyOf':branches}


def _request(stage,factory,args):
    p,s=factory(*args);p,s=deepcopy(p),deepcopy(s)
    if stage=='diagnosis':
        rows=s['properties']['claim_observations']['properties']
        for key,row in tuple(rows.items()):rows[key]=support_witness_schema(row)
    requirement={'version':WITNESS_CONTRACT,'required_support_labels':['supported','partial'],
        'rule':'NONEMPTY_ELIGIBLE_EVIDENCE_SPAN_SELECTION','output_repair':'NONE'}
    binding=digest({'wire_version':WIRE_VERSION,'stage':stage,
        'parent_binding':p['set_reference_wire']['binding'],'witness_contract':requirement,'schema':s})
    p['set_reference_wire'].update(version=WIRE_VERSION,binding=binding)
    p['pair_reference_execution' if stage=='pair' else 'reference_execution'].update(binding=binding,set_wire_version=WIRE_VERSION)
    p['post_support_witness_contract']=requirement
    s['properties']['request_binding_sha256']={'type':'string','enum':[binding]}
    return p,s


def pair_request(*args):return _request('pair',parent.pair_request,args)
def diagnosis_request(*args):return _request('diagnosis',parent.diagnosis_request,args)
def assessment_request(*args):return _request('remedies',parent.assessment_request,args)


def _decode(stage,factory,decoder,args,raw):
    _,schema=_request(stage,factory,args);validate(raw,schema)
    p,_=factory(*args);previous=deepcopy(raw)
    previous['request_binding_sha256']=p['set_reference_wire']['binding']
    return decoder(*args,previous)


def decode_pairs(*args):return _decode('pair',parent.pair_request,parent.decode_pairs,args[:-1],args[-1])
def decode_diagnosis(*args):return _decode('diagnosis',parent.diagnosis_request,parent.decode_diagnosis,args[:-1],args[-1])
def decode_assessment(*args):return _decode('remedies',parent.assessment_request,parent.decode_assessment,args[:-1],args[-1])


def contract():
    return {**parent.contract(),'prospective_wire':WIRE_VERSION,'support_witness_contract':WITNESS_CONTRACT,
        'supported_partial_witness':'NONEMPTY_ELIGIBLE_SPANS','historical_reader':parent.WIRE_VERSION,
        'output_repair':'NONE'}
