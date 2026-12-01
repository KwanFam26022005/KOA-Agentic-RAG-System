# Danh mục thuật ngữ và ký hiệu khoa học

Bản chuẩn dùng chung cho báo cáo, hình, poster, bài bảo vệ và demo. Tên đề tài chính thức là **Xây dựng hệ thống Agentic-RAG hỗ trợ hỏi đáp y tế có kiểm chứng.** Định danh lưu trữ chỉ dùng để truy xuất hiện vật và tái lập.

## Phương pháp và cấu hình

| Mã lưu trữ | Tên khoa học | Nhãn | Nghĩa và phạm vi |
|---|---|---|---|
| E0 | Retrieval-Augmented Generation without Runtime Verification | RAG | Sinh tăng cường truy xuất, dùng lập kế hoạch, truy xuất và bản nháp chung với RAG+POST. Có hợp đồng kiểm tra cấu trúc, không qua kiểm chứng ngữ nghĩa khi chạy. |
| E1 | RAG with Post-generation Verification | RAG+POST | Kiểm chứng bản nháp chung bằng Decision-1, kiểm chứng sâu có điều kiện bằng Neon và phát hành có chọn lọc. |
| E2 | Evidence-Verified Agentic Retrieval-Augmented Generation | EV-ARAG | Kiến trúc sinh tăng cường truy xuất tác tử có kiểm chứng bằng chứng. Bổ sung kiểm tra mức đủ và truy xuất bổ sung có giới hạn trước khi sinh, rồi kiểm chứng và phát hành theo chính sách đã khóa. |
| E2-D | Evidence-Verified Agentic RAG with Dependency Closure | EV-ARAG+DC | Phát lại xác định chính sách đóng theo phụ thuộc trên trạng thái kiểm chứng của EV-ARAG. Cấu hình mở rộng chỉ thay chính sách phát hành. |
| V0 | Generative Verifier using Hydrogen | Hydrogen | Bộ kiểm chứng sinh kết quả phân loại có cấu trúc trên cặp phát biểu–nguồn MedAESQA. |
| V1 | Native Decision-based Verifier using Decision 1 | Decision-1 | Bộ kiểm chứng chọn nhãn rời rạc từ tập phương án hữu hạn. |
| V2 | Decision-based Verifier with Conditional Neon Escalation | Decision-1 + Neon | Chia sẻ quyết định ban đầu, phân loại lại bằng Neon một lần khi rơi vào điều kiện đã khóa. |

“Evidence-Verified” mô tả các thao tác kiểm chứng quan sát được. Tên gọi không hàm ý kiểm chứng đúng ở mọi ca, thuật toán mới, hiệu quả lâm sàng hay ưu thế thực nghiệm. Lập kế hoạch, truy xuất có điều kiện và kiểm chứng là các vai trò quan sát được trong mã đóng băng. Tra cứu cụm tên đầy đủ và “EV-ARAG” không tìm thấy kết quả trùng rõ trong các kết quả liên quan đã xem. Kết quả tra cứu tên không thiết lập tính mới hay chứng nhận độc quyền. Tên và các bí danh phù hợp với phân biệt giữa truy xuất thích nghi, sinh có căn cứ, kiểm chứng và chọn lọc đầu ra trong y văn.

## Đối tượng nghiên cứu và phiên bản

| Định danh lưu trữ | Tên dùng trong học thuật | Loại đối tượng |
|---|---|---|
| KOA-GuidelineBench rc0.2.0 | KOA Guideline Evidence Corpus · Kho bằng chứng hướng dẫn KOA | Kho 276 đơn vị bằng chứng từ năm ấn bản nguồn. |
| EA_HOLDOUT24 | KOA Guideline QA Development Cohort · Tập phát triển hỏi đáp hướng dẫn KOA | 24 ý định từng được sử dụng, gồm 20 ý định kho đáp ứng ít nhất một phần. |
| Historical locked reference | Original KOA Reference · Tham chiếu KOA gốc | Phiên bản nhãn và nghĩa vụ tham chiếu trước hiệu chỉnh. |
| EA_HOLDOUT24-reference-v2 | Corrected KOA Reference (v2) · Tham chiếu KOA hiệu chỉnh (v2) | Phiên bản điều chỉnh có đối chiếu nguồn. |
| KOA-AR20-v1 | Bilingual Retrieval Evaluation · Đánh giá truy xuất song ngữ | Thực nghiệm 1. |
| MedAESQA (OSF v1) | MedAESQA | Bộ dữ liệu ngoài đã công bố. |
| Selected MedAESQA pairs | MedAESQA Citation-Support Evaluation Subset · Tập con đánh giá căn cứ trích dẫn MedAESQA | 120 cặp phát biểu–nguồn, 39 nhóm liên quan. |
| Task 21 MedAESQA | Initial External Verifier Evaluation · Đánh giá bộ kiểm chứng ngoài ban đầu | Lần đầu của Thực nghiệm 2. |
| Task 21 KOA | Initial End-to-End Evaluation · Đánh giá đầu cuối ban đầu | Lần đầu của Thực nghiệm 3. |
| Task 21R final-v2 | Hardened Replication · Lần lặp gia cố | Lặp Thực nghiệm 2 và 3 trên cùng kế hoạch mẫu. |
| Task 21A | Benchmark Validity Audit · Kiểm toán tính xác đáng của đánh giá | Kiểm tra tham chiếu, ràng buộc chứng cứ và đối chiếu điểm. |
| Task 21B | Reference Remediation and Stored-Output Reassessment · Hiệu chỉnh tham chiếu và đánh giá lại đầu ra lưu trữ | Thủ tục đảm bảo chất lượng. |

Tên ba thực nghiệm là **Bilingual Retrieval Evaluation**, **External Verifier Evaluation**, **End-to-End KOA Evaluation**. Nhãn lần chạy chung là **Initial Evaluation** (Đánh giá ban đầu) và **Hardened Replication** (Lần lặp gia cố). Phiên bản điểm gồm **Original Evaluation** (Điểm gốc đã niêm phong), **Source-grounded Reassessment** (Rà soát theo nguồn với phạm vi tham chiếu gốc) và **Corrected Reference Evaluation** (Đánh giá theo tham chiếu hiệu chỉnh, dùng điểm lưu trữ và đánh giá lại có mục tiêu). **RQ1–RQ3** lần lượt là tính khả thi kỹ thuật, chất lượng và độ tin cậy của câu trả lời, lợi ích so sánh và đánh đổi tính toán. Ánh xạ lịch sử là RQ-P1 → RQ1, RQ-P2 → RQ2, RQ-P3 → RQ3. C1–C3 tương ứng với kiến trúc nguyên mẫu, kho song ngữ và khung đánh giá, phân tích thực nghiệm các đánh đổi.

## Thành phần và vai trò

| English | Tiếng Việt | Loại |
|---|---|---|
| Obligation-aware Query Planner | Bộ lập kế hoạch truy vấn theo nghĩa vụ | Hydrogen, xuất ngôn ngữ, truy vấn, nghĩa vụ và tín hiệu phạm vi. Quyết định phạm vi nguồn là bước riêng, xác định. |
| Targeted Query Reformulation | Diễn đạt lại truy vấn có mục tiêu | Truy vấn do bộ lập kế hoạch cung cấp, điều phối xác định ghép phần truy vấn bổ sung theo nghĩa vụ. |
| Evidence Retrieval | Truy xuất bằng chứng | MiniLM đa ngữ chạy cục bộ, xếp hạng và đóng gói có thứ tự theo nguồn. |
| Pre-generation Evidence Sufficiency Verification (PRE) | Kiểm tra mức đủ của bằng chứng trước khi sinh | Decision-1, quyết định phân loại theo nghĩa vụ trên toàn gói, kèm điều kiện và ID chứng cứ. |
| Bounded Corrective Retrieval | Truy xuất bổ sung có giới hạn | Điều phối một lượt với truy vấn theo nghĩa vụ chưa đầy đủ, giữ chứng cứ đã ghim, kiểm tra lại khi gói thay đổi. |
| Evidence-grounded Answer Generation | Sinh câu trả lời có căn cứ | Hydrogen, với các ID được phép dẫn và hợp đồng nháp có đoạn. |
| Claim Decomposition | Phân rã phát biểu | Hydrogen và kiểm tra biên đoạn xác định. Một đơn vị là đoạn nguyên văn bảo toàn ngữ cảnh, có thể gồm nhiều vế. |
| Post-generation Claim Verification (POST) | Kiểm chứng phát biểu sau khi sinh | Decision-1, đánh giá các đoạn của nháp cùng gói bằng chứng. |
| Conditional Deep Verification | Kiểm chứng sâu có điều kiện | Neon, kiểm tra lại những đơn vị được đánh dấu, giữ nguyên văn bản nháp. |
| Verification Verdict Aggregation | Tổng hợp phán quyết kiểm chứng | Hàm xác định giữ phán quyết âm cứng và xử lý bất đồng theo thuộc tính. |
| Claim-level Selective Release | Phát hành có chọn lọc theo phát biểu | Chính sách xác định trên đoạn kiểm chứng và neo cấu trúc. |
| Evidence-aware Abstention | Từ chối trả lời dựa trên bằng chứng | Kết cục khi không có đoạn đủ điều kiện phát hành, tách với lỗi kỹ thuật. |
| Dependency-constrained Release | Phát hành có ràng buộc phụ thuộc | Chính sách phát lại EV-ARAG+DC, đóng trên các đoạn đủ điều kiện và phụ thuộc bắt buộc. |
| Reference-grounded LLM-as-a-Judge | Chấm ngữ nghĩa có đối chiếu tham chiếu bằng mô hình ngôn ngữ | Hydrogen ở quy trình đánh giá ngoại tuyến. Phân biệt phán đoán ngữ nghĩa với ràng buộc ID và đoạn chứng cứ. |

Tên mô hình hiển thị là Hydrogen, Decision-1 và Neon. Trong chuỗi nhãn cấu hình và hình biểu đồ, “Decision-1” dùng dấu nối ASCII. Khóa lưu trữ “Decision 1” ở tên thương mại được giữ trong bảng cấu hình kỹ thuật. Chat có cấu trúc dùng OpenRouter Chat Completions. PRE và POST dùng OpenRouter native Decisions. Tuyến đã khóa là Google AI Studio, không có chuyển tuyến dự phòng. Đọc mã phiên bản từ manifest riêng từng lần chạy.

## Ký hiệu toán học

Dấu ngoặc trên gói bằng chứng chỉ bước truy xuất. Ký hiệu viết tay trong Word có thể dùng chữ đứng O, K, E, C cho các đối tượng tương ứng nếu công thức Unicode và diễn giải giữ cùng nghĩa.

| Ký hiệu | Định nghĩa |
|---|---|
| \(i,j\) | Chỉ số câu hỏi và chỉ số cục bộ của nghĩa vụ \(o\) hoặc đơn vị phát biểu \(c\). |
| \(m,r\) | Chỉ số cấu hình và lần thực thi khi cần so sánh. |
| \(q_i\) | Câu hỏi đầu vào. |
| \(\mathcal K\) | Kho bằng chứng hướng dẫn đã khóa. |
| \(\mathcal O_i\), \(o_{ij}\) | Danh sách nghĩa vụ dự đoán lúc chạy và một nghĩa vụ trong danh sách. Tham chiếu ngoại tuyến có nhãn riêng. |
| \(\mathcal E_i^{(0)},\mathcal E_i^{(+)}\) | Gói bằng chứng ban đầu và danh sách ứng viên bổ sung theo hạng. |
| \(\mathcal E_i^{(1)},\mathcal E_i^{(*)}\) | Gói đã đóng lại sau truy xuất bổ sung nếu chạy và gói cuối dùng trong đường thực thi. |
| \(s_{ij}\) | Quyết định PRE có kiểu gồm nhãn mức đủ, loại điều kiện, ID chứng cứ và ID điều kiện nếu có. |
| \(a_i\), \(\mathcal C_i\), \(c_{ij}\) | Bản nháp, danh sách đơn vị kiểm chứng nguyên văn theo thứ tự, và một đơn vị trong danh sách. |
| \(v_{ij}\), \(\mathbf v_i\) | Phán quyết đã tổng hợp theo trường cho một đơn vị và chuỗi các phán quyết. |
| \(\pi_{\mathrm{rel}},\hat a_i\) | Chính sách phát hành và câu trả lời đã phát hành (kèm kết cục, dấu vết). |
| \(\mathcal D,\mathcal D_{\mathrm{addr}}\) | 24 ý định trong tập phát triển KOA và 20 ý định kho có thể đáp ứng toàn phần hoặc một phần. |
| \(y_i^{(m,r)}\) | Chỉ báo đúng nghiêm ngặt của câu \(i\) ở cấu hình \(m\), lần \(r\), theo đúng phiên bản chấm đang trình bày. |

Gói bổ sung được đóng theo thứ tự ghim, ứng viên theo hạng, rồi các mục cũ còn phù hợp. Khử trùng lặp theo ID và áp giới hạn gói. Dùng giả mã cho các nhánh và quyết định phân loại. Đây là diễn giải vận hành, không có điểm tin cậy đã hiệu chuẩn hay hàm mục tiêu huấn luyện trong quy trình.

## Thước đo

Mọi tỷ lệ trong bảng là số đơn vị thỏa điều kiện ở cột tử chia cho số đơn vị ở cột mẫu. Phân biệt điểm ban đầu, chấm lại theo nguồn và điểm hiệu chỉnh. Chỉ dùng CAC, PRE, POST, KOA, QA, RAG, RRF, LLM và những viết tắt thực sự cần thiết trong mỗi hiện vật. Đơn vị thiếu đánh giá được giữ theo hợp đồng mẫu số hoặc bỏ khỏi mẫu số điều kiện. Tỷ lệ có mẫu số bằng 0 để trống.

| Tên | Tử số | Mẫu số và đơn vị | Nguồn, thiếu dữ liệu và diễn giải |
|---|---|---|---|
| Correct-answer Coverage (CAC) · Độ bao phủ câu đúng | \(\sum_{i\in\mathcal D_{\mathrm{addr}}}y_i^{(m,r)}\), với \(y=1\) khi đúng và có nội dung thực chất hoặc đáp án một phần có điều kiện được chấm đúng | \(\lvert\mathcal D_{\mathrm{addr}}\rvert=20\) ý định có thể đáp ứng | Nhãn ngữ nghĩa theo phiên bản chấm. Thiếu nhãn, lỗi kỹ thuật, chỉ nêu giới hạn và từ chối không có điểm. Đo độ đúng trên mẫu kế hoạch có thể đáp ứng. |
| Answered Coverage · Độ bao phủ trả lời | Có kết cục phát hành, gồm đầy đủ, một phần và trình bày khác biệt nguồn | 24 ý định kế hoạch | Kết cục thực thi. Thiếu, lỗi kỹ thuật và từ chối không đóng góp tử số. Có thể gồm văn bản chỉ nêu giới hạn nếu đã phát hành. |
| Conditional Correctness · Độ đúng có điều kiện | Đúng nghiêm ngặt trong số đáp án được phân loại kiểu nội dung | Đáp án thực chất hoặc một phần có điều kiện có kiểu đã xác định | Nhãn ngữ nghĩa. Bỏ từ chối, lỗi, chỉ nêu giới hạn và đáp án chưa có kiểu. Bản thông thường giữ nhãn đúng sai không chắc ở mẫu số nếu đã có kiểu, bản xác định loại thêm các nhãn này. Đọc cùng độ bao phủ trả lời. |
| Essential Obligation Coverage · Độ bao phủ nghĩa vụ thiết yếu | Nghĩa vụ thiết yếu được chấm đáp ứng đầy đủ | 31 nghĩa vụ thiết yếu trong kế hoạch | Nhãn nghĩa vụ tham chiếu. Thiếu, một phần và lỗi không có điểm đầy đủ. Đo độ đầy đủ tham chiếu. |
| Claim Support Rate · Tỷ lệ phát biểu có căn cứ | Phát biểu lâm sàng được chứng cứ hỗ trợ đầy đủ | Phát biểu lâm sàng xác định được nhãn | Phân đoạn và nhãn ngữ nghĩa. Bỏ trường hợp mơ hồ và đầu ra không có phát biểu chấm được. Có thể thay đổi vì phân đoạn lại. |
| Citation Entailment Rate · Tỷ lệ trích dẫn hàm chứa phát biểu | Cặp phát biểu–trích dẫn được chấm hàm chứa đầy đủ | Cặp xác định được nhãn | Nhãn ngữ nghĩa theo cặp, bỏ cặp mơ hồ và trường hợp không tạo cặp. Kiểm valid ID và provenance dùng mẫu số khác. |
| Qualifier Preservation Rate · Tỷ lệ bảo toàn điều kiện | Phát biểu giữ đầy đủ điều kiện | Phát biểu có điều kiện áp dụng và được phân xử | Nhãn ngữ nghĩa. Bỏ không áp dụng, bất định và lỗi không có phát biểu. |
| Appropriate Disposition Rate · Tỷ lệ kết cục phù hợp | Đáp án thực chất phù hợp, đáp án nêu giới hạn phù hợp hoặc từ chối có lý do | 24 ý định kế hoạch | Nhãn ngữ nghĩa và quy tắc kết cục ngoại tuyến. Thiếu, lỗi, chưa phân xử và đáp án chỉ phù hợp một phần không đóng góp tử. |
| Unjustified Abstention Rate · Tỷ lệ từ chối không thỏa đáng | Từ chối tránh được do thiếu truy xuất hoặc do kiểm chứng khi gói đủ theo chấm | 24 ý định kế hoạch | Chấm gói bằng chứng và quy tắc tham chiếu. Nguyên nhân chưa rõ, lỗi hoặc chưa chạy không tạo điểm tử. |
| Technical Failure Rate · Tỷ lệ lỗi kỹ thuật | Ô kế hoạch có kết cục lỗi kỹ thuật | Ý định KOA hoặc cặp MedAESQA kế hoạch, ghi rõ theo bảng | Trạng thái thực thi. Chưa chạy ghi riêng khi không có kết cục lỗi, request retry và lỗi đã khôi phục không là ô lỗi mới. |
| Coverage@8 · Độ bao phủ nghĩa vụ ở 8 kết quả | Nghĩa vụ có ít nhất một ID bằng chứng được chấp nhận trong 8 kết quả đầu | Nghĩa vụ của mỗi biến thể ngôn ngữ | Ánh xạ ID truy xuất. Bảng chính lấy trung bình hai biến thể rồi trung bình theo 20 ý định. Báo kèm micro trên 52 nghĩa vụ-biến thể. Đánh giá đã lưu có đầy đủ đầu ra. |
| Accuracy · Độ chính xác phân loại MedAESQA | Số cặp khớp nhãn gộp | 120 cặp kế hoạch (hoặc các cặp hợp lệ khi ghi rõ) | Nhãn quan hệ công bố, SUPPORT, CONTRADICT, NEI (gộp Neutral và Not Relevant). Lỗi hoặc chưa chạy là cột riêng có 0 điểm trong phân tích kế hoạch. |
| Macro-F1 | Trung bình số học F1 theo ba lớp, với \(F1=2TP/(n_{\mathrm{ref}}+n_{\mathrm{pred}})\) | Ba lớp chính | TP là dự đoán đúng lớp, \(n_{\mathrm{ref}}, n_{\mathrm{pred}}\) là số cặp tham chiếu và dự đoán lớp. Lỗi không là lớp có F1, vẫn thuộc mẫu số theo nhãn thật. |
| False Acceptance Rate · Tỷ lệ chấp nhận sai | Dự đoán SUPPORT khi nhãn tham chiếu khác SUPPORT | 90 cặp tham chiếu âm kế hoạch | MedAESQA. Lỗi và chưa chạy giữ ở mẫu số kế hoạch và không tính là chấp nhận sai. |
| False Rejection Rate · Tỷ lệ bác bỏ sai | Dự đoán hợp lệ CONTRADICT hoặc NEI khi nhãn tham chiếu SUPPORT | 30 cặp tham chiếu dương kế hoạch | MedAESQA. Lỗi không phải phán quyết bác bỏ, giữ ở mẫu số kế hoạch. |

Định nghĩa chi phí nêu rõ khoản có metadata từ nhà cung cấp, dự phòng thận trọng, dự phóng theo từng cấu hình hoặc chi tiêu vật lý cộng dồn. Chi phí trên mỗi câu đúng bằng chi phí đã nêu chia số câu được chấm đúng trong cùng điều kiện. Độ trễ dịch vụ đã lưu dùng trung vị (P50) và phân vị 95 (P95), trong phạm vi request của cấu hình. Đối chiếu tỷ lệ tuyệt đối dùng điểm phần trăm. Biên độ theo quy tắc chấm là phân tích độ nhạy. Các khoảng bootstrap khi được báo phải nêu đơn vị ghép cặp và khác biệt so với biên độ quy tắc chấm.

## Giới hạn cách gọi

Dùng “tập phát triển đã tiếp xúc”, “nhãn KOA có hỗ trợ AI”, “lần lặp gia cố trên cùng tập” và “nguyên mẫu nghiên cứu”. Tránh “vanilla RAG”, “held-out test set”, “unseen independent test set”, “clinician-validated gold standard”, “fully blinded”, “independent clinical validation” cho nghiên cứu này, và tên ngầm khẳng định an toàn hoặc hiệu quả. Giữ biên bản không có người thẩm định lâm sàng đủ chuyên môn. Giữ mã nội bộ ở phụ lục và tài liệu tái lập. Nguồn quy chiếu là các hợp đồng chạy, mã phương pháp, mã chấm, sổ căn cứ và đối chiếu tham chiếu cùng thư mục bàn giao.

