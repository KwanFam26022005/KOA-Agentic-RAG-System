"""Offline adjudication: gold never enters the runtime process. All final cells are required."""
import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np

TASK = Path(__file__).resolve().parent
METHODS = ["dense","bm25_heading","rrf_text","rrf_heading","multilingual_dense"]
CAND = "rrf_heading"
SEED = 181129

def read_rows(path):
    return [json.loads(s) for s in path.read_text(encoding="utf8").splitlines() if s.strip()]

def write_csv(path,rows):
    with path.open("w",encoding="utf8",newline="") as out:
        writer = csv.DictWriter(out,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

def summarize(rows):
    return dict(questions=len(rows),completed=sum(r["status"]=="completed" for r in rows),
                technical_errors=sum(r["status"]=="technical_error" for r in rows),
                obligations=sum(r["obligations"] for r in rows),covered=sum(r["covered"] for r in rows),
                all_hit=sum(r["covered"]==r["obligations"] for r in rows),
                any_hit=sum(r["covered"]>0 for r in rows),
                macro=float(np.mean([r["fraction"] for r in rows])),
                mrr8=float(np.mean([1/r["first_rank"] if r["first_rank"] else 0 for r in rows])),
                compliant_ids=sum(r["correct_authority_ids"] for r in rows),
                returned_ids=sum(r["n_returned"] for r in rows),
                exact_scope=sum(r["scope_correct"] for r in rows))

def paired(pairs,sources):
    d = np.asarray(pairs,dtype=float)
    nonzero=d[np.abs(d)>1e-12]
    # Enumerate all 2^m sign permutations; dropping zero terms only removes repetitions.
    sums=np.array([0.0])
    for val in nonzero:
        sums=np.concatenate([sums+val,sums-val])
    p=float(np.mean(np.abs(sums)>=abs(d.sum())-1e-10))
    rng=np.random.default_rng(SEED)
    draws=[]
    for source in sorted(set(sources)):
        idx=np.array([i for i,v in enumerate(sources) if v==source])
        draws.append(d[rng.choice(idx,size=(10000,len(idx)),replace=True)])
    lower,upper=np.percentile(np.concatenate(draws,axis=1).mean(axis=1),[2.5,97.5])
    return dict(n_clusters=len(d),difference=float(d.mean()),lower=float(lower),upper=float(upper),
                p_exact=p,wins=int(sum(d>1e-12)),ties=int(sum(abs(d)<=1e-12)),losses=int(sum(d< -1e-12)))

def checked_packets(runtime, multilingual, question_rows, lock):
    from sys import path
    path.insert(0,str(TASK))
    from research.t18_retrieval import code_identity, digest
    from dv_ogec_rag.runner_config import FROZEN_I4_MANIFEST
    from dv_ogec_rag.scoped_retrieval import VARIANTS, VERSION
    from locks import CORPUS, WORK

    native_cells=runtime.with_name(runtime.name+".cells")
    manifest=json.loads((native_cells/"manifest.json").read_text(encoding="utf8"))
    expected=dict(schema=VERSION,code=code_identity(),questions=digest(question_rows),
                  methods=list(VARIANTS),index_manifest=FROZEN_I4_MANIFEST,top_k=8,
                  evidence=lock["identity"]["files"][CORPUS.relative_to(WORK).as_posix()])
    if manifest!=expected:
        raise ValueError("Native rank manifest does not match the final protocol")
    native_id=digest(manifest)
    combined=[]
    for output, native in ((runtime, True),(multilingual, False)):
        directory=native_cells if native else multilingual.with_suffix(".cells")
        for row in read_rows(output):
            qid,method=row["question_id"],row["method"]
            if native:
                key=digest([qid,method])
                valid=method in VARIANTS and row["run_id"]==native_id
            else:
                key=hashlib.sha256(qid.encode()).hexdigest()
                valid=method=="multilingual_dense" and row["run_id"]==lock["run_id"]
            sealed=json.loads((directory/(key+".json")).read_text(encoding="utf8"))
            if not valid or sealed!={"row":row,"sha256":digest(row)}:
                raise ValueError(f"Unexpected or modified terminal row for {qid}/{method}")
            combined.append(row)
    return combined

def main(args):
    from sys import path
    path.insert(0,str(TASK/"experiments"))
    from locks import verify
    lock=verify()
    refrows=read_rows(TASK/"evaluation/new_pairs/references.jsonl")
    refs={r["question_id"]:r for r in refrows}
    question_rows=read_rows(TASK/"evaluation/new_pairs/questions.jsonl")
    questions={r["question_id"]:r["question_text"] for r in question_rows}
    if len(refs)!=40 or len(refrows)!=len(refs) or set(refs)!=set(questions):
        raise ValueError("Final benchmark has unexpected keys")
    corpus=TASK.parent/"benchmark/IT-Project/review_release_candidates/KOA-GuidelineBench-rc0.2.0/runtime/data/knowledge/evidence_units.jsonl"
    by_id={u["evidence_id"]:u for u in read_rows(corpus)}
    expected={(q,m) for q in refs for m in METHODS}
    packets=checked_packets(args.runtime,args.multilingual,question_rows,lock)
    if len(packets)!=len(expected) or {(r["question_id"],r["method"]) for r in packets}!=expected:
        raise ValueError("Planned matrix contains missing, duplicate or unexpected cells")
    rows=[]
    for r in packets:
        qid=r["question_id"]
        ref=refs[qid]
        ids=r["evidence_ids"]
        if r["query_sha256"]!=hashlib.sha256(questions[qid].encode()).hexdigest():
            raise ValueError(f"Query changed for {qid}")
        if r["status"] not in ("completed","technical_error") or len(set(ids))!=len(ids) or len(ids)>8 or set(ids)-by_id.keys():
            raise ValueError(f"Invalid result schema/identifiers for {qid}")
        if r["status"]=="technical_error" and ids:
            raise ValueError("Nonterminal partial hit in error result")
        if [h["evidence_id"] for h in r["hits"]]!=ids or any(h["source_id"]!=by_id[h["evidence_id"]]["source_id"] for h in r["hits"]):
            raise ValueError("Hit provenance disagrees with returned identifiers")
        gold=[set(o["acceptable_ids"]) for o in ref["obligations"]]
        if not gold or any(not g or g-by_id.keys() or any(by_id[i]["source_id"]!=ref["source_id"] for i in g) for g in gold):
            raise ValueError(f"Invalid gold passage inventory for {qid}")
        hit=[bool(g.intersection(ids)) for g in gold]
        rank=next((i for i,x in enumerate(ids,1) if any(x in g for g in gold)),0)
        source_lang=by_id[next(iter(gold[0]))]["language"]
        rows.append(dict(question_id=qid,cluster_id=ref["cluster_id"],language=ref["language"],
                         source_id=ref["source_id"],language_match="matched" if source_lang==ref["language"] else "cross",
                         method=r["method"],status=r["status"],obligations=len(gold),covered=sum(hit),
                         fraction=sum(hit)/len(hit),first_rank=rank,n_returned=len(ids),
                         correct_authority_ids=sum(by_id[x]["source_id"]==ref["source_id"] for x in ids),
                         scope_correct=int(set(r.get("allowed_sources") or [])=={ref["source_id"]}),
                         elapsed_ms=r.get("elapsed_ms")))
    # Two languages / cluster, four clusters / fixed authority, every method on the same queries.
    cluster_ids=sorted({r["cluster_id"] for r in rows})
    cells=defaultdict(list)
    for r in rows:cells[r["method"],r["cluster_id"]].append(r)
    if len(cluster_ids)!=20 or any({r["language"] for r in block}!={"en","vi"} or len(block)!=2 for block in cells.values()):
        raise ValueError("Unexpected cluster structure")
    sources=[cells[CAND,k][0]["source_id"] for k in cluster_ids]
    if sorted(Counter(sources).values())!=[4]*5:raise ValueError("Authority imbalance")
    effects=[]
    for m in ["dense","bm25_heading","rrf_text","multilingual_dense"]:
        diff=[np.mean([r["fraction"] for r in cells[CAND,k]])-np.mean([r["fraction"] for r in cells[m,k]]) for k in cluster_ids]
        effects.append(dict(comparison=f"{CAND} - {m}",family="primary" if m=="dense" else "secondary",**paired(diff,sources)))
    effects[0]["p_adjusted"]=effects[0]["p_exact"]
    previous=0
    for i,e in enumerate(sorted(effects[1:],key=lambda e:e["p_exact"])):
        previous=max(previous,min(1,(3-i)*e["p_exact"]))
        e["p_adjusted"]=previous
    summary={m:summarize([r for r in rows if r["method"]==m]) for m in METHODS}
    strata=[]
    for metric in ("language","source_id","language_match"):
        for level in sorted({r[metric] for r in rows}):
            for m in METHODS:
                strata.append(dict(stratum=metric,level=level,method=m,**summarize([r for r in rows if r[metric]==level and r["method"]==m])))
    output=args.runtime.parent
    write_csv(output/"question_scores.csv",sorted(rows,key=lambda r:(r["cluster_id"],r["question_id"],r["method"])))
    write_csv(output/"paired_contrasts.csv",effects)
    write_csv(output/"strata.csv",strata)
    result=dict(run_id="KOA-AR20-v1",clusters=20,questions=40,cells=len(rows),summary=summary,effects=effects,seed=SEED)
    (output/"results.json").write_text(json.dumps(result,indent=2),encoding="utf8")
    print(json.dumps(result,indent=2))

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--runtime",type=Path,required=True)
    parser.add_argument("--multilingual",type=Path,required=True)
    main(parser.parse_args())

