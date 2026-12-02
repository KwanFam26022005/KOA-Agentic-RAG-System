# Kịch bản video: một câu hỏi bị EV-ARAG mổ xẻ như thế nào

**Thời lượng bản dựng:** 1 phút 39 giây · **Ca chạy:** Q01, lần lặp gia cố, ID `D1C-016cd3e19f` · **Chữ trên hình:** tiếng Anh · **Phụ đề:** tiếng Việt, tùy chọn

Video không giới thiệu kiến trúc trước. Người xem cầm theo **câu hỏi Q01** và thấy nó bị cắt, đo, ghép lại qua từng bước. Sơ đồ kiến trúc chỉ hiện ra ở cảnh cuối, khi camera kéo lùi và quỹ đạo của câu hỏi tự vẽ thành sơ đồ.

## 1. Nguyên tắc rút ra từ research

| Nguồn | Họ làm gì | Áp dụng vào video |
| --- | --- | --- |
| 3Blue1Brown, nguyên tắc *concrete before abstract* ([FAQ](https://www.3blue1brown.com/faq/), [phỏng vấn](https://blog.dropbox.com/topics/work-culture/grant-sanderson-channels-his-passion-for-math-into-marvelously-i)) | Mở bằng một ví dụ cụ thể, sau đó mới khái quát | Mở bằng câu Q01. Tên các agent chỉ xuất hiện khi chúng đang làm việc trên câu đó. Sơ đồ tổng quát để cuối cùng |
| Transformer Explainer ([paper](https://arxiv.org/abs/2408.04619), [repo](https://github.com/poloclub/transformer-explainer)) | Theo một input duy nhất qua toàn mô hình, chuyển qua lại giữa tầng cấu trúc và tầng phép toán | Mỗi bước có hai tầng: cảnh rộng cho biết câu hỏi đang ở đâu, cảnh cận mở “hộp” để thấy cơ chế bên trong (5 câu hỏi PRE, 8 câu hỏi POST, 8 ghế của bundle) |
| LLM Visualization của Bycroft ([repo](https://github.com/bbycroft/llm-viz)) | Mô hình 3D luôn hiện diện, phần đang chạy sáng lên, lời giải thích đi song song | Một **minimap** nhỏ ở góc luôn cho biết câu hỏi đang ở bước nào. Không dùng thanh tiêu đề kiểu slide |
| RAGViz ([paper](https://arxiv.org/abs/2411.01751)) | Nối từng phần câu trả lời về đúng đoạn tài liệu đã tạo ra nó | Ở cảnh cuối, mỗi vế câu trả lời bắn tia ngược về **cụm chữ gốc** trong guideline đã được trích dẫn |

**Ngữ pháp hình ảnh dùng xuyên suốt**

- **Màu là danh tính.** O1 (xét nghiệm không phù hợp) luôn màu xanh lạnh. O2 (xét nghiệm đầu tay) luôn màu hổ phách. Vế câu hỏi, thẻ nghĩa vụ, phần chữ được tô trong bằng chứng và vế câu trả lời của cùng nghĩa vụ đều mang cùng màu.
- **Vật thể là dữ liệu thật.** Thẻ bằng chứng hiển thị câu trích dẫn nguyên văn và mã 4 ký tự (`794b`, `0c21`, `becf`). Không dùng khối trang trí trừu tượng.
- **Không có slide.** Camera không cắt cảnh. Mọi chuyển cảnh là camera bay, zoom vào hoặc kéo lùi theo một vật thể đang chuyển động.
- **Thứ không xảy ra cũng phải hiện.** Neon bị bỏ qua, nên cổng Neon vẫn hiện nhưng đóng. Hệ thống không cần từ chối, nên lối ra ABSTAIN vẫn hiện nhưng tối.

## 2. Dữ liệu thật của Q01 dùng trong video

Nguồn: [replay.html](../src/demo/replay.html), [scene.py](../tools/demo/scene.py) và kho bằng chứng `evidence_units.jsonl`. Câu hỏi và câu trả lời là bản diễn ý của trace đã khóa.

- **Câu hỏi:** *Which imaging tests are inappropriate for diagnosing knee OA, and which is first-line when imaging is warranted?*
- **Kế hoạch:** O1 về kỹ thuật không phù hợp để chẩn đoán. O2 về kỹ thuật đầu tay khi có chỉ định chụp.
- **Truy xuất ban đầu:** 8 đơn vị, gồm 4 ACSQHC, 3 NICE và 1 VA/DoD.
- **PRE lần 1:** O1 `full`, O2 `partial`.
- **Truy xuất bổ sung:** 1 lượt, 8 ứng viên theo hạng.
- **Gói cuối, theo thứ tự đóng gói:** `794b`, `becf`, `0c21`, rồi `c4f5`, `365e`, `070a`, `6163`, `6901`.
- **PRE lần 2:** O1 `full`, O2 `full`.
- **Bản nháp:** 1 đoạn, phân rã thành `U1`.
- **POST:** support `supported`, counter `clear`. Không gửi Neon.
- **Phát hành:** `FULL`, trích dẫn `794b`, `0c21`, `becf`.

**Câu trích nguyên văn cần dùng trên thẻ**

| Mã | Nguồn | Câu trích |
| --- | --- | --- |
| `794b` | ACSQHC 2024, tr. 22, QS2 | “MRI, CT and ultrasound are not appropriate investigations to diagnose knee osteoarthritis.” |
| `0c21` | ACSQHC 2024, tr. 22, QS2 (đơn vị mẹ của `794b`) | “Imaging is not routinely used to diagnose knee osteoarthritis… When clinically warranted, X-ray is the first-line imaging.” |
| `becf` | VA/DoD 2026, tr. 23, Rec. 1 | “…we suggest against magnetic resonance imaging, computed tomography, and ultrasound.” |
| `6163` | NICE NG226 2022, tr. 6, 1.1.1 | “Diagnose osteoarthritis clinically without imaging in people who: are 45 or over and…” |
| `6901` | NICE NG226 2022, tr. 15, 1.5.4 | “Do not routinely use imaging for follow-up or to guide non-surgical management…” |
| `365e` | ACSQHC 2024, tr. 17, QS1 | “…A diagnosis of knee osteoarthritis can be confidently made based on this assessment.” |
| `c4f5` | ACSQHC 2024, QS3 | “Information about knee osteoarthritis and treatment options is discussed with the patient.” |

**Suy luận từ code, cần ghi chú khi dùng.** Trong [`pack_evidence`](../src/ev_arag/method.py), ID được ghim luôn đứng đầu, tiếp theo là kết quả truy xuất mới, rồi mới đến bằng chứng cũ. Ba ID `794b`, `becf`, `0c21` đứng đầu gói cuối và không có trong danh sách ứng viên mới, nên đó là ba ID được ghim từ witness của PRE lần 1. Năm ứng viên mới vào gói, ba ứng viên còn lại (`6f8f`, `ed84`, `b21b`) không còn chỗ vì giới hạn 8 đơn vị.

**Những điều trace không ghi lại, video không được khẳng định:**

- Witness nào thuộc O1, witness nào thuộc O2. Video chỉ hiện tập ghim chung.
- Lý do PRE đổi O2 từ `partial` sang `full`. Video chỉ cho thấy bối cảnh đã đổi: các đơn vị NICE và ACSQHC mới nói rõ chẩn đoán lâm sàng không cần chụp. Video không nói đơn vị nào khiến nhãn đổi.
- Nguyên văn kế hoạch, bản nháp và trường phân rã của U1. Video dùng bản diễn ý và gắn nhãn `PARAPHRASED`.

## 3. Kịch bản phân cảnh

Cột **Cơ chế** ghi đúng hàm trong code mà cảnh đang minh họa, để người xem kỹ thuật có thể đối chiếu.

### Cảnh 0 · Câu hỏi đứng một mình · 0:00–0:07

**Hình:** Màn hình tối. Câu Q01 hiện từng từ ở chính giữa, chữ serif lớn, như được gõ vào. Không có logo hay sơ đồ.

**Camera:** Đẩy chậm vào câu chữ.

**Chuyển động:** Khi câu hoàn tất, hai cụm *“which imaging tests are inappropriate”* và *“which is first-line”* sáng lên lần lượt, xanh rồi hổ phách. Chữ *“and”* ở giữa rung nhẹ, báo trước chỗ sẽ bị cắt.

**Chữ trên hình:** `Q01 · archived run · paraphrased`

**Lời dẫn:** “Một câu hỏi, nhưng thật ra là hai câu hỏi.”

### Cảnh 1 · Hydrogen cắt câu thành nghĩa vụ · 0:07–0:17

**Cơ chế:** `plan_question()` tạo tối đa 4 obligation, mỗi cái có `duty`, `applicability`, `conditions`, `corrective_query`.

**Hình:** Một đường sáng chạy dọc chữ *“and”* và câu tách đôi. Mỗi nửa trôi sang một bên, gập lại và mở ra thành một **thẻ nghĩa vụ** dày như một tấm kính.

- Mặt trước thẻ O1: *Identify imaging tests inappropriate for diagnosis.*
- Mặt trước thẻ O2: *Identify the first-line test* và thêm nhãn điều kiện *when imaging is warranted*. Cụm điều kiện bay ra khỏi câu gốc và gắn thành một cái chốt riêng trên thẻ.

**Cận cảnh:** Thẻ O2 lật mặt sau để lộ trường `corrective_query`, mờ và có nhãn `held for later`. Đây là chi tiết gài cho cảnh 4: truy vấn bổ sung đã được soạn sẵn ngay từ bước lập kế hoạch.

**Camera:** Lùi ra cho hai thẻ cùng nằm trong khung, sau đó lướt sang phải theo một tia sáng đi về phía kho tài liệu.

**Chữ trên hình:** `HYDROGEN · PLANNER` và nhãn trường dạng monospace trên thẻ.

### Cảnh 2 · Truy xuất bằng một truy vấn chung · 0:17–0:27

**Cơ chế:** `initial_context()` dùng một truy vấn viết lại, MiniLM xếp hạng cục bộ, `pack_evidence()` đóng gói tối đa 8 đơn vị trong giới hạn byte.

**Hình:** Hai thẻ nghĩa vụ chiếu chung một tia vào **thư viện guideline**: các kệ đứng theo chiều sâu, mỗi kệ là một nguồn (ACSQHC, NICE, VA/DoD, EULAR…). Tia sáng là truy vấn đã viết lại, không phải câu gốc.

**Chuyển động:** Tám thẻ bằng chứng rút ra khỏi kệ và bay về một **khay 8 ô**. Thẻ bay theo đường vòng, nguồn xa đến sau. Màu viền của thẻ theo nguồn. Thẻ `794b` khi đến khay kéo theo một sợi chỉ nối với thẻ mẹ `0c21`, minh họa phần parent context.

**Cận cảnh:** Lướt qua mặt thẻ `794b`. Cụm *“MRI, CT and ultrasound are not appropriate”* tự tô màu xanh O1.

**Chữ trên hình:** `MiniLM · rank → pack · 8 / 8 slots`, kèm đếm nguồn `ACSQHC 4 · NICE 3 · VA/DoD 1`.

### Cảnh 3 · PRE thẩm vấn từng nghĩa vụ · 0:27–0:41

Đây là cảnh “mở hộp” quan trọng nhất của nửa đầu video.

**Cơ chế:** `pre_verify()` hỏi Decision-1 **5 câu trắc nghiệm cho mỗi nghĩa vụ**: `support`, `primary`, `additional`, `premise`, `condition`. Mỗi câu chỉ được chọn trong danh sách có sẵn, không cho trả lời tự do.

**Hình:** Thẻ O1 trượt vào trước khay. Năm vòng khóa xếp chồng hiện quanh thẻ, giống bộ khóa số.

- Vòng `support` quay qua sáu nấc `full · partial · missing · refuted · conflict · uncertain` rồi dừng ở **full**.
- Vòng `primary` và `additional` không xoay ra chữ. Chúng **bắn tia vào thẻ cụ thể trong khay**, cho thấy witness là một ID có thật trong gói.
- Vòng `condition` dừng ở một nhãn điều kiện.

Thẻ O2 vào sau và đi qua đúng năm vòng đó. Vòng `support` dừng ở **partial**. Thẻ O2 có một khe hở hình chữ nhật phát sáng hổ phách, để lộ phần còn thiếu.

**Kết cảnh:** Các thẻ được witness chỉ vào nhận một **chốt ghim** kim loại. Video hiện ba chốt trên `794b`, `0c21`, `becf` nhưng không gán chốt nào cho O1 hay O2. Mục 2 giải thích lý do.

**Chữ trên hình:** `DECISION-1 · PRE · 5 bounded questions per obligation`, sau đó `O1 FULL · O2 PARTIAL`.

**Lời dẫn:** “Trước khi viết một chữ nào, hệ thống hỏi: bằng chứng đã đủ cho từng yêu cầu chưa?”

### Cảnh 4 · Truy xuất bổ sung và trò “tranh ghế” · 0:41–0:55

**Cơ chế:** `_correct()` chỉ lấy `corrective_query` của nghĩa vụ chưa `full`, tìm với `exclude=` các ID đã có trong gói, rồi `pack_evidence(pinned=…, previous=…)`. Gói vẫn giới hạn 8 ô.

**Hình:** Mặt sau thẻ O2 sáng lên. Truy vấn `held for later` từ cảnh 1 tách khỏi thẻ và bắn vào thư viện. Chỉ O2 phát tia, O1 đứng yên.

**Chuyển động, phần chính của cảnh:**

1. Các thẻ đã có trong khay phủ một lớp màng mờ để thư viện bỏ qua chúng (`exclude`).
2. Tám ứng viên mới bay về và xếp hàng chờ theo thứ hạng 1–8.
3. Ba thẻ có ghim giữ nguyên chỗ, các ghim sáng lên.
4. Năm thẻ cũ không có ghim bị nhấc khỏi khay và trôi ra sau.
5. Ứng viên hạng 1–5 lần lượt vào năm ô trống. Ứng viên hạng 6–8 bay tới, không còn ô và rơi khỏi khung.

**Cận cảnh:** Thẻ NICE `6163` vào ô. Cụm *“Diagnose osteoarthritis clinically without imaging”* sáng lên **bằng màu hổ phách nhạt**, vì nó nói về chuyện *khi nào cần chụp*. Đây chỉ là bối cảnh mới, không phải lời giải thích cho nhãn PRE.

**Chữ trên hình:** `1 corrective pass · 8 ranked · 3 pinned kept · 5 admitted · 3 overflow`

### Cảnh 5 · PRE chạy lại · 0:55–1:01

**Cơ chế:** Gói đã thay đổi nên `pre_verify(cell, "pre_corrected", …)` chạy lại.

**Hình:** Thẻ O2 đi qua năm vòng khóa lần nữa, lần này nhanh hơn. Vòng `support` dừng ở **full** và khe hở hổ phách khép lại. Hai thẻ nghĩa vụ cùng đổi viền sang màu xanh lá.

**Chuyển động:** Một tấm lưới hiện ra ở cổng ra của khay. Chỉ những ID là witness của nghĩa vụ đủ điều kiện mới đi qua được lưới, tạo thành **danh sách trích dẫn được phép**. Ở Q01, lưới cho qua đúng ba thẻ có ghim.

**Chữ trên hình:** `O1 FULL · O2 FULL → permitted citation IDs`

### Cảnh 6 · Hydrogen viết, rồi tự tháo rời bản nháp · 1:01–1:13

**Cơ chế:** `draft_answer()` chỉ cho trích dẫn ID trong danh sách được phép và chặn nếu sai (`DRAFT_CITATION_NOT_ALLOWED`). `decompose()` giữ nguyên văn đoạn, gán `obligation_ids`, `proposition`, `qualifiers`, `citation_ids`, `support_sets`.

**Hình:** Câu trả lời được viết ra trên một mặt phẳng.

- Vế *“MRI, CT and ultrasound are inappropriate for diagnosis”* mang màu xanh.
- Vế *“X-ray is first-line when indicated”* mang màu hổ phách.
- Các thẻ trích dẫn `[794b] [0c21] [becf]` bay từ lưới vào chỗ trong câu.

**Cận cảnh bóc lớp:** Camera vòng ra sau mặt phẳng. Đoạn văn tách thành nhiều lớp mỏng nằm song song, giống bản vẽ phân rã:

- lớp `span`: nguyên văn, không sửa chữ nào
- lớp `obligation_ids`: O1 + O2
- lớp `qualifiers`: “for diagnosis”, “when indicated”
- lớp `citation_ids`
- lớp `support_sets`

Một khung bao lấy cả hai vế và đóng dấu **U1**. Đây là điểm người xem cần thấy: hai vế được kiểm chứng như **một đơn vị**.

**Chữ trên hình:** `HYDROGEN · DRAFT → DECOMPOSE · 1 paragraph = 1 unit (U1)`

### Cảnh 7 · POST kiểm U1 bằng 8 phép đo · 1:13–1:25

**Cơ chế:** `post_verify()` hỏi Decision-1 **8 câu cho mỗi unit**: `support`, `covers`, `dependencies`, `counter`, `citations`, `qualifiers`, `scope`, `structure`. `escalation_targets()` quyết định có gọi Neon hay không.

**Hình:** U1 nằm giữa một vòng tám thiết bị đo xếp quanh nó. Các thiết bị lần lượt bật:

- `support`: chọn một bộ witness, và tia sáng nối U1 với đúng các thẻ đó
- `covers`: tia tách về hai thẻ nghĩa vụ, O1 và O2 đều sáng
- `citations`: từng mã trích dẫn trong câu nối về cụm chữ khớp trên thẻ bằng chứng
- `counter`: **thiết bị quét toàn bộ 8 thẻ trong khay, kể cả thẻ không được trích dẫn**. Tia quét dừng một nhịp ở `6163` (NICE) và `6901`, sau đó chuyển xanh, nghĩa là có liên quan nhưng không mâu thuẫn. Kết quả: `clear`.
- `qualifiers`, `scope`, `structure`: lướt nhanh, đều qua

**Kết cảnh:** Ở rìa khung có một **cổng Neon** màu tím vẫn đóng. Một dòng nhỏ ghi `no flag → Neon skipped`. Người xem phải thấy được rằng cổng đó có tồn tại, chỉ là lượt này không cần mở.

**Chữ trên hình:** `DECISION-1 · POST · 8 checks per unit`, sau đó `supported · clear`.

**Lời dẫn:** “Sau khi viết, mỗi phát biểu bị kiểm lại, kể cả với những tài liệu nó không trích.”

### Cảnh 8 · Phát hành và truy ngược nguồn · 1:25–1:33

**Cơ chế:** `release(shared, "dependency")` chọn kết cục `FULL`, `PARTIAL`, `CONFLICT` hoặc `ABSTAIN` và giữ đoạn đủ điều kiện theo thứ tự trong bản nháp.

**Hình:** Bốn cánh cửa xếp hàng trong chiều sâu, ứng với `FULL`, `PARTIAL`, `CONFLICT` và `ABSTAIN`. U1 bay qua cửa **FULL**. Ba cửa còn lại mờ, mỗi cửa ghi tên một ca thật đã đi qua đó: Q17 qua `PARTIAL`, Q18 qua `ABSTAIN`.

**Cảnh truy ngược kiểu RAGViz:** Câu trả lời cuối dừng ở tiền cảnh. Từ mỗi vế, một tia mảnh chạy ngược về cụm chữ nguyên văn trên thẻ nguồn:

- vế xanh nối về `794b` và `becf`
- vế hổ phách nối về câu *“When clinically warranted, X-ray is the first-line imaging”* trong `0c21`

**Chữ trên hình:** `FULL · ACSQHC 794b · ACSQHC 0c21 · VA/DoD becf`

### Cảnh 9 · Kéo lùi: đường đi chính là kiến trúc · 1:33–1:40

**Hình:** Camera kéo lùi thật xa. Mọi vật thể mờ đi, chỉ còn **vệt sáng** mà câu hỏi đã đi qua. Vệt sáng tự vẽ thành sơ đồ EV-ARAG: Plan → Retrieve → PRE → (vòng Corrective) → Draft → Decompose → POST → (Neon) → Release. Vòng corrective sáng vì Q01 đã đi qua nó. Nhánh Neon nét đứt vì Q01 không đi qua.

**Chữ trên hình:** `EV-ARAG` và tên đầy đủ *Evidence-Verified Agentic RAG*.

**Lời dẫn:** “Đó là kiến trúc. Bạn vừa đi qua nó với một câu hỏi.”

## 4. Minimap và nhịp độ

- **Minimap** ở góc dưới phải, khoảng 180 × 40 px, là sơ đồ thu nhỏ của cảnh 9 nhưng hiện từ đầu video dưới dạng mờ. Bước đang chạy sáng lên, bước đã qua giữ màu nhạt. Nhờ đó cảnh cuối cho cảm giác “à, ra là cái này”, không phải một hình mới.
- **Nhịp:** cảnh rộng 2–3 giây, cận cảnh cơ chế 6–10 giây. Không cảnh nào dưới 5 giây, để người xem kịp đọc chữ trên thẻ.
- **Chữ:** tối đa 1 dòng tiêu đề và 1 dòng số liệu cùng lúc. Lời giải thích dài đưa vào lời dẫn hoặc phụ đề, không đặt trên hình.

## 5. Bản dựng

Các mốc ở mục 3 là thời gian dự kiến của kịch bản. Video có chữ tiếng Anh trên hình và phụ đề tiếng Việt tùy chọn. [Xem video Q01](https://cdn.jsdelivr.net/gh/KwanFam26022005/KOA-Agentic-RAG-System@main/assets/demo/ev-arag-flight.mp4) · [Phụ đề tiếng Việt](../assets/demo/ev-arag-flight.vi.srt)

Mười phân cảnh dùng chung một camera trong Manim Community 0.19.0. Dữ liệu minh họa và các đoạn trích nằm trong [scene.py](../tools/demo/scene.py). Chuyển động, khung hình và chú thích nằm trong [q01_explainer.py](../tools/demo/q01_explainer.py).

Để dựng bản 1080p từ thư mục gốc của repo, dùng môi trường có Manim 0.19.0, FFmpeg và các phông Georgia, Bahnschrift, Consolas, Segoe UI Symbol.

```powershell
python -m manim -r 1920,1080 --fps 24 tools/demo/q01_explainer.py Q01Explainer
ffmpeg -i media/videos/q01_explainer/1080p24/Q01Explainer.mp4 -i assets/demo/ev-arag-flight.vi.srt -map 0:v -map 1:s -c:v copy -c:s mov_text -metadata:s:s:0 language=vie -disposition:s:0 0 -movflags +faststart media/q01-1080p.vi.mp4
```
