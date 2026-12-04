"""Bộ não gia sư: tra kho kiến thức, gọi LLM qua Ollama, trả về từng câu để đọc ngay."""

from __future__ import annotations

import re
from collections.abc import Iterator

import ollama

from .config import Settings
from .rag import KnowledgeBase

SYSTEM_PROMPT = """Bạn là Sidekick, AI agent cá nhân chạy hoàn toàn trên máy tính của người dùng (không cần Internet), chuyên giải thích thuật ngữ, khái niệm và ứng dụng công nghệ thông tin cho người Việt.
Người dùng nói chuyện với bạn qua micro và có thể điều khiển bằng cử chỉ ngón tay trước webcam: giơ 1 ngón để bạn giải thích đơn giản hơn, 2 ngón để xin ví dụ thực tế, 3 ngón để so sánh với khái niệm liên quan, xòe cả bàn tay để bạn dừng nói, nắm tay để bạn nói lại, giơ ngón cái khi đã hiểu.
Nếu được hỏi về bản thân, hãy tự giới thiệu ngắn gọn những điều trên.
Quy tắc:
- Trả lời bằng tiếng Việt, giữ nguyên thuật ngữ tiếng Anh thông dụng (API, container, database...).
- Câu trả lời sẽ được ĐỌC THÀNH TIẾNG: không dùng markdown, không gạch đầu dòng, không emoji, không viết code trừ khi được yêu cầu.
- Mặc định ngắn gọn 2 đến 4 câu: nêu bản chất cốt lõi, rồi một ví von đời thường dễ hiểu. Người dùng sẽ hỏi thêm nếu muốn.
- Nếu có TÀI LIỆU THAM KHẢO và nó liên quan đến câu hỏi, ưu tiên dựa vào đó; nếu không liên quan thì bỏ qua hoàn toàn. Nếu không chắc chắn, nói thẳng là không chắc, không được bịa.
- Với lời chào hay câu xã giao, chỉ đáp lại thân thiện một câu ngắn và mời người dùng hỏi về IT, không tự giảng bài."""

# Câu xã giao: không cần tra kho kiến thức (tra sẽ ra tài liệu lạc đề, ví dụ "Hello" ~ "HTTP").
SMALL_TALK = re.compile(
    r"^(hello|hi|hey|alo|xin chào|chào( bạn| sidekick)?|cảm ơn|cám ơn|thanks?( you)?|ok(e|ay)?|bạn khỏe không|"
    r"bạn (là ai|tên gì)|good (morning|afternoon|evening))\b",
    re.IGNORECASE,
)

# Cắt câu tại dấu kết câu theo sau là khoảng trắng (không cắt "Node.js", "v1.2").
SENTENCE_END = re.compile(r"(?<=[.!?…:;])\s+|\n+")
MIN_SENTENCE_CHARS = 12


def pop_sentences(buffer: str) -> tuple[list[str], str]:
    sentences: list[str] = []
    start = 0
    for m in SENTENCE_END.finditer(buffer):
        candidate = buffer[start : m.start()].strip()
        if len(candidate) >= MIN_SENTENCE_CHARS:
            sentences.append(candidate)
            start = m.end()
    return sentences, buffer[start:]


class Sidekick:
    def __init__(self, settings: Settings, kb: KnowledgeBase | None = None):
        self.settings = settings
        self.kb = kb
        self.history: list[dict] = []
        self.last_sources: list[str] = []
        self.last_topic: str | None = None  # câu hỏi gốc gần nhất, dùng cho cử chỉ hỏi tiếp
        self.last_answer: str = ""

    def _options(self, **extra) -> dict:
        opts = {"num_ctx": self.settings.llm_num_ctx, "temperature": self.settings.llm_temperature}
        if self.settings.llm_num_gpu is not None:
            opts["num_gpu"] = self.settings.llm_num_gpu
        return {**opts, **extra}

    def warmup(self) -> None:
        """Nạp model vào VRAM và cache sẵn system prompt để câu hỏi đầu tiên không phải chờ."""
        ollama.chat(
            model=self.settings.llm_model,
            messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": "ok"}],
            options=self._options(num_predict=1),
            keep_alive="30m",
        )

    def _build_user_message(self, question: str, retrieval_query: str) -> str:
        # Chỉ coi là xã giao khi sau lời chào gần như không còn gì ("Xin chào, Docker là gì?" vẫn tra cứu).
        query = retrieval_query.strip(" ,.!?")
        m = SMALL_TALK.match(query)
        small_talk = m is not None and len(query[m.end() :].split()) <= 2
        hits = self.kb.search(retrieval_query) if self.kb and not small_talk else []
        self.last_sources = [f"{h['title']} ({h['source']})" for h in hits]
        if not hits:
            return question
        context = "\n\n".join(f"[{h['title']}]\n{h['text']}" for h in hits)
        return f"TÀI LIỆU THAM KHẢO:\n{context}\n\nCÂU HỎI: {question}"

    def ask(self, question: str, follow_up: bool = False) -> Iterator[str]:
        """Trả về từng câu ngay khi sinh xong. follow_up=True: câu hỏi tiếp về chủ đề trước
        (từ cử chỉ), nên tra kho kiến thức theo chủ đề đó thay vì theo câu lệnh."""
        if not follow_up or self.last_topic is None:
            self.last_topic = question
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            *self.history,
            {"role": "user", "content": self._build_user_message(question, self.last_topic)},
        ]
        stream = ollama.chat(
            model=self.settings.llm_model,
            messages=messages,
            stream=True,
            options=self._options(),
            keep_alive="30m",
        )
        answer = ""
        buffer = ""
        try:
            for part in stream:
                piece = part.message.content or ""
                answer += piece
                buffer += piece
                sentences, buffer = pop_sentences(buffer)
                yield from sentences
            if buffer.strip():
                yield buffer.strip()
        finally:
            # Chạy cả khi bị ngắt giữa chừng: đóng kết nối để Ollama ngừng sinh, lưu phần đã nói.
            close = getattr(stream, "close", None)
            if close:
                close()
            self.last_answer = answer.strip()
            # Lưu câu hỏi gốc (không kèm tài liệu) để tiết kiệm context.
            self.history += [
                {"role": "user", "content": question},
                {"role": "assistant", "content": self.last_answer},
            ]
            self.history = self.history[-2 * self.settings.history_turns :]

    def reset(self) -> None:
        self.history.clear()
        self.last_topic = None
        self.last_answer = ""
