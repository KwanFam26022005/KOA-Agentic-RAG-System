"""Render a local, read-only projection of four sealed EV-ARAG executions."""
import argparse
import csv
from hashlib import sha256
from html import escape
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
RUNS = {
    "KOA-T21-transport-v2": "evaluation/runs/KOA-T21-transport-v2",
    "KOA-T21R-final-v2": "hardened_run/runs/KOA-T21R-final-v2",
}
INITIAL, FINAL = RUNS
HISTORY = {INITIAL: "Đánh giá ban đầu", FINAL: "Lần lặp gia cố"}
COHORT = "evaluation/koa/cohort_manifest.json"
SCORECARD = "scoring_correction/corrected_question_level_scorecard.csv"
CASES = (
    (FINAL, "Q01", "Phát hành đầy đủ", "FULL",
     "Kỹ thuật chẩn đoán hình ảnh nào không phù hợp, và nên chọn kỹ thuật nào đầu tiên khi có chỉ định chụp?"),
    (FINAL, "Q17", "Mất nội dung sau kiểm chứng", "PARTIAL",
     "Người thoái hóa khớp háng hoặc gối nên được cung cấp thông tin và hỗ trợ tự quản lý như thế nào?"),
    (FINAL, "Q18", "Từ chối dựa trên bằng chứng", "ABSTAIN",
     "Hướng dẫn nói gì về dùng mức độ trên X-quang để quyết định chuyển khám thay khớp?"),
    (INITIAL, "Q11", "Lỗi kỹ thuật", "TECHNICAL_FAILURE",
     "Có khuyến nghị châm cứu hoặc châm kim khô cho người thoái hóa khớp không?"),
)
DISPOSITIONS = {
    "FULL": "Đầy đủ", "PARTIAL": "Một phần", "ABSTAIN": "Từ chối", "TECHNICAL_FAILURE": "Lỗi kỹ thuật",
}
SOURCE_LABEL = {
    "acsqhc_koa_2024": "ACSQHC (2024)",
    "byt_cxuongkhop_2014": "Bộ Y tế (2014)",
    "eular_koa_2023": "EULAR (cập nhật 2023)",
    "nice_ng226_2022": "NICE NG226 (2022)",
    "va_dod_oa_2026": "VA/DoD (2026)",
}
SAFETY_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; "
    "connect-src 'none'; script-src 'none'"
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def json_lines(path):
    for line in path.read_text(encoding="utf-8").splitlines():
        if line:
            yield json.loads(line)


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def bind(root, relpath, expected):
    path = root / relpath
    require(path.is_file(), f"Thiếu artifact đã khóa: {relpath}")
    require(file_hash(path) == expected, f"SHA-256 sai: {relpath}")
    return path


def archive_bindings(root):
    initial = read_json(root / "evaluation/run_manifest.json")["artifacts"]
    prefix = "hardened_run/"
    final = read_json(root / (prefix + "final_v2/run_manifest.json"))["artifacts_sha256"]
    final = {prefix + name: digest for name, digest in final.items()}
    prefix = "scoring_correction/"
    remediation = read_json(root / (prefix + "remediation_manifest.json"))["artifacts_sha256"]
    return initial | final | {prefix + name: digest for name, digest in remediation.items()}


def projection(root, local_text=False):
    hashes = archive_bindings(root)
    refs = read_json(bind(root, COHORT, hashes[COHORT]))["references"]
    with bind(root, SCORECARD, hashes[SCORECARD]).open(encoding="utf-8-sig", newline="") as src:
        scores = {(r["run_id"], r["question_id"], r["configuration"]): r for r in csv.DictReader(src)}
    files = {run: f"{folder}/koa_predictions.jsonl" for run, folder in RUNS.items()}
    predictions = {
        run: {row["id"]: row for row in json_lines(bind(root, path, hashes[path]))}
        for run, path in files.items()
    }
    require(all(len(rows) == 24 for rows in predictions.values()), "Roster KOA sai")
    ids = {ref["q_num"]: qid for qid, ref in refs.items()}
    projected = []
    for run, qnum, title, disposition, question_vi in CASES:
        qid = ids[qnum]
        row = predictions[run][qid]
        score = scores[run, qid, "E2"]
        output = row["outputs"]["E2"]
        require(disposition == output["disposition"] == score["runtime_disposition"], f"Trạng thái sai: {qnum}")
        require(sha256(output["text"].encode()).hexdigest() == score["candidate_answer_sha256"], f"Kết quả khác bản chấm: {qnum}")
        t0, tr = row["traces"]["initial"], row["traces"]["E2"]
        shared = row["shared"].get("E2", {})
        a, b = t0.get("evidence", []), tr.get("evidence", [])
        current = {rec["evidence_id"]: rec for rec in a + b}
        witnesses = output["citation_ids"]
        require(set(witnesses) <= {r["evidence_id"] for r in b}, f"Trích dẫn không thuộc bundle cuối: {qnum}")
        units = {u["unit_id"]: u for u in shared.get("units", [])}
        require(set(output["unit_ids"]) <= units.keys(), f"Đơn vị phát hành không có trong bản nháp: {qnum}")
        pre0 = tr.get("initial_pre", {}).get("observations", {})
        pre1 = tr.get("resolved_pre", {})
        correction = tr.get("corrective", {})
        corrective = correction.get("ran")
        obligations = [o["obligation_id"] for o in t0.get("plan", {}).get("obligations", [])]
        require(set(pre0) <= set(obligations) and set(pre1) <= set(obligations),
                f"Quyết định PRE thiếu nghĩa vụ tương ứng: {qnum}")
        stopped = tr.get("pre_stopped_generation")
        d1 = {o["unit_id"]: o for o in tr.get("decision_post", {}).get("observations", [])}
        neon = {o["unit_id"]: o for o in tr.get("neon_observations", [])}
        merge = {o["unit_id"]: o for o in shared.get("observations", [])}
        if qnum == "Q01":
            require(corrective and pre0["O2"]["verdict"] == "partial" and pre1["O2"]["verdict"] == "full", "Q01 sai trace")
            require(output["unit_ids"] == ["U1"] and merge["U1"]["counter"] == "clear", "Q01 sai verdict")
            note = ("Sau truy xuất bổ sung, PRE đổi nhãn của O2 từ đủ một phần sang đủ. "
                    "Chính sách phát hành giữ đơn vị U1 sau POST.")
        elif qnum == "Q17":
            require(d1["U1"]["counter"] == "conflict" and neon["U1"]["counter"] == "clear", "Q17 sai verdict")
            require(merge["U1"]["counter"] == "conflict" and output["unit_ids"] == ["U2"], "Q17 sai đầu ra")
            note = ("Bản nháp có đơn vị hỗ trợ cá thể hóa U1. Decision-1 báo xung đột; Neon báo không có xung đột. "
                    "Quy tắc tổng hợp giữ phán quyết xung đột. Đầu ra chỉ phát hành U2 và mất phần hỗ trợ cá thể hóa.")
        elif qnum == "Q18":
            require(corrective and stopped and not units and pre1["O1"]["verdict"] == "missing", "Q18 sai trace")
            note = ("Sau một lượt truy xuất bổ sung, PRE vẫn ghi thiếu bằng chứng cho O1. "
                    "Hệ thống dừng trước khi sinh bản nháp và trả về kết cục từ chối.")
        else:
            require(t0.get("failure") == {"code": "HTTP_400", "stage": "planner"} and not a and not b, "Q11 sai trace")
            note = "Lỗi HTTP 400 xuất hiện tại bộ lập kế hoạch truy vấn theo nghĩa vụ. Lượt thực thi dừng trước truy xuất."
        item = {
            "run": run, "qnum": qnum, "qid": qid, "title": title, "question_vi": question_vi,
            "disposition": disposition, "note": note, "file_hash": hashes[files[run]],
            "initial_evidence": [r["evidence_id"] for r in a],
            "admitted_evidence": [r["evidence_id"] for r in b], "citations": witnesses,
            "obligations": obligations, "pre0": pre0, "pre1": pre1,
            "corrective": corrective, "corrective_hits": [hit["evidence_id"] for hit in correction.get("hits", [])],
            "stopped": stopped,
            "unit_ids": list(units), "released": output["unit_ids"], "failure": t0.get("failure"),
            "decision1": d1, "neon": neon, "merge": merge,
            "sealed_correct": score["original_correct"], "corrected_correct": score["corrected_correct"],
            "evidence": current,
        }
        if local_text:
            item.update(question=row["question"], draft=shared.get("draft"), answer=output["text"],
                        obligations_local=[o["duty"] for o in t0.get("plan", {}).get("obligations", [])])
        projected.append(item)
    return projected


def code(value):
    return f"<code>{escape(str(value))}</code>"


def source_row(rec, local_text):
    pages = rec["pages"]
    page_label = str(pages[0]) if pages[0] == pages[1] else "–".join(map(str, pages))
    location = f"{SOURCE_LABEL[rec['source_id']]} · tr. {page_label}"
    parent = rec.get("parent_context")
    parent_html = f"<p>Ngữ cảnh đơn vị mẹ {code(parent['evidence_id'])}</p>" if parent else ""
    excerpt = f"<blockquote lang='en'>{escape(rec['text'])}</blockquote>" if local_text and rec.get("text") else ""
    return f"<li><strong>{escape(location)}</strong><div>{code(rec['evidence_id'])}</div>{parent_html}{excerpt}</li>"


def obligation_summary(obs):
    terms = {"full": "đủ", "partial": "đủ một phần", "missing": "thiếu", "conflict": "xung đột"}
    return ", ".join(f"{code(oid)} {escape(terms.get(item['verdict'], item['verdict']))}"
                     for oid, item in obs.items()) or "Chưa thực hiện"


def verdict_cell(data, uid):
    item = data.get(uid)
    if item is None:
        return "—"
    return code(item["support"]) + "<br>" + code(item["counter"])


def render_case(case, local_text):
    q = case["qnum"]
    label = escape(case["disposition"])
    if case["corrective"] is None:
        correction = "Chưa thực hiện"
    else:
        correction = (f"1 lượt, {len(case['corrective_hits'])} ứng viên theo hạng" if case["corrective"]
                      else "Không kích hoạt")
    evidence = [case["evidence"][key] for key in case["citations"]]
    rows = "".join(
        f"<tr><th scope='row'>{code(uid)}</th>"
        f"<td>{verdict_cell(case['decision1'], uid)}</td><td>{verdict_cell(case['neon'], uid)}</td>"
        f"<td>{verdict_cell(case['merge'], uid)}</td><td>{'Giữ' if uid in case['released'] else 'Bỏ'}</td></tr>"
        for uid in case["unit_ids"]
    )
    table = ("<div class='table-wrap' role='region' aria-label='Bảng phán quyết kiểm chứng' tabindex='0'><table>"
             "<caption>Kiểm chứng phát biểu sau khi sinh (POST)</caption>"
             "<thead><tr><th scope='col'>Đơn vị</th>"
             "<th scope='col'>Decision-1</th><th scope='col'>Kiểm chứng sâu bằng Neon</th><th scope='col'>Phán quyết tổng hợp</th>"
             "<th scope='col'>Phát hành</th></tr></thead><tbody>" + rows + "</tbody></table></div>"
             if rows else "<p class='muted'>Lượt chạy dừng trước POST.</p>")
    cite = ("<h3>Trích dẫn đã phát hành</h3><ul class='evidence'>"
            + "".join(source_row(e, local_text) for e in evidence) + "</ul>" if evidence else "")
    locator = ""
    if case["admitted_evidence"]:
        locator = "<details><summary>Các đơn vị trong gói bằng chứng cuối</summary><ul class='evidence'>"
        locator += "".join(source_row(case["evidence"][eid], local_text) for eid in case["admitted_evidence"])
        locator += "</ul></details>"
    full = ""
    if local_text:
        parts = [title_data for title_data in [("Câu hỏi lưu trữ", case.get("question")),
                                               ("Nghĩa vụ do bộ lập kế hoạch dự đoán", "\n".join(case["obligations_local"])),
                                               ("Bản nháp lưu trữ", case.get("draft")),
                                               ("Đầu ra lưu trữ", case.get("answer"))] if title_data[1]]
        full = "".join(f"<details><summary>{title}</summary><p lang='en' class='verbatim'>{escape(value)}</p></details>"
                       for title, value in parts)
    obligation_ids = ", ".join(map(code, case["obligations"])) or "Dừng trước khi có kế hoạch"
    initial = f"{len(case['initial_evidence'])} đơn vị" if not case["failure"] else "Chưa thực hiện"
    correction_ids = ""
    if case["corrective_hits"]:
        ids = ", ".join(map(code, case["corrective_hits"]))
        correction_ids = f"<details><summary>Ứng viên truy xuất bổ sung theo hạng</summary><p>{ids}</p></details>"
    return f"""
<article id="{q}" class="case" data-case="{q}" data-disposition="{label}">
  <div class="case-head"><div><p class="eyebrow">{q} · {HISTORY[case['run']]}</p>
  <h2>{case['title']}</h2></div>
  <span class="state {label.lower()}">{DISPOSITIONS[label]}</span></div>
  <p class="question"><strong>Câu hỏi đã lưu, diễn ý</strong><br>{escape(case['question_vi'])}</p>
  <p class="reading">{case['note']}</p>
  <dl class="steps">
    <div><dt>Lập kế hoạch theo nghĩa vụ</dt><dd>{obligation_ids}</dd></div>
    <div><dt>Truy xuất bằng chứng ban đầu</dt><dd>{initial}</dd></div>
    <div><dt>PRE ban đầu</dt><dd>{obligation_summary(case['pre0'])}</dd></div>
    <div><dt>Truy xuất bổ sung có giới hạn</dt><dd>{correction}</dd></div>
    <div><dt>Gói bằng chứng cuối</dt><dd>{len(case['admitted_evidence'])} đơn vị</dd></div>
    <div><dt>PRE cuối</dt><dd>{obligation_summary(case['pre1'])}</dd></div>
    <div><dt>Đơn vị đã phân rã</dt><dd>{', '.join(map(code, case['unit_ids'])) or 'Không có'}</dd></div>
    <div><dt>Phát hành có chọn lọc</dt><dd>{', '.join(map(code, case['released'])) or 'Không có'}</dd></div>
  </dl>
  {table}{cite}{locator}{correction_ids}{full}
  <details><summary>Nguồn bản ghi và đối chiếu nhãn</summary>
    <p>{HISTORY[case['run']]} · EV-ARAG · ID {code(case['qid'])}</p>
    <p>Điểm câu đúng ở lần chấm gốc {code(case['sealed_correct'])} · Điểm theo Tham chiếu KOA hiệu chỉnh (v2) {code(case['corrected_correct'])}</p>
    <p>SHA-256 của tệp dự đoán {code(case['file_hash'])}</p>
  </details>
</article>"""


def render(cases, local_text=False):
    navigation = "".join(f"<a href='#{c['qnum']}'>{c['qnum']} <span>{c['title']}</span></a>" for c in cases)
    description = ("Bản xem nội bộ có nguyên văn đã ghi và dành cho người được cấp quyền."
                   if local_text else "Câu hỏi được diễn ý. Trạng thái, ID bằng chứng và vị trí nguồn lấy từ dấu vết đã khóa.")
    style = (HERE / "replay.css").read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{SAFETY_POLICY}">
<title>KOA · Phát lại EV-ARAG ngoại tuyến</title><style>{style}</style></head>
<body><a class="skip" href="#cases">Bỏ qua điều hướng</a>
<header><div class="shell hero"><p class="eyebrow">Tập phát triển hỏi đáp hướng dẫn KOA</p>
<h1>Phát lại EV-ARAG ngoại tuyến</h1>
<p>Evidence-Verified Agentic Retrieval-Augmented Generation</p>
<p class="mode">Chế độ phát lại · 0 yêu cầu mô hình</p>
</div></header>
<main class="shell" id="cases"><p class="intro">{description} Nghiên cứu chưa có người thẩm định lâm sàng đủ chuyên môn. Nhãn KOA được xây dựng với hỗ trợ của AI.</p>
<p class="intro">PRE là kiểm tra mức đủ của bằng chứng trước khi sinh. Bảng POST ghi hai trường đã lưu là <code>support</code> (căn cứ) và <code>counter</code> (phản chứng). Dấu gạch ngang biểu thị bước không có phán quyết.</p>
<nav aria-label="Chọn ca minh họa">{navigation}</nav>
{''.join(render_case(c, local_text) for c in cases)}
</main>
</body></html>\n"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--include-local-text", action="store_true", help="Chỉ tạo bản xem riêng, có nội dung nguồn giới hạn quyền")
    args = parser.parse_args()
    target = args.out.resolve()
    if args.include_local_text and target.is_relative_to(HERE.parent):
        parser.error("Chọn đường dẫn bản xem nội bộ nằm ngoài thư mục bàn giao")
    if target.exists() and target != HERE / "replay.html":
        parser.error("Chọn đường dẫn đích chưa tồn tại")
    target.write_text(render(projection(args.workspace.resolve(), args.include_local_text), args.include_local_text), encoding="utf-8", newline="\n")
    print("Đã đối chiếu 4 ca EV-ARAG với dự đoán và bảng chấm đã khóa. Số yêu cầu mô hình: 0.")


if __name__ == "__main__":
    main()
