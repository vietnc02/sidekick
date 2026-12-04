"""Công cụ cho Sidekick: nhắc việc, mở ứng dụng/trang web/thư mục, tra Internet, thời tiết, ghi chú.

Mỗi công cụ có một JSON schema (để LLM biết cách gọi) và một hàm Python thực thi.
An toàn: chỉ mở shortcut có trong Start Menu hoặc ứng dụng trong danh sách cho phép,
chỉ mở URL http(s); không chạy lệnh tùy ý, không xóa/sửa file.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .config import Settings

WEEKDAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]


def now_text() -> str:
    n = datetime.now()
    return f"{WEEKDAYS[n.weekday()]}, {n:%d/%m/%Y %H:%M}"


@dataclass
class ToolResult:
    content: str  # gửi lại cho LLM
    icon: str  # hiển thị trên giao diện
    summary: str  # một dòng ngắn cho người dùng


# ---------------------------------------------------------------- nhắc việc


class Reminders:
    """Danh sách lời nhắc lưu ở data/reminders.json, có luồng nền kiểm tra mỗi giây."""

    def __init__(self, path: Path, on_due: Callable[[dict], None]):
        self.path = path
        self.on_due = on_due
        self._lock = threading.Lock()
        self.items: list[dict] = []
        if path.exists():
            try:
                self.items = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self.items = []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), encoding="utf-8")

    def add(self, message: str, due: datetime) -> dict:
        item = {"id": uuid.uuid4().hex[:6], "message": message, "due": due.isoformat(timespec="seconds")}
        with self._lock:
            self.items.append(item)
            self.items.sort(key=lambda r: r["due"])
            self._save()
        return item

    def pending(self) -> list[dict]:
        with self._lock:
            return list(self.items)

    def cancel(self, keyword: str) -> list[dict]:
        kw = keyword.lower().strip()
        everything = kw in {"", "all", "tất cả", "hết", "toàn bộ"}
        with self._lock:
            removed = [r for r in self.items if everything or kw in r["message"].lower()]
            self.items = [r for r in self.items if r not in removed]
            self._save()
        return removed

    def start(self, stop: threading.Event) -> None:
        def loop():
            while not stop.wait(1.0):
                now = datetime.now().isoformat(timespec="seconds")
                with self._lock:
                    due = [r for r in self.items if r["due"] <= now]
                    if due:
                        self.items = [r for r in self.items if r not in due]
                        self._save()
                for r in due:
                    self.on_due(r)

        threading.Thread(target=loop, daemon=True).start()


def parse_due(in_minutes: float | None, at_time: str | None) -> datetime:
    now = datetime.now()
    if in_minutes is not None:
        return now + timedelta(minutes=float(in_minutes))
    if not at_time:
        raise ValueError("cần in_minutes hoặc at_time")
    text = at_time.strip().lower().replace("h", ":").replace("giờ", ":").replace(" ", "")
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d%H:%M", "%d/%m/%Y%H:%M", "%d/%m%H:%M"):
        try:
            due = datetime.strptime(text, fmt)
            return due.replace(year=now.year) if "%Y" not in fmt else due
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?:?", text)
    if not m:
        raise ValueError(f"không hiểu thời gian '{at_time}'")
    due = now.replace(hour=int(m.group(1)), minute=int(m.group(2) or 0), second=0, microsecond=0)
    if due <= now:  # giờ đã qua trong hôm nay -> hiểu là ngày mai
        due += timedelta(days=1)
    return due


def fmt_due(due: datetime) -> str:
    day = "hôm nay" if due.date() == datetime.now().date() else f"ngày {due:%d/%m}"
    return f"{due:%H:%M} {day}"


# ---------------------------------------------------------------- mở ứng dụng / web / thư mục

# Ứng dụng có sẵn của Windows (không có shortcut .lnk trong Start Menu) và tên gọi thân mật.
APP_ALIASES = {
    "notepad": "notepad.exe", "ghi chú notepad": "notepad.exe",
    "máy tính": "calc.exe", "calculator": "calc.exe", "calc": "calc.exe",
    "paint": "mspaint.exe",
    "cmd": "cmd.exe", "command prompt": "cmd.exe", "terminal": "wt.exe", "powershell": "powershell.exe",
    "file explorer": "explorer.exe", "explorer": "explorer.exe", "quản lý file": "explorer.exe",
    "task manager": "taskmgr.exe", "trình quản lý tác vụ": "taskmgr.exe",
    "control panel": "control.exe", "cài đặt": "ms-settings:", "settings": "ms-settings:",
    "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code",
    "chrome": "google chrome", "word": "word", "excel": "excel", "powerpoint": "powerpoint",
}

SITES = {
    "youtube": "https://www.youtube.com", "facebook": "https://www.facebook.com", "messenger": "https://www.messenger.com",
    "gmail": "https://mail.google.com", "google": "https://www.google.com", "github": "https://github.com",
    "zalo": "https://chat.zalo.me", "tiktok": "https://www.tiktok.com", "shopee": "https://shopee.vn",
    "vnexpress": "https://vnexpress.net", "google drive": "https://drive.google.com", "drive": "https://drive.google.com",
    "google maps": "https://maps.google.com", "bản đồ": "https://maps.google.com", "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai", "stack overflow": "https://stackoverflow.com", "linkedin": "https://www.linkedin.com",
}


def _start_menu_shortcuts() -> dict[str, Path]:
    roots = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
    ]
    found: dict[str, Path] = {}
    for root in roots:
        if root.exists():
            for lnk in root.rglob("*.lnk"):
                name = lnk.stem.lower()
                if not any(w in name for w in ("uninstall", "gỡ cài", "readme", "help")):
                    found.setdefault(name, lnk)
    return found


def find_app(name: str) -> tuple[str, str] | None:
    """Trả (tên hiển thị, đích để mở) hoặc None."""
    key = name.lower().strip()
    target = APP_ALIASES.get(key, key)
    if target.endswith(".exe") or target.endswith(":"):
        return name, target
    shortcuts = _start_menu_shortcuts()
    if target in shortcuts:
        return shortcuts[target].stem, str(shortcuts[target])
    contains = [n for n in shortcuts if target in n]
    if contains:
        best = min(contains, key=len)
        return shortcuts[best].stem, str(shortcuts[best])
    close = difflib.get_close_matches(target, list(shortcuts), n=1, cutoff=0.6)
    if close:
        return shortcuts[close[0]].stem, str(shortcuts[close[0]])
    return None


KNOWN_FOLDERS = {
    "downloads": "Downloads", "tải xuống": "Downloads", "download": "Downloads",
    "documents": "Documents", "tài liệu": "Documents", "desktop": "Desktop", "màn hình": "Desktop",
    "pictures": "Pictures", "ảnh": "Pictures", "hình ảnh": "Pictures", "music": "Music", "nhạc": "Music",
    "videos": "Videos", "video": "Videos",
}


# ---------------------------------------------------------------- Internet


def _http_get(url: str, timeout: float = 8) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Sidekick/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(2_000_000)


def page_text(url: str, limit: int = 900) -> str:
    """Lấy chữ chính của một trang web (bỏ script/menu), cắt ngắn để prompt không quá dài."""
    import lxml.html

    doc = lxml.html.fromstring(_http_get(url, timeout=6))
    for bad in doc.xpath("//script|//style|//nav|//header|//footer|//aside|//noscript|//form"):
        bad.drop_tree()
    text = re.sub(r"\s+", " ", doc.text_content()).strip()
    return text[:limit]


# ---------------------------------------------------------------- nhận diện lệnh rõ ràng

# Model 7B đôi khi KHÔNG gọi công cụ dù được nhờ rõ ràng (và còn nói "đã lưu"/"không truy cập được").
# Với các câu lệnh rõ ràng này, Sidekick tự chạy công cụ trước, model chỉ việc diễn đạt kết quả.
NOTE_RE = re.compile(
    r"^(?:hãy\s+|làm ơn\s+)?(?:ghi chú|ghi lại|lưu lại|note|nhớ giúp|ghi nhớ giúp)(?:\s+(?:giúp|cho|hộ))?(?:\s+(?:mình|tôi|tớ|em|anh|chị))?"
    r"(?:\s+(?:rằng|là|điều này|cái này|ý này))?\s*[:,-]?\s*(?P<content>.+)$",
    re.IGNORECASE | re.DOTALL,
)
SEARCH_RE = re.compile(
    r"^(?:hãy\s+)?(?:tìm|tra|search|google)(?!\s+hiểu)(?:\s+cứu)?(?:\s+(?:giúp|cho|hộ))?(?:\s+(?:mình|tôi|tớ))?"
    r"(?:\s+(?:trên|trong)\s+(?:mạng|web|internet|google))?\s*(?:xem|về)?\s*[:,-]?\s*(?P<query>.+)$",
    re.IGNORECASE,
)
REALTIME_RE = re.compile(
    r"(giá|tỷ giá|tin tức|tin mới|kết quả|lịch thi đấu|thời sự|chứng khoán|bitcoin|cổ phiếu)"
    r".*(hôm nay|bây giờ|hiện (nay|tại|giờ)|mới nhất|tuần này|tối nay|sáng nay)",
    re.IGNORECASE,
)


def route_intent(text: str, allow_internet: bool) -> tuple[str, dict] | None:
    t = text.strip().rstrip(".!?")
    if m := NOTE_RE.match(t):
        content = m.group("content").strip()
        if len(content) >= 3:
            return "save_note", {"content": content}
    if allow_internet:
        if m := SEARCH_RE.match(t):
            query = m.group("query").strip()
            if len(query) >= 3:
                return "web_search", {"query": query}
        if REALTIME_RE.search(t):
            return "web_search", {"query": t}
    return None


# ---------------------------------------------------------------- hộp công cụ


def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


class Toolbox:
    def __init__(self, settings: Settings, reminders: Reminders, kb=None):
        self.settings = settings
        self.reminders = reminders
        self.kb = kb
        s = {"type": "string"}
        self.schemas = [
            _fn("set_reminder", "Đặt lời nhắc hoặc hẹn giờ. Dùng in_minutes cho 'sau X phút', at_time cho giờ cụ thể.",
                {"message": {**s, "description": "nội dung cần nhắc"},
                 "in_minutes": {"type": "number", "description": "nhắc sau bao nhiêu phút"},
                 "at_time": {**s, "description": "giờ nhắc, dạng HH:MM hoặc YYYY-MM-DD HH:MM"}}, ["message"]),
            _fn("list_reminders", "Xem các lời nhắc đang chờ.", {}, []),
            _fn("cancel_reminder", "Hủy lời nhắc có chứa từ khóa (hoặc 'tất cả').", {"keyword": s}, ["keyword"]),
            _fn("open_app", "Mở một ứng dụng trên máy, ví dụ VS Code, Chrome, Word, Notepad, máy tính.", {"name": s}, ["name"]),
            _fn("open_website", "Mở một trang web trong trình duyệt (tên trang như YouTube, hoặc địa chỉ URL).", {"site": s}, ["site"]),
            _fn("open_folder", "Mở thư mục như Downloads, Documents, Desktop, Pictures.", {"name": s}, ["name"]),
            _fn("save_note", "Ghi lại một ghi chú cho người dùng để tra cứu sau.", {"content": s}, ["content"]),
        ]
        if settings.allow_internet:
            self.schemas += [
                _fn("web_search", "Tìm trên Internet thông tin mới: tin tức, giá cả, sự kiện, thông tin bạn không chắc.",
                    {"query": s}, ["query"]),
                _fn("get_weather", "Xem thời tiết hiện tại và hôm nay của một địa điểm.", {"location": s}, ["location"]),
            ]

    def run(self, name: str, args: dict) -> ToolResult:
        fn = getattr(self, f"_t_{name}", None)
        if fn is None or name not in {t["function"]["name"] for t in self.schemas}:
            return ToolResult(f"Không có công cụ {name}.", "⚠️", f"Không có công cụ {name}")
        try:
            return fn(**{k: v for k, v in args.items() if v not in (None, "")})
        except Exception as e:  # trả lỗi cho LLM để nó giải thích với người dùng
            return ToolResult(f"Lỗi khi chạy {name}: {e}", "⚠️", f"Không làm được: {e}")

    # --- nhắc việc
    def _t_set_reminder(self, message: str, in_minutes: float | None = None, at_time: str | None = None) -> ToolResult:
        due = parse_due(in_minutes, at_time)
        self.reminders.add(message, due)
        when = fmt_due(due)
        return ToolResult(f"Đã đặt nhắc lúc {when}: {message}", "⏰", f"Sẽ nhắc lúc {when}: {message}")

    def _t_list_reminders(self) -> ToolResult:
        items = self.reminders.pending()
        if not items:
            return ToolResult("Không có lời nhắc nào đang chờ.", "⏰", "Không có lời nhắc nào")
        lines = [f"{fmt_due(datetime.fromisoformat(r['due']))}: {r['message']}" for r in items]
        return ToolResult("Các lời nhắc đang chờ: " + "; ".join(lines), "⏰", f"{len(items)} lời nhắc đang chờ")

    def _t_cancel_reminder(self, keyword: str = "") -> ToolResult:
        removed = self.reminders.cancel(keyword)
        if not removed:
            return ToolResult(f"Không tìm thấy lời nhắc nào khớp '{keyword}'.", "⏰", "Không có lời nhắc nào để hủy")
        names = ", ".join(r["message"] for r in removed)
        return ToolResult(f"Đã hủy {len(removed)} lời nhắc: {names}", "🗑️", f"Đã hủy nhắc: {names}")

    # --- mở
    def _t_open_app(self, name: str) -> ToolResult:
        found = find_app(name)
        if not found:
            return ToolResult(f"Không tìm thấy ứng dụng '{name}' trên máy.", "⚠️", f"Không tìm thấy ứng dụng {name}")
        label, target = found
        os.startfile(target)
        return ToolResult(f"Đã mở {label}.", "🚀", f"Đã mở {label}")

    def _t_open_website(self, site: str) -> ToolResult:
        key = site.lower().strip()
        url = SITES.get(key)
        if url is None:
            if re.match(r"^https?://", key):
                url = site.strip()
            elif re.fullmatch(r"[\w.-]+\.[a-z]{2,}(/\S*)?", key):
                url = "https://" + key
            else:  # không phải địa chỉ: mở trang tìm kiếm Google
                url = "https://www.google.com/search?q=" + urllib.parse.quote(site)
        webbrowser.open(url)
        return ToolResult(f"Đã mở {url} trong trình duyệt.", "🌐", f"Đã mở {url}")

    def _t_open_folder(self, name: str) -> ToolResult:
        key = name.lower().strip()
        sub = KNOWN_FOLDERS.get(key)
        path = Path.home() / sub if sub else Path(name).expanduser()
        if not path.is_dir():
            return ToolResult(f"Không tìm thấy thư mục '{name}'.", "⚠️", f"Không tìm thấy thư mục {name}")
        os.startfile(str(path))
        return ToolResult(f"Đã mở thư mục {path}.", "📂", f"Đã mở {path}")

    # --- ghi chú
    def _t_save_note(self, content: str) -> ToolResult:
        path = self.settings.notes_file
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%d/%m/%Y %H:%M")
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\n## Ghi chú {stamp}\n{content.strip()}\n")
        if self.kb is not None:  # để hỏi lại được ngay ("hôm trước mình ghi gì về...")
            self.kb.add_chunks([{"id": f"notes#{time.time_ns()}", "source": "ghi chú",
                                 "title": f"Ghi chú {stamp}", "text": content.strip()}])
        return ToolResult(f"Đã lưu ghi chú: {content}", "📝", "Đã lưu ghi chú")

    # --- Internet
    def _t_web_search(self, query: str) -> ToolResult:
        from ddgs import DDGS

        results = DDGS().text(query, region="vn-vi", max_results=4) or []
        if not results:
            return ToolResult(f"Không tìm thấy kết quả cho '{query}'.", "🔎", f"Không tìm thấy kết quả: {query}")
        lines = [f"- {r['title']}: {r['body']} ({r['href']})" for r in results]
        content = f"Kết quả tìm kiếm '{query}' lúc {now_text()}:\n" + "\n".join(lines)
        try:
            content += f"\n\nNội dung trang đầu tiên ({results[0]['href']}):\n{page_text(results[0]['href'])}"
        except Exception:
            pass
        host = urllib.parse.urlparse(results[0]["href"]).netloc
        return ToolResult(content, "🔎", f"Đã tìm trên web: {query} ({host}...)")

    def _t_get_weather(self, location: str) -> ToolResult:
        url = f"https://wttr.in/{urllib.parse.quote(location)}?format=j1&lang=vi"
        data = json.loads(_http_get(url, timeout=10))
        cur = data["current_condition"][0]
        today = data["weather"][0]
        desc = (cur.get("lang_vi") or cur.get("weatherDesc") or [{"value": ""}])[0]["value"]
        rain = max(int(h.get("chanceofrain", 0)) for h in today.get("hourly", [{}]))
        area = data.get("nearest_area", [{}])[0].get("areaName", [{"value": location}])[0]["value"]
        content = (
            f"Thời tiết {area} lúc {now_text()}: {desc}, {cur['temp_C']}°C (cảm giác {cur['FeelsLikeC']}°C), "
            f"độ ẩm {cur['humidity']}%. Hôm nay thấp nhất {today['mintempC']}°C, cao nhất {today['maxtempC']}°C, "
            f"khả năng mưa cao nhất {rain}%."
        )
        return ToolResult(content, "🌤️", f"Thời tiết {area}: {cur['temp_C']}°C, {desc}")
