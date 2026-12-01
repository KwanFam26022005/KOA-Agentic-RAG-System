"""Immutable request-scoped span identities. Provenance never implies support.

Offsets are zero-based Python Unicode codepoints, end exclusive. No Unicode,
whitespace, citation or source normalization is performed. Evidence windows
retain the historical 96-codepoint bound and unique exact-quote validation.
"""
from dataclasses import dataclass
from functools import cached_property
import hashlib
import json
import re
from types import MappingProxyType

VERSION = 'e1.immutable-span-registry.v1'
OFFSETS = 'ZERO_BASED_PYTHON_CODEPOINTS_END_EXCLUSIVE'


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def unique_refs(values,allowed):
    if (type(values) is not list or any(type(v) is not str or v not in allowed for v in values)
            or len(values)!=len(set(values))):
        raise ValueError('SPAN_UNKNOWN_OUT_OF_SCOPE_OR_DUPLICATE_REFERENCE')
    return values


@dataclass(frozen=True)
class SpanRegistry:
    projection_json: str
    eligible_ids: tuple
    comparison_ids: tuple

    @classmethod
    def create(cls,projection,eligible_ids,*,comparison_ids=None):
        eligible=tuple(sorted(eligible_ids))
        comparison=eligible if comparison_ids is None else tuple(sorted(comparison_ids))
        result=cls(canonical(projection),eligible,comparison)
        result._records  # Validate before any provider call.
        return result

    @cached_property
    def _projection(self):
        return json.loads(self.projection_json)

    @cached_property
    def _records(self):
        p=self._projection
        evidence=p['evidence'];ids=[e['evidence_id'] for e in evidence]
        if len(ids)!=len(set(ids)) or not set(self.eligible_ids)<=set(ids):
            raise ValueError('SPAN_INVALID_EVIDENCE_REGISTRY')
        if len(self.eligible_ids)!=len(set(self.eligible_ids)):
            raise ValueError('SPAN_DUPLICATE_ELIGIBILITY')
        if (len(self.comparison_ids)!=len(set(self.comparison_ids))
                or not set(self.eligible_ids)<=set(self.comparison_ids)<=set(ids)):
            raise ValueError('SPAN_INVALID_RETAINED_COMPARISON_SCOPE')
        records={}
        policy=p['source_policy'];allowed=policy.get('allowed_source_refs')
        for e in evidence:
            if e['evidence_id'] not in self.comparison_ids:continue
            support_eligible=e['evidence_id'] in self.eligible_ids
            if (support_eligible and allowed is not None and e['source_ref'] not in allowed
                    or not e.get('source_ref') or not e.get('text')
                    or not e.get('provenance',{}).get('provider_id')
                    or policy.get('require_locator',True) and not e.get('provenance',{}).get('locator')):
                raise ValueError('SPAN_INELIGIBLE_SOURCE_OR_PROVENANCE')
            text=e['text'];size=min(96,len(text))
            starts=sorted(set(range(0,max(1,len(text)-size+1),48))|{len(text)-size})
            count=0
            for start in starts:
                end=start+size;quote=text[start:end]
                if not quote.strip() or text.find(quote)!=start or text.find(quote,start+1)!=-1:continue
                row=self._record('evidence',e['evidence_id'],text,start,end,
                    source_ref=e['source_ref'],provenance=e['provenance'],source_scope=allowed,
                    eligibility=('ELIGIBLE_CURRENT_REQUEST_SOURCE_POLICY' if support_eligible
                        else 'RETAINED_PAIR_RELATION_ONLY_NEVER_SUPPORT'))
                records[row['span_id']]=canonical(row);count+=1
            if not count:raise ValueError('SPAN_NO_UNIQUE_BOUNDED_EVIDENCE_WINDOW')
        for kind,owner,text in [('answer',p['answer']['answer_id'],p['answer']['text']),
                                ('question',p['question']['run_id'],p['question']['question'])]:
            intervals={(0,len(text))}
            # Keep citation-bearing lines intact. Exact claim occurrences also
            # provide narrow selections; paraphrased claims get no invented span.
            intervals.update((m.start(),m.end()) for m in re.finditer(r'[^\r\n]+',text))
            if kind=='answer':
                for claim in p['claims']:
                    value=claim['text'];cursor=0
                    while value and (start:=text.find(value,cursor))>=0:
                        intervals.add((start,start+len(value)));cursor=start+1
            for start,end in sorted(intervals):
                if start==end or not text[start:end].strip():continue
                claim_ids=[c['claim_id'] for c in p['claims'] if kind=='answer'
                    and c['text'] in text[start:end]]
                row=self._record(kind,owner,text,start,end,claim_ids=claim_ids)
                records[row['span_id']]=canonical(row)
        return MappingProxyType(records)

    @staticmethod
    def _record(kind,owner,text,start,end,**metadata):
        row={'kind':kind,'owner_id':owner,'text_sha256':hashlib.sha256(text.encode('utf-8')).hexdigest(),
             'start':start,'end':end,'indexing':OFFSETS,**metadata}
        if kind=='evidence':row['evidence_id']=owner
        return {**row,'span_id':kind[0]+':'+digest({'version':VERSION,**row})[:24],'text':text[start:end]}

    def _spans(self,kind):
        return [json.loads(value) for value in self._records.values() if json.loads(value)['kind']==kind]

    @property
    def evidence_spans(self):
        return [row for row in self._spans('evidence') if row['evidence_id'] in self.eligible_ids]

    @property
    def comparison_spans(self):return self._spans('evidence')

    @property
    def answer_spans(self):return self._spans('answer')

    @property
    def question_spans(self):return self._spans('question')

    @cached_property
    def binding(self):
        return digest({'version':VERSION,'projection':self.projection_json,'eligible_ids':self.eligible_ids,
                       'comparison_ids':self.comparison_ids,
                       'records':dict(self._records)})

    def validate_record(self,row):
        if type(row) is not dict or self._records.get(row.get('span_id'))!=canonical(row):
            raise ValueError('SPAN_RECORD_OFFSET_SOURCE_OR_TEXT_TAMPERED')
        return row

    def _resolve(self,identifier,kind):
        if type(identifier) is not str or identifier not in self._records:
            raise ValueError('SPAN_UNKNOWN_OR_STALE_REFERENCE')
        row=json.loads(self._records[identifier])
        if row['kind']!=kind:raise ValueError('SPAN_WRONG_REFERENCE_KIND')
        return row

    def resolve_evidence(self,identifier,*,allowed_evidence=None,pair_relation=False):
        row=self._resolve(identifier,'evidence')
        if pair_relation and allowed_evidence is None:
            raise ValueError('SPAN_PAIR_RELATION_REQUIRES_ASSIGNED_MEMBERS')
        scope=self.comparison_ids if pair_relation else self.eligible_ids
        if row['evidence_id'] not in scope or (allowed_evidence is not None and row['evidence_id'] not in allowed_evidence):
            raise ValueError('SPAN_EVIDENCE_OUTSIDE_ASSIGNED_SCOPE')
        return {'evidence_id':row['evidence_id'],'quote':row['text']}

    def resolve_evidence_ids(self,identifiers,*,allowed_evidence=None,pair_relation=False):
        unique_refs(identifiers,self._records)
        return [self.resolve_evidence(i,allowed_evidence=allowed_evidence,pair_relation=pair_relation) for i in identifiers]

    def resolve_answer(self,identifier,*,claim_id=None):
        row=self._resolve(identifier,'answer')
        if claim_id is not None and claim_id not in row['claim_ids']:
            raise ValueError('SPAN_CROSS_CLAIM_ANSWER_BINDING')
        return row['text']

    def resolve_answer_ids(self,identifiers):
        unique_refs(identifiers,self._records)
        return [self.resolve_answer(i) for i in identifiers]

    def resolve_question(self,identifier):return self._resolve(identifier,'question')['text']

    def payload(self):
        # Full texts remain in the inference projection. Never publish credentials
        # or a second independent copy of the immutable source corpus.
        return {'version':VERSION,'binding':self.binding,'indexing':OFFSETS,
            'semantic_support':'MODEL_ASSESSED_NOT_PROVED_BY_SPAN_EXISTENCE',
            'evidence_spans':self.evidence_spans,'answer_spans':self.answer_spans,
            'question_spans':self.question_spans,
            'retained_comparison_spans':[s for s in self.comparison_spans if s['evidence_id'] not in self.eligible_ids],
            'retained_comparison_rule':'EXACT_ASSIGNED_PAIR_RELATION_ONLY_NEVER_SUPPORT_RESOLUTION_OR_REMEDY'}
