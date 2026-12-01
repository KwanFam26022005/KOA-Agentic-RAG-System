"""Prospective wire selecting the explicit obligation-issue canonical registry.

The parent grammar/readers remain intact. Only code-owned binding translation
occurs; model labels, evidence and scopes are never inferred or repaired.
"""
from copy import deepcopy
from . import coherent_post as parent,staged_post
from .post_decision import ISSUE_REFERENCE_VERSION
from .span_registry import digest

VERSION=parent.VERSION
WIRE_VERSION='e1.post-obligation-issue-registry.v5'
PAIR_WIRE_VERSION=DIAGNOSIS_WIRE_VERSION=ASSESSMENT_WIRE_VERSION=WIRE_VERSION
DIAGNOSIS_CONTRACT_VERSION=staged_post.REGISTERED_DIAGNOSIS_VERSION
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
    ' The prospective issue registry retains explicit obligation-only issues '
    'without a claim link or hard-failure flag. Select only real declared scopes; '
    'never invent a claim anchor or hard failure to satisfy reference bookkeeping.')


def _request(stage,factory,args):
    payload,schema=factory(*args)
    payload,schema=deepcopy(payload),deepcopy(schema)
    registry={'version':ISSUE_REFERENCE_VERSION,'diagnosis_contract':DIAGNOSIS_CONTRACT_VERSION,
        'staged_contract':staged_post.REGISTERED_VERSION,'links':'EXPLICIT_DECLARED_OBLIGATION_ISSUE_EDGES'}
    binding=digest({'wire_version':WIRE_VERSION,'stage':stage,
        'parent_binding':payload['set_reference_wire']['binding'],'issue_registry':registry,'schema':schema})
    payload['set_reference_wire'].update(version=WIRE_VERSION,binding=binding)
    container='pair_reference_execution' if stage=='pair' else 'reference_execution'
    payload[container].update(binding=binding,set_wire_version=WIRE_VERSION)
    payload['post_issue_registry_contract']=registry
    schema['properties']['request_binding_sha256']={'type':'string','enum':[binding]}
    return payload,schema


def pair_request(*args):return _request('pair',parent.pair_request,args)
def diagnosis_request(*args):return _request('diagnosis',parent.diagnosis_request,args)
def assessment_request(*args):return _request('remedies',parent.assessment_request,args)


def _decode(stage,factory,decoder,args,raw):
    _,schema=_request(stage,factory,args)
    validate(raw,schema)
    payload,_=factory(*args)
    previous=deepcopy(raw)
    previous['request_binding_sha256']=payload['set_reference_wire']['binding']
    return decoder(*args,previous)


def decode_pairs(*args):return _decode('pair',parent.pair_request,parent.decode_pairs,args[:-1],args[-1])
def decode_diagnosis(*args):return _decode('diagnosis',parent.diagnosis_request,parent.decode_diagnosis,args[:-1],args[-1])
def decode_assessment(*args):return _decode('remedies',parent.assessment_request,parent.decode_assessment,args[:-1],args[-1])


def contract():
    return {**parent.contract(),'prospective_wire':WIRE_VERSION,
        'issue_reference_contract':ISSUE_REFERENCE_VERSION,'diagnosis_contract':DIAGNOSIS_CONTRACT_VERSION,
        'staged_contract':staged_post.REGISTERED_VERSION,'historical_reader':parent.WIRE_VERSION,
        'output_repair':'NONE'}
