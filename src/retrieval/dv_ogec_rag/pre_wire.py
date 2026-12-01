"""Prospective FULL PRE serialization; no coverage judgments or clinical labels.

Required request-owned keys prevent a schema-valid answer from omitting a plan
obligation. Decoding changes representation only; canonical PRE validators still
own completeness, evidence identity, source eligibility and readiness.
"""
from copy import deepcopy

VERSION = 'e1.pre.required-obligation-slots.v1'
LEGACY = 'e1.pre.observation-array.v1'
INSTRUCTION = ('Return observations as the required object keyed by the exact obligation IDs '
               'in the output schema. Supply every slot, including partial or missing coverage. '
               'Each slot contains coverage, evidence_ids and discrepancies only; '
               'do not repeat obligation_id inside a slot.')


def request_schema(plan, canonical_schema):
    ids = tuple(o.obligation_id for o in plan.obligations)
    if not ids or len(ids) != len(set(ids)) or any(type(i) is not str or not i for i in ids):
        raise ValueError('prewire_nonempty_unique_obligations_required')
    item = deepcopy(canonical_schema['properties']['observations']['items'])
    item['properties'].pop('obligation_id')
    item['required'].remove('obligation_id')
    return {'type': 'object', 'properties': {'observations': {
        'type': 'object', 'properties': {i: deepcopy(item) for i in ids},
        'required': list(ids), 'additionalProperties': False}},
        'required': ['observations'], 'additionalProperties': False}


def decode(raw, plan):
    if type(raw) is not dict or set(raw) != {'observations'} or type(raw['observations']) is not dict:
        raise ValueError('malformed_observations')
    slots = raw['observations']
    # Preserve plan order. Keep unknown slots for the canonical unknown-ID guard;
    # never supply a missing slot, guess its coverage or silently discard a record.
    order = [o.obligation_id for o in plan.obligations if o.obligation_id in slots]
    order.extend(key for key in slots if key not in order)
    observations = []
    for key in order:
        item = slots[key]
        if type(item) is not dict or set(item) != {'coverage', 'evidence_ids', 'discrepancies'}:
            raise ValueError('malformed_observations')
        observations.append({'obligation_id': key, **deepcopy(item)})
    return {'observations': observations}
