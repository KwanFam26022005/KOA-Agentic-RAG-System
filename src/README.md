# Tái lập nghiên cứu EV-ARAG

**Xây dựng hệ thống Agentic-RAG hỗ trợ hỏi đáp y tế có kiểm chứng.**

Evidence-Verified Agentic Retrieval-Augmented Generation (EV-ARAG) kết hợp lập kế hoạch truy vấn theo nghĩa vụ, truy xuất bằng chứng song ngữ, kiểm tra mức đủ trước khi sinh (PRE), truy xuất bổ sung có giới hạn, kiểm chứng phát biểu sau khi sinh (POST) và phát hành có chọn lọc. Đây là nguyên mẫu nghiên cứu hỏi đáp theo hướng dẫn thoái hóa khớp gối (KOA). Nghiên cứu chưa có người thẩm định lâm sàng đủ chuyên môn. Nhãn KOA được xây dựng có hỗ trợ AI và sử dụng trên tập phát triển đã tiếp xúc.

## Chạy từ gói mã nguồn

Mở dòng lệnh tại thư mục `src/` của gói nộp. Dữ liệu chiếu nằm ở thư mục `data/` cùng cấp. Cần Python 3.10 trở lên. Trình kiểm tra bảng dùng thư viện chuẩn, các hàm chấm lưu trữ và các bản chiếu trong gói.

```powershell
python -B -X utf8 verify_results.py
```

Lệnh kiểm toàn vẹn SHA-256 của tệp, tính lại Coverage@8 và các tương phản cặp từ 200 ô truy xuất, tính lại ma trận nhầm lẫn, Accuracy, Macro-F1 và các tỷ lệ lỗi cho 120 cặp MedAESQA mỗi lần chạy. Lệnh cũng tính lại Độ bao phủ câu đúng (CAC) từ 192 ô KOA, bốn cách đối chiếu điểm và hai chẩn đoán độ nhạy. Chi phí và độ trễ trong dữ liệu là các thống kê đã lưu. Kiểm tra lại các khoản từ nhật ký gốc cần workspace nghiên cứu được cấp quyền.

Mở `demo/replay.html` bằng trình duyệt. Chọn Q01 để quan sát chuyển từ đủ một phần sang đủ ở PRE sau truy xuất bổ sung, Q17 để xem phán quyết xung đột được giữ và đoạn bị bỏ, Q18 để xem từ chối trả lời, Q11 để xem lỗi HTTP 400 ở Đánh giá ban đầu. Trang hiển thị bốn lượt đã lưu và chạy ngoại tuyến với 0 yêu cầu mô hình. Câu hỏi trong bản phát lại được diễn ý bằng tiếng Việt, các ID, vị trí nguồn và trạng thái được lấy từ bản ghi. Các ID nghĩa vụ do bộ lập kế hoạch tạo được đọc trong phạm vi từng câu.

## Bản đồ hiện vật và cấu hình

| Thư mục | Nội dung | Tương ứng trong báo cáo |
|---|---|---|
| `ev_arag/` | Phương pháp EV-ARAG: lập kế hoạch, PRE, POST, chính sách phát hành, gọi mô hình. | Chương 3 |
| `retrieval/` | Mô-đun truy xuất song ngữ được kế thừa (`dv_ogec_rag/`) và bộ chấm đánh giá truy xuất. | Chương 3 và 4 (truy xuất song ngữ) |
| `evaluation/` | Hợp đồng phương pháp, cấu hình Đánh giá ban đầu, chấm MedAESQA và KOA. | Chương 4 |
| `hardened_run/` | Mã thực thi, định tuyến, giới hạn chi phí và kiểm tra hồi quy của Lần lặp gia cố. | Chương 4 |
| `scoring_correction/reproduce.py` | Chấm và đối chiếu theo Tham chiếu KOA hiệu chỉnh (v2), dùng khi có hồ sơ nội bộ. | Chương 4 (tham chiếu hiệu chỉnh) |
| `demo/` | Trang phát lại ngoại tuyến bốn ca Q01, Q17, Q18, Q11. | Hình 3.1; ca Q17 ở Chương 4 |
| `docs/scientific_nomenclature.md` | Danh mục tên khoa học, thuật ngữ Việt–Anh, ký hiệu và định nghĩa thước đo. | Danh mục ký hiệu |
| `verify_results.py` | Tính lại toàn bộ bảng số liệu từ `../data/`. | Bảng chương 4 |
| `package_files.json` | Băm SHA-256 của từng tệp và đường dẫn cũ tương ứng (`previous_paths`). | — |
| `../data/` | Bản chiếu số và nhãn phân loại, kết quả đối chiếu và băm của nguồn. | — |

Tên thư mục trong gói nộp được đặt lại cho dễ đọc. Đối chiếu với workspace nghiên cứu:

| Gói nộp | Workspace nghiên cứu |
|---|---|
| `ev_arag/` | `research_improvement_task20/` |
| `retrieval/` | `research_improvement_task18/candidate/` và `research_improvement_task18/evaluation/` |
| `evaluation/` | `research_improvement_task21/` |
| `hardened_run/` | `research_improvement_task21r/` |
| `scoring_correction/` | `research_remediation_task21b/` |
| `../data/` | `recorded_results/` |

Các tệp `data/expected_results.json` và `ev_arag/protocol.json` giữ nguyên đường dẫn workspace vì chúng ghi nguồn gốc và mã băm của hiện vật gốc.

| Định danh lưu trữ | Tên dùng trong báo cáo | So sánh thực nghiệm |
|---|---|---|
| E0 | RAG | Dùng kế hoạch, gói ban đầu và nháp chung với RAG+POST, kiểm tra cấu trúc. |
| E1 | RAG+POST | Kiểm chứng bản nháp chung, kiểm chứng sâu có điều kiện và phát hành có chọn lọc. |
| E2 | EV-ARAG | Thêm PRE và truy xuất bổ sung có giới hạn vào quy trình kiểm chứng và phát hành. |
| E2-D | EV-ARAG+DC | Phát lại xác định cùng trạng thái EV-ARAG với chính sách đóng theo phụ thuộc. |
| V0 | Hydrogen | Kiểm chứng sinh kết quả có cấu trúc trên cặp phát biểu–nguồn MedAESQA. |
| V1 | Decision-1 | Kiểm chứng chọn nhãn rời rạc từ tập phương án hữu hạn. |
| V2 | Decision-1 + Neon | Kiểm chứng sâu có điều kiện trên quyết định được chia sẻ. |

Hydrogen dùng bí danh yêu cầu `google/gemini-4-hydrogen`, phiên bản catalog `google/gemini-4-hydrogen-20261112`, cho lập kế hoạch, sinh nháp, phân rã và chấm ngữ nghĩa. Decision-1 dùng `google/gemini-decision-1`, phiên bản catalog `google/gemini-decision-1-20261111`, cho PRE và POST. Neon dùng `google/gemini-4-neon`, phiên bản catalog `google/gemini-4-neon-20261118`, cho kiểm chứng sâu có điều kiện. Định tuyến được khóa trên Google AI Studio qua cổng OpenRouter. Hydrogen và Neon dùng Chat Completions, Decision-1 dùng native Decisions. Bộ truy xuất cục bộ là `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` tại revision `86741b4e3f5cb7765a600d3a3d55a0f6a6cb443d`. Môi trường thực nghiệm đã ghi Python 3.11.9, NumPy 2.4.6, PyTorch 2.9.1 và Transformers 4.57.6. Môi trường đó cần cho các thành phần mô hình, còn trình kiểm tra bảng chỉ cần Python.

## Kết quả đối chiếu

Kho bằng chứng hướng dẫn KOA có 276 đơn vị từ năm hướng dẫn, gồm 90 đơn vị hướng dẫn và 186 đơn vị nguyên tử. Tập phát triển hỏi đáp hướng dẫn KOA có 24 ý định, trong đó kho đáp ứng đầy đủ 16, đáp ứng một phần 4 và thiếu nội dung cho 4. Mẫu số CAC là 20 ý định kho có thể đáp ứng. Tập con đánh giá căn cứ trích dẫn MedAESQA có 120 cặp trong 39 nhóm liên quan. Đánh giá ban đầu và Lần lặp gia cố sử dụng cùng kế hoạch mẫu.

| Kết quả | Đánh giá ban đầu | Lần lặp gia cố |
|---|---:|---:|
| Accuracy MedAESQA, Hydrogen | 66/120 | 70/120 |
| Accuracy MedAESQA, Decision-1 | 65/120 | 66/120 |
| Accuracy MedAESQA, Decision-1 + Neon | 61/120 | 63/120 |
| CAC theo điểm gốc, RAG / RAG+POST / EV-ARAG / EV-ARAG+DC | 9 / 10 / 12 / 12 trên 20 | 13 / 13 / 12 / 12 trên 20 |
| CAC theo tham chiếu hiệu chỉnh, theo cùng thứ tự | 10 / 10 / 12 / 12 trên 20 | 13 / 13 / 12 / 12 trên 20 |

Coverage@8 trung bình theo 20 ý định song ngữ của MiniLM là 76,25%. MedCPT đạt 45,00%. BM25 có tiêu đề, RRF chỉ văn bản và RRF có tiêu đề đều đạt 52,50%. RRF là hợp nhất hạng nghịch đảo (Reciprocal Rank Fusion). Độ bao phủ ID bằng chứng được đo trong phép đánh giá truy xuất. Độ đúng đầu cuối được chấm trên tập phát triển KOA. Điểm RAG thay đổi ở Q03 trong Đánh giá ban đầu do rà soát theo nguồn dưới hợp đồng gốc. Ở Lần lặp gia cố, Decision-1 + Neon có một lỗi kỹ thuật cuối cùng ở MedAESQA. Trong hai lần chạy, quan sát trên các trạng thái có thể ghép cặp cho thấy phát lại đóng theo phụ thuộc tái tạo 47 đầu ra EV-ARAG.

## Tái lập đầy đủ trong workspace được cấp quyền

Định danh Tham chiếu KOA hiệu chỉnh (v2) là `EA_HOLDOUT24-reference-v2`. Trong workspace, tệp `research_remediation_task21b/corrected_reference.json` có SHA-256 `50a57ec014fcba15f627ecf60ce6b1eff4a1361a56ff0fafd2c1b88a0e39c84a`.

Từ gốc workspace nghiên cứu có kho gốc, kết quả, nhãn đã lưu và môi trường đã chuẩn bị, chạy các lệnh đọc và đối chiếu sau. Các lệnh dùng đường dẫn của workspace (cột phải của bảng đối chiếu ở trên). Chúng tái tính từ bản ghi và giữ các lượt đã khóa. Thao tác dựng demo ghi một tệp HTML trình bày.

```powershell
& ./.venv/Scripts/python.exe -B -X utf8 research_remediation_task21b/reproduce.py verify
& ./.venv/Scripts/python.exe -B -m pytest -q research_improvement_task21 research_improvement_task21r/test_runtime.py research_improvement_task21r/test_final.py -p no:cacheprovider
& ./.venv/Scripts/python.exe -B -m unittest discover -s research_improvement_task20/tests -q
& ./.venv/Scripts/python.exe -B -X utf8 final_academic_delivery_task22/demo/replay.py --out final_academic_delivery_task22/demo/replay.html
```

Ba tệp kết quả đánh giá lại được tái tạo để so sánh byte, đối chiếu 1.438 tệp lịch sử theo băm. Có thể kiểm lại vị trí và câu trích dẫn tham chiếu trong năm PDF gốc bằng lệnh `python -B -X utf8 research_remediation_task21b/reproduce.py verify-source` trong môi trường đã có PyMuPDF. Đợt kiểm tra hồi quy dùng phản hồi mô phỏng hoặc trace lưu và có tổng cộng 110 kiểm tra đạt. Trên bản sao gốc có quyền đọc, tùy chọn `--include-local-text` của trình dựng demo lưu bản xem nội bộ tại đường dẫn riêng ngoài thư mục bàn giao. Tùy chọn này dùng văn bản đầu vào, bản nháp, đầu ra và chứng cứ nguyên văn đã lưu.

Giữ chỉ mục, snapshot mô hình, kho và ledger ở đúng đường dẫn tương đối được ghi trong `method_freeze.json`, các protocol và khóa đầu vào. Những thành phần này cần để đối chiếu runtime gốc đầy đủ. Mẫu `.env.example` có trường trống. Các điểm vào giao tiếp nhà cung cấp được giữ làm hồ sơ mã nguồn của nghiên cứu. Chạy các lệnh kiểm tra ở trên trong phạm vi đóng băng.

## Dữ liệu, quyền sử dụng và giới hạn

Bản chiếu trong gói giữ số đếm, điểm, nhãn, kết cục và định danh tối thiểu để đối chiếu. Các tệp hướng dẫn, toàn văn kho, câu hỏi và tham chiếu đầy đủ của tập KOA, đoạn PubMed, phản hồi nhà cung cấp, sổ SQLite, checkpoint, cache và trọng số mô hình lưu tại nguồn được cấp quyền. Vị trí tệp gốc và băm được ghi trong `../data/expected_results.json` và protocol. Những bản ghi đó cần cho việc kiểm tra nguồn, ràng buộc chứng cứ và chấm lại chi tiết. Quyền truy cập workspace, quyền tái phân phối và quyền truy cập API là các vấn đề riêng.

Metadata DataCite ghi CC0-1.0 cho dữ liệu lắng đọng MedAESQA. Tóm tắt bài báo PubMed có điều khoản quyền riêng theo từng nguồn, vì vậy bản chiếu chỉ chuyển nhãn và kết quả phân loại. Năm hướng dẫn được định danh trong báo cáo để tra quyền và phiên bản tại nguồn phát hành. Gói này dành cho bàn giao học thuật. Mã và dữ liệu đi kèm theo quyền hiện có của chủ sở hữu và điều kiện của từng nguồn. [Dữ liệu MedAESQA](https://doi.org/10.17605/OSF.IO/ydbzq) · [Metadata DataCite](https://api.datacite.org/dois/10.17605/osf.io/ydbzq) · [Chính sách NLM](https://www.ncbi.nlm.nih.gov/home/about/policies/)

Thiết kế ghép cặp trên tập nhỏ giới hạn suy rộng. Phần đối chiếu có thể kiểm toán bằng replay xác định. Phán đoán ngữ nghĩa đã lưu phụ thuộc vào tham chiếu và người chấm có hỗ trợ AI, với cùng họ mô hình giữa thành phần sinh và một bộ chấm. Kết quả giữ giá trị mô tả trong phạm vi nghiên cứu. An toàn, hiệu quả lâm sàng và ưu thế của EV-ARAG trên câu hỏi chưa từng tiếp xúc còn cần bằng chứng.
