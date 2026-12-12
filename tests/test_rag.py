"""Kiểm tra phần tra tài liệu (RAG) không cần Ollama: nhúng giả bằng túi từ, LanceDB thật trong thư mục tạm."""

import math
import re
from types import SimpleNamespace

import pytest

from sidekick.rag import KnowledgeBase, content_terms, keyword_overlap

MENU = ("Thực đơn quán Gió Biển\n\nMón đặc biệt là mì Quảng cá lóc giá 45.000 đồng. Quán mở cửa từ 6 giờ sáng đến "
        "2 giờ chiều, đóng cửa ngày thứ Hai.\n\nChủ quán là chị Trần Mai Anh. Số điện thoại đặt bàn: 0905 000 111.")
CLUB = ("Quy chế câu lạc bộ Robot Sao Mai.\n\nPhí thành viên mỗi học kỳ là 350.000 đồng. Thủ kho là Phạm Thị Hồng "
        "Nhung, mượn kit Arduino tối đa 10 ngày.\n\nLịch sinh hoạt cố định 18 giờ 30 tối thứ Năm tại phòng B2.07.")


def fake_embed(texts):
    """Vector túi từ (bỏ dấu) chuẩn hóa: câu cùng từ thì gần nhau, đủ để thử logic nhận/loại đoạn."""
    out = []
    for text in texts:
        vec = [0.0] * 256
        for w in content_terms(text) or {"_"}:
            vec[hash(w) % 256] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        out.append([v / norm for v in vec])
    return out


@pytest.fixture
def kb(tmp_path, monkeypatch):
    settings = SimpleNamespace(db_dir=tmp_path / "db", documents_dir=tmp_path / "docs", rag_top_k=3,
                               rag_max_distance=0.5, rag_focus_max_distance=0.72, rag_max_chars=900)
    base = KnowledgeBase(settings)
    monkeypatch.setattr(base, "embed", fake_embed)
    for name, text in [("Quy che CLB.txt", CLUB), ("Thuc don.txt", MENU)]:
        (tmp_path / name).write_text(text, encoding="utf-8")
        base.ingest_file(tmp_path / name)
    return base


def test_keyword_overlap_ignores_question_words():
    assert content_terms("phí thành viên là bao nhiêu vậy") == {"phi", "thanh", "vien"}
    assert keyword_overlap("Phí thành viên bao nhiêu", CLUB) == 1.0  # bỏ dấu, không phân biệt hoa thường
    assert keyword_overlap("giá vàng hôm nay", MENU) < 0.67  # chỉ trùng chữ "giá": không đủ để bỏ qua tìm web


def test_ingest_copies_file_and_focuses_on_it(kb, tmp_path):
    assert (tmp_path / "docs" / "Thuc don.txt").exists()
    assert kb.focus_document == kb.last_document == "tài liệu/Thuc don.txt"


def test_search_prefers_new_document_but_still_finds_older_one(kb):
    def sources(query):
        return {h["source"] for h in kb.search(query, prefer=kb.focus_document)}

    assert sources("món đặc biệt giá bao nhiêu") == {"tài liệu/Thuc don.txt"}
    # đang hỏi tài liệu mới gửi (thực đơn) nhưng hỏi về tài liệu cũ: vẫn tìm ra
    assert "tài liệu/Quy che CLB.txt" in sources("phí thành viên câu lạc bộ robot")
    assert "tài liệu/Quy che CLB.txt" in sources("ai là thủ kho")
    assert sources("Python là gì") == set()  # câu không liên quan: không kéo tài liệu vào


def test_reingest_replaces_old_chunks(kb, tmp_path):
    before = kb.table.count_rows()
    kb.ingest_file(tmp_path / "Thuc don.txt")
    assert kb.table.count_rows() == before


def test_document_chunks_spread_over_long_document(kb, tmp_path):
    long_doc = tmp_path / "Dai.txt"
    long_doc.write_text("\n\n".join(f"Chương {i}. " + f"Nội dung riêng của chương {i}. " * 40 for i in range(1, 13)),
                        encoding="utf-8")
    kb.ingest_file(long_doc)
    chunks = kb.document_chunks("tài liệu/Dai.txt")
    ids = [int(re.search(r"#(\d+)$", c["id"]).group(1)) for c in chunks]
    assert len(chunks) == 4 and ids[0] == 0 and ids[-1] >= 10  # có cả phần đầu lẫn phần cuối, không chỉ mở đầu
    assert all(len(c["text"]) <= 600 for c in chunks)


def test_unsupported_file_type_is_refused(kb, tmp_path):
    bad = tmp_path / "anh.png"
    bad.write_bytes(b"\x89PNG")
    with pytest.raises(ValueError, match="Chưa hỗ trợ"):
        kb.ingest_file(bad)


def test_drop_files_ingests_each_path():
    from sidekick.app import Api

    got, errors = [], []
    ui = SimpleNamespace(error=errors.append)
    api = Api.__new__(Api)
    api._ui, api._core = ui, None
    api.drop_files(["C:/a.pdf"])
    assert errors and "khởi động" in errors[-1]  # app chưa sẵn sàng: báo, không lỗi
    api._core = SimpleNamespace(ingest_file=got.append)
    api.drop_files(["C:/a.pdf", "C:/b.docx"])
    assert got == ["C:/a.pdf", "C:/b.docx"]
    api.drop_files([])
    assert "📎" in errors[-1]  # không lấy được đường dẫn: chỉ cách dùng nút 📎
