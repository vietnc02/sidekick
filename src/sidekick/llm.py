"""Bộ não của Sidekick: tra kho kiến thức, gọi LLM qua Ollama, trả về từng câu để đọc ngay."""

from __future__ import annotations

import re
from collections.abc import Iterator

import ollama

from .config import Settings
from .rag import KnowledgeBase, keyword_overlap
from .tools import Toolbox, ToolResult, now_text, route_intent

SYSTEM_PROMPT = """Bạn là Sidekick, AI agent trợ lý cá nhân của người dùng, chạy ngay trên máy tính của họ.
Nhiệm vụ của bạn là hỗ trợ người dùng trong mọi việc hằng ngày: làm việc giúp họ (mở ứng dụng, trang web, đặt nhắc việc, hẹn giờ, ghi chú, tra cứu), trả lời câu hỏi, giải thích, khuyên nhủ, lên kế hoạch, lên ý tưởng, viết, dịch, tóm tắt và trò chuyện.
Người dùng nói chuyện với bạn qua micro hoặc ô chat, và có thể điều khiển bằng cử chỉ tay trước webcam: chụm ngón cái với ngón trỏ rồi kéo ra xa để tăng âm lượng, chụm lại để giảm âm lượng, xòe cả bàn tay giữ 2 giây để tắt app.
Nếu được hỏi về bản thân, hãy tự giới thiệu ngắn gọn những điều trên.
Quy tắc:
- Luôn trả lời HOÀN TOÀN bằng tiếng Việt tự nhiên, thân thiện như một người trợ lý, giữ nguyên tên riêng và từ tiếng Anh thông dụng. Tuyệt đối không viết tiếng Trung hay chữ Hán.
- Câu trả lời sẽ được ĐỌC THÀNH TIẾNG: không dùng markdown, không gạch đầu dòng, không emoji, không viết code trừ khi được yêu cầu.
- Mặc định ngắn gọn 1 đến 3 câu, đi thẳng vào việc. Người dùng sẽ hỏi thêm nếu muốn chi tiết.
- Người dùng hay nói pha từ tiếng Anh như giới trẻ (deadline, chill, crush, feedback, outfit, red flag...): hiểu đúng nghĩa và có thể dùng lại tự nhiên.
- Câu hỏi có thể đến từ nhận dạng giọng nói nên đôi khi bị sai chính tả hoặc ghi theo phiên âm (ví dụ "du túp" là YouTube, "phây búc" là Facebook). Hãy đoán ý đúng theo ngữ cảnh.
- Nếu có TÀI LIỆU THAM KHẢO và nó liên quan đến câu hỏi, ưu tiên dựa vào đó; nếu không liên quan thì bỏ qua hoàn toàn. Nếu không chắc chắn, nói thẳng là không chắc, không được bịa.
- Với lời chào hay câu xã giao, đáp lại thân thiện, ngắn gọn, không tự giảng bài."""

TOOLS_PROMPT = """
Bạn có công cụ để làm việc giúp người dùng: đặt, xem, hủy lời nhắc và hẹn giờ; mở ứng dụng, trang web, thư mục; lưu ghi chú{internet}.
- Khi người dùng nhờ làm những việc đó, hãy gọi công cụ tương ứng, rồi xác nhận ngắn gọn một câu (ví dụ "Xong, mình sẽ nhắc bạn lúc 3 giờ chiều.").
- Không gọi công cụ khi chỉ cần trả lời bằng kiến thức của bạn.
- Ngoài ra Sidekick tự xử lý các lệnh như: "nhắn Minh Thư là ...", "mở chat với ...", "bài tiếp theo", "dừng nhạc", "tăng âm lượng", "chụp màn hình", "khóa máy", "tắt máy sau 30 phút", "sửa từ đét lai thành deadline" (dạy Sidekick nghe đúng một từ), "lên lịch 11h45 mở YouTube tìm ..." hoặc "mở Zalo lúc 9 giờ" (hẹn giờ tự làm một việc). Nếu người dùng muốn làm những việc này mà câu đến được với bạn, hãy gợi ý họ nói lại theo đúng mẫu đó.
- TUYỆT ĐỐI không nói là đã làm (đã lưu, đã mở, đã đặt nhắc, đã tìm) nếu bạn chưa gọi công cụ và nhận được kết quả.
{internet_rule}"""
INTERNET_ON = (
    ", tìm kiếm trên Internet, xem thời tiết",
    "- Chỉ tìm trên Internet khi cần thông tin mới hoặc thay đổi theo thời gian (tin tức, giá cả, sự kiện, kết quả thi đấu...) "
    "hoặc khi được yêu cầu. Trả lời từ kết quả tìm kiếm thì tóm tắt ngắn gọn và nói tên trang nguồn.",
)
INTERNET_OFF = ("", "- Bạn không truy cập được Internet: với tin tức, thời tiết, giá cả hay sự kiện mới, nói rõ là bạn không có thông tin cập nhật.")
MAX_TOOL_ROUNDS = 3
DIRECT_TOOLS = {"open_target", "play_youtube", "youtube", "search_site", "set_reminder", "save_note",
                "open_chat", "save_contact", "delete_contact", "list_contacts", "compose_message",
                "media", "volume", "screenshot", "lock_screen", "power", "cancel_power", "learn_word",
                "schedule_action", "list_reminders", "sequence"}

# Câu xã giao: không cần tra kho kiến thức (tra sẽ ra tài liệu lạc đề, ví dụ "Hello" ~ "HTTP").
SMALL_TALK = re.compile(
    r"^(hello|hi|hey|alo|xin chào|chào( bạn| sidekick)?|cảm ơn|cám ơn|thanks?( you)?|ok(e|ay)?|bạn khỏe không|"
    r"bạn (là ai|tên gì)|good (morning|afternoon|evening))\b",
    re.IGNORECASE,
)

THIS_DOCUMENT_RE = re.compile(
    r"(?:tài liệu|file|tệp|văn bản|pdf|bài|cái này)\s*(?:này|vừa|đó|kia|mới|trên|gửi|đính kèm)", re.IGNORECASE
)
# Câu hỏi nhắc tới tài liệu: "trong file có nói...", "theo tài liệu...", "CV của mình ghi gì"
DOCUMENT_QUESTION_RE = re.compile(
    r"(?<!\w)(?:tài liệu|file|tệp|văn bản|pdf|docx?|word|cv|hồ sơ|báo cáo|giáo trình|slide|hợp đồng|"
    r"trong đó|theo (?:đó|tài liệu|file))(?!\w)",
    re.IGNORECASE,
)

# Qwen đôi khi trượt sang tiếng Trung giữa câu: phát hiện chữ Hán/Nhật/Hàn và dấu câu toàn khổ.
CJK_RE = re.compile(r"[　-ヿ㐀-䶿一-鿿가-힯＀-￯]")

# Câu hỏi cần biết giờ hiện tại (nhắc việc, lịch, hôm nay thứ mấy...)
TIME_WORDS = re.compile(
    r"(?<!\w)(giờ|phút|giây|nhắc|hẹn|lịch|hôm nay|ngày|mai|tuần|tháng|năm|thứ mấy|sáng|trưa|chiều|tối|đêm|"
    r"bao lâu|khi nào|lúc|nữa|sinh nhật|tết|deadline)(?!\w)",
    re.IGNORECASE,
)
# Hỏi giờ/ngày hiện tại: không tra tài liệu ("6 giờ sáng" trong thực đơn không phải câu trả lời cho "mấy giờ rồi")
NOW_QUESTION_RE = re.compile(
    r"(?<!\w)(mấy giờ rồi|bây giờ là mấy giờ|giờ là mấy giờ|hôm nay (là )?(thứ|ngày) (mấy|bao nhiêu)|"
    r"hôm nay là ngày gì|nay thứ mấy|ngày mấy rồi|what time is it)(?!\w)", re.IGNORECASE)
REMIND_WORDS = re.compile(r"(?<!\w)(nhắc|hẹn|đặt lịch|lên lịch|báo thức|hẹn giờ)(?!\w)", re.IGNORECASE)
VIETNAMESE_ONLY = "Chỉ viết tiếng Việt, không dùng chữ Hán. Viết tiếp câu trả lời bằng tiếng Việt."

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
    def __init__(self, settings: Settings, kb: KnowledgeBase | None = None, toolbox: Toolbox | None = None):
        self.settings = settings
        self.kb = kb
        self.toolbox = toolbox
        self.history: list[dict] = []
        self.last_sources: list[str] = []
        self.last_hits: list[dict] = []
        self.last_topic: str | None = None  # câu hỏi gốc gần nhất, dùng cho cử chỉ hỏi tiếp
        self.last_answer: str = ""
        self.system_prompt = SYSTEM_PROMPT
        if toolbox is not None:
            internet, rule = INTERNET_ON if settings.allow_internet else INTERNET_OFF
            self.system_prompt += TOOLS_PROMPT.format(internet=internet, internet_rule=rule)
        else:
            self.system_prompt += "\n" + INTERNET_OFF[1]

    @property
    def tools(self) -> list[dict] | None:
        return self.toolbox.schemas if self.toolbox else None

    def _options(self, **extra) -> dict:
        opts = {"num_ctx": self.settings.llm_num_ctx, "temperature": self.settings.llm_temperature}
        if self.settings.llm_num_gpu is not None:
            opts["num_gpu"] = self.settings.llm_num_gpu
        return {**opts, **extra}

    def warmup(self) -> None:
        """Nạp model vào VRAM và cache sẵn system prompt + công cụ để câu hỏi đầu tiên không phải chờ."""
        ollama.chat(
            model=self.settings.llm_model,
            messages=[{"role": "system", "content": self.system_prompt}, {"role": "user", "content": "ok"}],
            tools=self.tools,
            options=self._options(num_predict=1),
            keep_alive=self.settings.llm_keep_alive,
        )

    def _build_user_message(self, question: str, retrieval_query: str) -> str:
        # Chỉ coi là xã giao khi sau lời chào gần như không còn gì ("Xin chào, mai mấy giờ họp?" vẫn tra cứu).
        query = retrieval_query.strip(" ,.!?")
        m = SMALL_TALK.match(query)
        small_talk = m is not None and len(query[m.end() :].split()) <= 2
        hits: list[dict] = []
        if self.kb and not small_talk and not NOW_QUESTION_RE.search(query):
            focus_doc = self.kb.focus_document
            if self.kb.last_document and THIS_DOCUMENT_RE.search(retrieval_query):
                # "tài liệu này là gì", "file vừa gửi nói về cái gì": phần đầu của tài liệu vừa đưa vào
                hits = self.kb.document_chunks(focus_doc or self.kb.last_document)
            elif focus_doc:  # vừa gửi file: ưu tiên file đó, nhưng hỏi về tài liệu khác vẫn tìm ra
                hits = self.kb.search(retrieval_query, prefer=focus_doc)
            else:
                hits = self.kb.search(retrieval_query, focus=bool(DOCUMENT_QUESTION_RE.search(retrieval_query)))
        self.last_hits = hits
        self.last_sources = [f"{h['title']} ({h['source']})" for h in hits]
        # Thời điểm hiện tại để đặt lời nhắc đúng giờ (để ở tin nhắn người dùng, không phải system prompt,
        # nhờ vậy phần system prompt + công cụ được Ollama cache lại giữa các câu hỏi).
        # Chỉ kèm khi câu hỏi dính tới thời gian: kèm mọi lúc thì model hay đọc luôn ngày giờ ra đầu câu trả lời.
        # Đang trả lời từ tài liệu thì không kèm giờ hiện tại (model dễ lẫn "hôm nay thứ Ba" vào ngày trong tài liệu),
        # trừ khi người dùng muốn đặt nhắc/hẹn.
        needs_time = (self.toolbox is not None and not small_talk and TIME_WORDS.search(question)
                      and (not hits or REMIND_WORDS.search(question)))
        note = f"\n\n(Ghi chú: bây giờ là {now_text()}. Không nhắc lại ghi chú này trừ khi cần.)" if needs_time else ""
        if not hits:
            return question + note
        context = "\n\n".join(f"[{h['title']}]\n{h['text']}" for h in hits)
        rule = ("(Nếu câu hỏi là về tài liệu: trả lời dựa trên các đoạn trên, nêu đúng tên, số liệu, ngày tháng như trong tài liệu; "
                "tài liệu không nói tới thì nói rõ là tài liệu không đề cập, không được đoán. "
                "Nếu câu hỏi không liên quan thì bỏ qua tài liệu và không nhắc tới nó.)")
        return f"TÀI LIỆU THAM KHẢO:\n{context}\n\n{rule}\n\nCÂU HỎI: {question}{note}"

    def _document_answers(self, question: str) -> bool:
        """Đoạn tài liệu vừa tìm được chứa gần đủ từ khóa của câu hỏi (không chỉ trùng một chữ như "giá")."""
        return any(keyword_overlap(question, f"{h['title']} {h['text']}") >= 0.67 for h in self.last_hits)

    def ask(self, question: str, follow_up: bool = False) -> Iterator[str | ToolResult]:
        """Trả về từng câu ngay khi sinh xong, xen kẽ ToolResult khi Sidekick dùng công cụ.

        follow_up=True: câu hỏi tiếp về chủ đề trước (từ cử chỉ), nên tra kho kiến thức theo chủ đề đó.
        """
        if not follow_up or self.last_topic is None:
            self.last_topic = question
        messages = [
            {"role": "system", "content": self.system_prompt},
            *self.history,
            {"role": "user", "content": self._build_user_message(question, self.last_topic)},
        ]
        # Có tài liệu trong prompt: hạ temperature để model bám sát văn bản, không "sáng tác" thêm giờ giấc, tên người.
        grounded = {"temperature": self.settings.rag_temperature} if self.last_sources else {}
        answer = ""
        stream = None
        try:
            # Lệnh rõ ràng: Sidekick tự chạy công cụ, không trông vào việc model có hiểu đúng hay không.
            about_document = self.kb is not None and self.kb.last_document and DOCUMENT_QUESTION_RE.search(question)
            if self.toolbox is not None and not follow_up and not about_document:
                routed = route_intent(question, self.settings.allow_internet)
                if routed is not None and routed[0] == "web_search" and self._document_answers(question):
                    routed = None  # "tìm số điện thoại đặt bàn": tài liệu đã có câu trả lời, không cần lên mạng
                if routed is not None:
                    name, args = routed
                    result = self.toolbox.run(name, args)
                    yield result
                    if name in DIRECT_TOOLS and result.reply:
                        # Mở app/web, hẹn giờ, nhắc việc, ghi chú: trả lời ngay, không cần hỏi model (< 0.5 giây).
                        answer = result.reply
                        self.last_sources = []
                        yield result.reply
                        return
                    # Tìm web: model cần đọc kết quả để tóm tắt.
                    messages.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]})
                    messages.append({"role": "tool", "content": result.content, "tool_name": name})
            for _ in range(MAX_TOOL_ROUNDS):
                stream = ollama.chat(
                    model=self.settings.llm_model,
                    messages=messages,
                    tools=self.tools,
                    stream=True,
                    options=self._options(num_predict=self.settings.llm_max_tokens, **grounded),
                    keep_alive=self.settings.llm_keep_alive,
                )
                calls = []
                buffer = ""
                drifted = False
                for part in stream:
                    if part.message.tool_calls:
                        calls.extend(part.message.tool_calls)
                    piece = part.message.content or ""
                    if m := CJK_RE.search(piece):  # trượt sang tiếng Trung: bỏ phần đó, ngừng luồng này
                        piece, drifted = piece[: m.start()], True
                    answer += piece
                    buffer += piece
                    sentences, buffer = pop_sentences(buffer)
                    yield from sentences
                    if drifted:
                        break
                if drifted:
                    stream.close()
                    # Cho model viết tiếp đúng chỗ đang dở, kèm lời nhắc chỉ dùng tiếng Việt.
                    for piece in self._continue_in_vietnamese(messages, answer):
                        answer += piece
                        buffer += piece
                        sentences, buffer = pop_sentences(buffer)
                        yield from sentences
                if buffer.strip():
                    yield buffer.strip()
                if not calls or self.toolbox is None:
                    break
                # Chạy công cụ rồi đưa kết quả lại cho model để nó trả lời tiếp.
                messages.append({
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"function": {"name": c.function.name, "arguments": dict(c.function.arguments)}} for c in calls],
                })
                for c in calls:
                    result = self.toolbox.run(c.function.name, dict(c.function.arguments))
                    yield result
                    messages.append({"role": "tool", "content": result.content, "tool_name": c.function.name})
                answer += " "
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

    def _continue_in_vietnamese(self, messages: list[dict], so_far: str) -> Iterator[str]:
        """Sinh tiếp câu trả lời đang dở (assistant prefill), dừng hẳn nếu lại trượt sang tiếng Trung."""
        retry = [*messages, {"role": "system", "content": VIETNAMESE_ONLY}]
        if so_far.strip():
            retry.append({"role": "assistant", "content": so_far})
        stream = ollama.chat(
            model=self.settings.llm_model,
            messages=retry,
            stream=True,
            options=self._options(num_predict=self.settings.llm_max_tokens, temperature=0.2),
            keep_alive=self.settings.llm_keep_alive,
        )
        try:
            for part in stream:
                piece = part.message.content or ""
                if m := CJK_RE.search(piece):
                    yield piece[: m.start()]
                    return
                yield piece
        finally:
            stream.close()

    def reset(self) -> None:
        self.history.clear()
        if self.kb is not None:
            self.kb.focus_document = None  # "làm mới": thôi hỏi về tài liệu vừa gửi
        self.last_topic = None
        self.last_answer = ""
