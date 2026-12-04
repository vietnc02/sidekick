"""Kho kiến thức IT: cắt tài liệu Markdown thành đoạn, nhúng bằng bge-m3, lưu trong LanceDB."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import lancedb
import ollama

from .config import Settings, load_settings

TABLE = "chunks"
MAX_CHUNK_CHARS = 1200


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

    @property
    def table(self):
        if TABLE not in self.db.table_names():
            return None
        return self.db.open_table(TABLE)

    def is_empty(self) -> bool:
        return self.table is None

    def embed(self, texts: list[str]) -> list[list[float]]:
        options = {"num_gpu": 0} if self.settings.embed_on_cpu else None
        resp = ollama.embed(
            model=self.settings.embed_model, input=texts, options=options, keep_alive="30m"
        )
        return resp.embeddings

    def build(self, chunks: list[dict], batch: int = 16) -> None:
        rows = []
        for i in range(0, len(chunks), batch):
            part = chunks[i : i + batch]
            vectors = self.embed([f"{c['title']}\n{c['text']}" for c in part])
            rows += [{**c, "vector": v} for c, v in zip(part, vectors)]
        self.db.create_table(TABLE, data=rows, mode="overwrite")

    def search(self, query: str) -> list[dict]:
        table = self.table
        if table is None:
            return []
        vector = self.embed([query])[0]
        hits = (
            table.search(vector)
            .distance_type("cosine")
            .limit(self.settings.rag_top_k)
            .to_list()
        )
        if not hits:
            return []
        # Chỉ giữ đoạn đủ giống, và không kém đoạn tốt nhất quá nhiều -> prompt ngắn, LLM trả lời nhanh hơn.
        cutoff = min(self.settings.rag_max_distance, hits[0]["_distance"] + self.settings.rag_relative_margin)
        return [h for h in hits if h["_distance"] <= cutoff]


def ingest_cli() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    settings = load_settings()
    root = settings.knowledge_dir
    files = sorted(p for p in root.rglob("*") if p.suffix.lower() in {".md", ".txt"})
    if not files:
        print(f"Không có file .md/.txt nào trong {root}")
        return
    chunks = [c for f in files for c in split_markdown(f, root)]
    print(f"Đang nhúng {len(chunks)} đoạn từ {len(files)} file bằng {settings.embed_model}...")
    KnowledgeBase(settings).build(chunks)
    print(f"Xong. Đã lưu vào {settings.db_dir}")
