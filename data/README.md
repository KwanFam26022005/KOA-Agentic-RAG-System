# Dữ liệu chiếu để đối chiếu kết quả nghiên cứu

| Tệp | Đơn vị | Nội dung |
|---|---|---|
| `retrieval_scores.csv` | 200 ô biến thể câu hỏi–cấu hình | 20 ý định song ngữ, 5 cấu hình và số nghĩa vụ có bằng chứng phù hợp trong 8 vị trí đầu. |
| `external_relations.csv` | 240 dòng cặp–lần chạy | 120 cặp MedAESQA ở mỗi lần, nhãn quan hệ đã công bố, 3 dự đoán và trạng thái chuyển kiểm chứng sâu. |
| `koa_scorecard.csv` | 192 ô | 24 câu × 4 cấu hình × 2 lần. Điểm đúng gốc, đọc lại theo nguồn, đối chứng quy tắc gốc và tham chiếu hiệu chỉnh cùng kết cục đã lưu. |
| `expected_results.json` | Bảng và thông tin căn cứ | Kết quả tổng hợp theo hợp đồng, băm của nguồn và của Tham chiếu KOA hiệu chỉnh (v2). |

Mã cột và định danh lưu trữ được giữ để đối chiếu với hồ sơ gốc. Xem `src/docs/scientific_nomenclature.md` để tra nhãn khoa học. Các tệp chứa bản chiếu kết quả và nhãn rời rạc. Dữ liệu để tra nguồn đầy đủ, nội dung hướng dẫn và chứng cứ nguyên văn có điều kiện truy cập riêng. Nhãn KOA có hỗ trợ AI và thuộc tập phát triển đã tiếp xúc. Không có người thẩm định lâm sàng đủ chuyên môn trong nghiên cứu này. MedAESQA cung cấp nhãn quan hệ do người chú giải trong tập ngoài. [Dữ liệu MedAESQA](https://doi.org/10.17605/OSF.IO/ydbzq)
