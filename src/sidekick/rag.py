"""Kho kiến thức: cắt tài liệu (Markdown, TXT, PDF, Word) thành đoạn, nhúng bằng bge-m3, lưu trong LanceDB."""

from __future__ import annotations

import re
import shutil
import sys
import time
from pathlib import Path

import lancedb
import ollama

from .config import Settings, load_settings

TABLE = "chunks"
MAX_CHUNK_CHARS = 1200
DOC_CHUNK_CHARS = 800
DOCUMENT_TYPES = {".pdf", ".docx", ".txt", ".md"}


def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        import io

        from pypdf import PdfReader

        # Có file PDF bị thừa vài byte trước "%PDF" (gặp thực tế: b'\n%PDF') -> bỏ phần thừa rồi mới đọc.
        data = path.read_bytes()
        start = data.find(b"%PDF")
        if start < 0:
            raise ValueError("File không phải PDF hợp lệ.")
        reader = PdfReader(io.BytesIO(data[start:]), strict=False)
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    if suffix == ".docx":
        import docx

        return "\n\n".join(p.text for p in docx.Document(str(path)).paragraphs)
    if suffix in {".txt", ".md"}:
        return path.read_text(encoding="utf-8", errors="replace")
    raise ValueError(f"Chưa hỗ trợ loại file {suffix} (dùng PDF, Word .docx, TXT, MD)")


def chunk_text(text: str, max_chars: int = DOC_CHUNK_CHARS) -> list[str]:
    """Cắt văn bản dài (PDF hay xuống dòng lung tung) thành các đoạn ~max_chars, ngắt ở cuối câu."""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"(?<![.!?:\n])\n(?!\n)", " ", text)  # nối dòng bị ngắt giữa câu
    sentences = re.split(r"(?<=[.!?])\s+|\n{2,}", text)
    chunks, buf = [], ""
    for sent in (s.strip() for s in sentences):
        if not sent:
            continue
        if buf and len(buf) + len(sent) > max_chars:
            chunks.append(buf.strip())
            buf = ""
        buf += sent + " "
    if buf.strip():
        chunks.append(buf.strip())
    return chunks


def split_document(path: Path, source: str) -> list[dict]:
    if path.suffix.lower() == ".md":
        return [{**c, "id": f"{source}#{i}", "source": source} for i, c in enumerate(split_markdown(path, path.parent))]
    parts = chunk_text(extract_text(path))
    return [
        {"id": f"{source}#{i}", "source": source, "title": f"{path.stem} (phần {i + 1})", "text": t}
        for i, t in enumerate(parts)
    ]


def split_markdown(path: Path, root: Path) -> list[dict]:
    """Mỗi mục '## ...' là một đoạn; tài liệu không có tiêu đề thì cắt theo đoạn văn."""
    text = path.read_text(encoding="utf-8")
    source = path.relative_to(root).as_posix()
    doc_title = path.stem
    if m := re.search(r"^# (.+)$", text, re.MULTILINE):
        doc_title = m.group(1).strip()

    sections = re.split(r"^## ", text, flags=re.MULTILINE)
    chunks: list[dict] = []
    if len(sections) > 1:
        for sec in sections[1:]:
            title, _, body = sec.partition("\n")
            chunks.append({"title": title.strip(), "text": body.strip()})
    else:
        buf = ""
        for para in re.split(r"\n\s*\n", text):
            if buf and len(buf) + len(para) > MAX_CHUNK_CHARS:
                chunks.append({"title": doc_title, "text": buf.strip()})
                buf = ""
            buf += para + "\n\n"
        if buf.strip():
            chunks.append({"title": doc_title, "text": buf.strip()})

    return [
        {"id": f"{source}#{i}", "source": source, **c}
        for i, c in enumerate(chunks)
        if c["text"]
    ]


class KnowledgeBase:
    def __init__(self, settings: Settings):
        self.settings = settings
        settings.db_dir.mkdir(parents=True, exist_ok=True)
        self.db = lancedb.connect(str(settings.db_dir))
        # Tài liệu gửi gần nhất (kể cả từ lần mở app trước): để hiểu "tài liệu này", "file vừa gửi".
        self.last_document: str | None = self._newest_document()
        # Tài liệu đang được hỏi: đặt khi vừa gửi file, bỏ khi "làm mới". Trong lúc này mọi câu hỏi tự do
        # đều tra trong tài liệu đó, không cần nhắc "trong tài liệu".
        self.focus_document: str | None = None

    def _newest_document(self) -> str | None:
        docs = self.settings.documents_dir
        files = [p for p in docs.glob("*") if p.suffix.lower() in DOCUMENT_TYPES] if docs.exists() else []
        return f"tài liệu/{max(files, key=lambda p: p.stat().st_mtime).name}" if files else None

    @property
    def table(self):
        if TABLE not in self.db.table_names():
            return None
        return self.db.open_table(TABLE)

    def is_empty(self) -> bool:
        return self.table is None

    def clear(self) -> None:
        if TABLE in self.db.table_names():
            self.db.drop_table(TABLE)

    def warmup(self) -> None:
        """Nạp embedding model vào RAM trước (lần đầu ~2.4 giây) để câu hỏi đầu tiên không phải chờ."""
        try:
            self.embed(["khởi động"])
        except Exception as e:
            print(f"[rag] chưa nạp được embedding model: {e}")

    def embed(self, texts: list[str]) -> list[list[float]]:
        options = {"num_gpu": 0} if self.settings.embed_on_cpu else None
        resp = ollama.embed(
            model=self.settings.embed_model, input=texts, options=options, keep_alive=self.settings.llm_keep_alive
        )
        return resp.embeddings

    def _embed_rows(self, chunks: list[dict], batch: int = 16) -> list[dict]:
        rows = []
        for i in range(0, len(chunks), batch):
            part = chunks[i : i + batch]
            vectors = self.embed([f"{c['title']}\n{c['text']}" for c in part])
            rows += [{**c, "vector": v} for c, v in zip(part, vectors, strict=True)]
        return rows

    def build(self, chunks: list[dict]) -> None:
        self.db.create_table(TABLE, data=self._embed_rows(chunks), mode="overwrite")

    def add_chunks(self, chunks: list[dict]) -> None:
        """Thêm đoạn mới mà không xây lại cả kho (dùng cho ghi chú và tài liệu thả vào)."""
        if not chunks:
            return
        rows = self._embed_rows(chunks)
        table = self.table
        if table is None:
            self.db.create_table(TABLE, data=rows)
        else:
            table.add(rows)

    def ingest_file(self, path: Path) -> tuple[Path, int]:
        """Chép tài liệu vào knowledge/documents/ rồi đưa vào kho. Trả (đường dẫn đã chép, số đoạn)."""
        if path.suffix.lower() not in DOCUMENT_TYPES:
            raise ValueError(f"Chưa hỗ trợ loại file {path.suffix} (dùng PDF, Word .docx, TXT, MD)")
        dest_dir = self.settings.documents_dir
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / path.name
        if path.resolve() != dest.resolve():
            shutil.copy2(path, dest)
        source = f"tài liệu/{dest.name}"
        table = self.table
        if table is not None:  # nạp lại cùng file thì thay phần cũ
            table.delete(f"source = '{source.replace(chr(39), chr(39) * 2)}'")
        chunks = split_document(dest, source)
        if not chunks:
            raise ValueError("Không đọc được chữ nào trong file (có thể là PDF dạng ảnh scan).")
        self.add_chunks(chunks)
        self.last_document = self.focus_document = source  # các câu hỏi tiếp theo hiểu là hỏi về tài liệu này
        return dest, len(chunks)

    def document_chunks(self, source: str, limit: int = 2) -> list[dict]:
        """Các đoạn đầu của một tài liệu (dùng khi người dùng hỏi chung chung về 'tài liệu này')."""
        table = self.table
        if table is None:
            return []
        quoted = source.replace("'", "''")
        rows = table.search().where(f"source = '{quoted}'", prefilter=True).limit(50).to_list()
        rows.sort(key=lambda r: int(r["id"].rsplit("#", 1)[-1]) if r["id"].rsplit("#", 1)[-1].isdigit() else 0)
        return rows[:limit]

    def search(self, query: str, focus: bool = False, source: str | None = None) -> list[dict]:
        """Các đoạn gần nghĩa nhất với câu hỏi.

        Khoảng cách tuyệt đối của embedding không tách được "liên quan" và "không liên quan" (đo trên tài liệu
        thật: đoạn đúng có thể xa tới 0.65, câu chẳng liên quan lại chỉ 0.57), nhưng thứ hạng thì rất tốt.
        Nên: câu hỏi thường chỉ lấy đoạn thật sát (rag_max_distance); khi biết người dùng đang hỏi về tài liệu
        (focus) thì lấy các đoạn đứng đầu với ngưỡng nới rộng, model sẽ tự bỏ qua nếu không liên quan.
        source: chỉ tìm trong một tài liệu.
        """
        table = self.table
        if table is None:
            return []
        q = table.search(self.embed([query])[0]).distance_type("cosine")
        if source:
            q = q.where(f"source = '{source.replace(chr(39), chr(39) * 2)}'", prefilter=True)
        hits = q.limit(self.settings.rag_top_k).to_list()
        cutoff = self.settings.rag_focus_max_distance if focus else self.settings.rag_max_distance
        return [{**h, "text": h["text"][: self.settings.rag_max_chars]} for h in hits if h["_distance"] <= cutoff]


def ingest_cli() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    settings = load_settings()
    root = settings.knowledge_dir
    docs = settings.documents_dir
    files = sorted(p for p in root.rglob("*") if p.suffix.lower() in DOCUMENT_TYPES)
    chunks: list[dict] = []
    for f in files:
        try:
            if docs in f.parents:
                chunks += split_document(f, f"tài liệu/{f.name}")
            elif f.suffix.lower() in {".md", ".txt"}:
                chunks += split_markdown(f, root)
        except Exception as e:
            print(f"  Bỏ qua {f.name}: {e}")
    if settings.notes_file.exists():  # ghi chú bạn nhờ Sidekick lưu
        notes = settings.notes_file.read_text(encoding="utf-8")
        for i, sec in enumerate(re.split(r"^## ", notes, flags=re.MULTILINE)[1:]):
            title, _, body = sec.partition("\n")
            chunks.append({"id": f"notes#{i}", "source": "ghi chú", "title": title.strip(), "text": body.strip()})
    kb = KnowledgeBase(settings)
    if not chunks:
        kb.clear()
        print(f"Không có ghi chú hay tài liệu nào trong {root}: kho tra cứu để trống.")
        return
    t0 = time.perf_counter()
    print(f"Đang nhúng {len(chunks)} đoạn từ {len(files)} file bằng {settings.embed_model}...")
    kb.build(chunks)
    print(f"Xong sau {time.perf_counter() - t0:.0f}s. Đã lưu vào {settings.db_dir}")
