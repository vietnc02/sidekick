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
    reply: str = ""  # câu trả lời nói ngay khi lệnh được xử lý trực tiếp (không qua LLM)
    ok: bool = True


# ---------------------------------------------------------------- nhắc việc


class Reminders:
    """Danh sách lời nhắc lưu ở data/reminders.json, có luồng nền kiểm tra mỗi giây."""

    def __init__(self, path: Path, on_due: Callable[[dict], None], on_change: Callable[[], None] | None = None):
        self.path = path
        self.on_due = on_due
        self.on_change = on_change or (lambda: None)  # danh sách thay đổi (để bảng Lịch hẹn cập nhật)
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

    def add(self, message: str, due: datetime, action: str | None = None) -> dict:
        item = {"id": uuid.uuid4().hex[:6], "message": message, "due": due.isoformat(timespec="seconds")}
        if action:
            item["action"] = action  # lệnh hẹn giờ: tới giờ Sidekick tự làm (vd "mở YouTube tìm bomman")
        with self._lock:
            self.items.append(item)
            self.items.sort(key=lambda r: r["due"])
            self._save()
        self.on_change()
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
        if removed:
            self.on_change()
        return removed

    def cancel_id(self, item_id: str) -> dict | None:
        with self._lock:
            found = next((r for r in self.items if r["id"] == item_id), None)
            if found:
                self.items.remove(found)
                self._save()
        if found:
            self.on_change()
        return found

    def start(self, stop: threading.Event) -> None:
        def loop():
            while not stop.wait(1.0):
                now = datetime.now().isoformat(timespec="seconds")
                with self._lock:
                    due = [r for r in self.items if r["due"] <= now]
                    if due:
                        self.items = [r for r in self.items if r not in due]
                        self._save()
                if due:
                    self.on_change()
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


def fmt_spoken(due: datetime) -> str:
    """Giờ để đọc thành tiếng, đúng buổi: '1 giờ 8 phút sáng', '8 giờ tối mai'."""
    h, m = due.hour, due.minute
    part = "sáng" if h < 11 else "trưa" if h < 13 else "chiều" if h < 18 else "tối"
    h12 = h if h <= 12 else h - 12
    h12 = 12 if h12 == 0 else h12
    text = f"{h12} giờ" + (" rưỡi" if m == 30 else f" {m} phút" if m else "") + f" {part}"
    days = (due.date() - datetime.now().date()).days
    return text + ("" if days == 0 else " mai" if days == 1 else f" ngày {due:%d/%m}")


def fmt_duration(minutes: float) -> str:
    if minutes < 1:
        return f"{round(minutes * 60)} giây"
    if minutes >= 60 and minutes % 60 == 0:
        return f"{int(minutes // 60)} tiếng"
    if minutes > 60:
        return f"{int(minutes // 60)} tiếng {int(minutes % 60)} phút"
    return f"{minutes:g} phút"


VI_NUMBERS = {
    "một": 1, "hai": 2, "ba": 3, "bốn": 4, "tư": 4, "năm": 5, "sáu": 6, "bảy": 7, "tám": 8, "chín": 9,
    "mười": 10, "mười một": 11, "mười hai": 12, "mười lăm": 15, "hai mươi": 20, "ba mươi": 30, "nửa": 0.5,
}
_NUM = r"(\d+(?:[.,]\d+)?|" + "|".join(sorted(VI_NUMBERS, key=len, reverse=True)) + r")"


def _num(s: str) -> float:
    s = s.strip().lower()
    return VI_NUMBERS[s] if s in VI_NUMBERS else float(s.replace(",", "."))


CLOCK_RE = re.compile(
    r"(?P<h>\d{1,2})\s*(?:giờ|h|:)\s*(?P<m>\d{1,2}|rưỡi)?\s*(?:phút)?\s*"
    r"(?P<part>sáng|trưa|chiều|tối|đêm)?\s*(?P<day>mai|ngày mai)?"
)


def parse_vi_clock(text: str) -> datetime | None:
    """'8 giờ tối', '3 giờ rưỡi chiều', '7h30 sáng mai', '15:30' -> thời điểm sắp tới gần nhất."""
    m = CLOCK_RE.search(text.lower())
    if not m:
        return None
    hour = int(m.group("h"))
    minute = 30 if m.group("m") == "rưỡi" else int(m.group("m") or 0)
    part = m.group("part")
    if part in ("chiều", "tối") and hour < 12:
        hour += 12
    elif part == "trưa" and hour < 11:
        hour += 12
    elif part == "đêm" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    now = datetime.now()
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if m.group("day"):
        due += timedelta(days=1)
    elif due <= now:
        # "8 giờ" lúc 9 giờ sáng: nếu không nói buổi thì thử 12 tiếng sau trước, rồi mới sang ngày mai
        if not part and hour < 12 and due + timedelta(hours=12) > now:
            due += timedelta(hours=12)
        else:
            due += timedelta(days=1)
    # "12h17" lúc 00:14 là 00:17 (3 phút nữa), không phải 12:17 trưa
    if not part and not m.group("day") and hour == 12 and due - timedelta(hours=12) > now:
        due -= timedelta(hours=12)
    return due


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
    "máy tính bỏ túi": "calc.exe", "máy tính cầm tay": "calc.exe", "trình duyệt": "google chrome",
}

SITES = {
    "youtube": "https://www.youtube.com", "facebook": "https://www.facebook.com", "messenger": "https://www.messenger.com",
    "gmail": "https://mail.google.com", "google": "https://www.google.com", "github": "https://github.com",
    "zalo": "https://chat.zalo.me", "tiktok": "https://www.tiktok.com", "shopee": "https://shopee.vn",
    "vnexpress": "https://vnexpress.net", "google drive": "https://drive.google.com", "drive": "https://drive.google.com",
    "google maps": "https://maps.google.com", "bản đồ": "https://maps.google.com", "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai", "stack overflow": "https://stackoverflow.com", "linkedin": "https://www.linkedin.com",
}
# Cách nhận dạng giọng nói hay ghi tên trang theo phiên âm
for _alias in ("you tube", "du túp", "diu túp", "iu túp", "yu túp", "du tub", "giu túp", "ziu túp"):
    SITES[_alias] = SITES["youtube"]
for _alias in ("phây búc", "phê búc", "face book"):
    SITES[_alias] = SITES["facebook"]
SITES["da lô"] = SITES["zalo"]


SITE_NAMES = {
    "youtube": "YouTube", "github": "GitHub", "tiktok": "TikTok", "chatgpt": "ChatGPT", "linkedin": "LinkedIn",
    "vnexpress": "VnExpress", "stack overflow": "Stack Overflow", "google drive": "Google Drive", "google maps": "Google Maps",
}


@dataclass(frozen=True)
class App:
    name: str  # tên hiển thị
    target: str  # đường dẫn .lnk hoặc "shell:AppsFolder\<AppID>" (app Microsoft Store như Teams)


_apps_cache: dict[str, App] | None = None
_apps_lock = threading.Lock()


def installed_apps() -> dict[str, App]:
    """Mọi app trong Start Menu: shortcut .lnk + app Microsoft Store (Get-StartApps). Kết quả được cache."""
    global _apps_cache
    with _apps_lock:
        if _apps_cache is not None:
            return _apps_cache
        found: dict[str, App] = {}
        roots = [
            Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
            Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        ]
        for root in roots:
            if root.exists():
                for lnk in root.rglob("*.lnk"):
                    found.setdefault(lnk.stem.lower(), App(lnk.stem, str(lnk)))
        if os.name == "nt":
            try:
                import subprocess

                out = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                    capture_output=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                ).stdout.decode("utf-8", "ignore")
                items = json.loads(out) if out.strip() else []
                for it in items if isinstance(items, list) else [items]:
                    name, app_id = it.get("Name", ""), it.get("AppID", "")
                    # chỉ lấy app Store (AppID dạng Package!App); app thường đã có shortcut .lnk ở trên
                    if name and "!" in app_id:
                        found.setdefault(name.lower(), App(name, "shell:AppsFolder\\" + app_id))
            except Exception:
                pass
        _apps_cache = {
            k: v for k, v in found.items() if not any(w in k for w in ("uninstall", "gỡ cài", "readme", "help"))
        }
        return _apps_cache


# Cách nhận dạng giọng nói hay ghi tên app theo phiên âm tiếng Việt (chỉ dùng trong lệnh mở).
APP_SOUNDS = {
    "tim": "teams", "tim s": "teams", "tím": "teams", "team": "teams", "đít cọt": "discord", "đi cọt": "discord",
    "đít co": "discord", "tê lê gram": "telegram", "te le gram": "telegram", "sờ tim": "steam", "x tim": "steam",
    "ếch xen": "excel", "ét xen": "excel", "uốt": "word", "pao pô in": "powerpoint", "va lô ran": "valorant",
    "crôm": "google chrome", "cờ rôm": "google chrome", "ét": "microsoft edge",
    "out lúc": "outlook", "ao lúc": "outlook", "nốt pát": "notepad", "da lô": "zalo",
}


def find_app(name: str, fuzzy: bool = True) -> App | None:
    key = name.lower().strip()
    key = APP_SOUNDS.get(key, key)
    target = APP_ALIASES.get(key, key)
    if target.endswith(".exe") or target.endswith(":"):
        return App(name, target)
    apps = installed_apps()
    for wanted in dict.fromkeys([target, target + "s", target.removesuffix("s")]):  # "team" ~ "teams"
        if wanted in apps:
            return apps[wanted]
        word = re.compile(rf"(?<!\w){re.escape(wanted)}(?!\w)")
        matches = [n for n in apps if word.search(n)]
        if matches:
            return apps[min(matches, key=len)]
    if fuzzy:
        close = difflib.get_close_matches(target, list(apps), n=1, cutoff=0.75)
        if close:
            return apps[close[0]]
    return None


# Ứng dụng phổ biến: tên của chúng được "mồi" cho nhận dạng giọng nói để nghe đúng (nếu máy có cài).
POPULAR_APPS = [
    "microsoft teams", "zalo", "discord", "telegram", "messenger", "steam", "google chrome", "microsoft edge", "cốc cốc",
    "word", "excel", "powerpoint", "outlook", "onenote", "visual studio code", "notion", "spotify",
    "obs studio", "figma", "postman", "skype", "teamviewer", "ultraviewer", "valorant", "league of legends",
]


def vocabulary_hint(limit: int = 20) -> str:
    """Tên các app phổ biến có trên máy, để thêm vào câu mồi cho Whisper."""
    apps = installed_apps()
    names = [apps[n].name for n in POPULAR_APPS if n in apps]
    return ", ".join(names[:limit])


KNOWN_FOLDERS = {
    "downloads": "Downloads", "tải xuống": "Downloads", "download": "Downloads",
    "documents": "Documents", "tài liệu": "Documents", "desktop": "Desktop", "màn hình": "Desktop",
    "pictures": "Pictures", "ảnh": "Pictures", "hình ảnh": "Pictures", "music": "Music", "nhạc": "Music",
    "videos": "Videos", "video": "Videos",
}


def resolve_target(target: str, exact_only: bool = False) -> tuple[str, str, str] | None:
    """Tên người dùng nói -> (loại, tên hiển thị, đích). Loại: 'app' | 'site' | 'folder'. Không chắc thì None.

    Thứ tự: app đã cài (khớp tên) -> trang web quen -> thư mục -> địa chỉ web -> app gần giống tên.
    """
    key = re.sub(r"\s+", " ", target.lower().strip(" .,!?"))
    key = re.sub(r"^(?:cái|trang|trang web|web|ứng dụng|app|phần mềm|chương trình)\s+", "", key)
    is_folder = key.startswith("thư mục ")
    key = key.removeprefix("thư mục ").strip()
    if not key or len(key.split()) > 5:
        return None
    if not is_folder:
        if app := find_app(key, fuzzy=False):
            return "app", app.name, app.target
        if key in SITES:
            url = SITES[key]
            return "site", SITE_NAMES.get(key) or next((SITE_NAMES.get(k, k.title()) for k, v in SITES.items() if v == url), key), url
    if key in KNOWN_FOLDERS:
        return "folder", KNOWN_FOLDERS[key], str(Path.home() / KNOWN_FOLDERS[key])
    if is_folder:
        return None
    if re.fullmatch(r"(https?://)?[\w-]+(\.[\w-]+)+(/\S*)?", key):
        return "site", key, key if key.startswith("http") else "https://" + key
    if exact_only:
        return None
    if found := find_app(key):
        return "app", found.name, found.target
    return None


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


_ME = r"(?:\s+(?:giúp|cho|hộ))?(?:\s+(?:mình|tôi|tớ|em|anh|chị))?"
_TAIL = r"(?:\s+(?:giúp|cho|hộ)(?:\s+(?:mình|tôi|tớ|em))?)?(?:\s+(?:lên|đi|ra|nhé|nha|với|nào|cái|luôn))*"
OPEN_RE = re.compile(
    rf"^(?:hãy\s+|làm ơn\s+)?(?:mở|bật|khởi động|chạy|vào|open|launch){_ME}\s+(?P<target>.+?){_TAIL}$", re.IGNORECASE
)
_UNIT = r"(?P<unit>giây|phút|tiếng|giờ)"
TIMER_RE = re.compile(rf"^(?:đặt\s+|bật\s+)?(?:hẹn giờ|bấm giờ|đếm ngược|timer){_ME}\s+{_NUM}\s*{_UNIT}", re.IGNORECASE)
REMIND_AFTER_RE = re.compile(
    rf"^(?:hãy\s+)?nhắc{_ME}(?P<msg>.*?)\s*(?:sau|trong)\s+{_NUM}\s*{_UNIT}(?:\s+nữa)?(?P<msg2>.*)$", re.IGNORECASE
)
REMIND_AT_RE = re.compile(rf"^(?:hãy\s+)?nhắc{_ME}(?P<msg>.*?)\s*(?:vào\s+)?lúc\s+(?P<time>.+)$", re.IGNORECASE)
REMIND_AT_FIRST_RE = re.compile(rf"^(?:vào\s+)?lúc\s+(?P<time>.+?)\s+nhắc{_ME}\s*(?P<msg>.*)$", re.IGNORECASE)


# Cách nói tự nhiên: "Sidekick ơi, mở YouTube lên cho tôi xem", "cho tôi xem YouTube", "nghe nhạc trên YouTube".
ADDRESS_RE = re.compile(r"^(?:(?:sidekick|bạn|ê|này|alo|hey|ok)(?:\s+ơi)?\s*[,.!]?\s+)+", re.IGNORECASE)
OPEN_VERB_RE = re.compile(r"(?<!\w)(mở|bật|khởi động|chạy|vào|xem|nghe|coi|open|launch)(?!\w)", re.IGNORECASE)
QUESTION_RE = re.compile(
    r"(làm sao|làm thế nào|như thế nào|thế nào|tại sao|vì sao|cách nào|cách để|là gì|có nên|bằng cách|\?$)", re.IGNORECASE
)
FILLER_WORDS = {
    "giúp", "cho", "hộ", "mình", "tôi", "tớ", "em", "anh", "chị", "lên", "đi", "ra", "nhé", "nha", "với", "nào",
    "cái", "luôn", "trang", "web", "ứng", "dụng", "app", "xem", "nghe", "coi", "bạn", "ơi", "trên", "giùm", "dùm",
    "sidekick", "được", "không", "đang", "muốn", "hãy", "làm", "ơn", "một", "chút", "đó", "này", "thử",
}


def find_open_target(text: str) -> str | None:
    """Tìm thứ cần mở ở bất kỳ đâu sau động từ mở/bật/xem...; chỉ nhận tên khớp chính xác (không đoán mò)."""
    if QUESTION_RE.search(text):
        return None
    verb = OPEN_VERB_RE.search(text)
    if not verb:
        return None
    words = re.sub(r"[^\w\s./:-]", " ", text[verb.end():]).split()
    for n in (3, 2, 1):
        for i in range(len(words) - n + 1):
            chunk = words[i : i + n]
            if chunk[0].lower() in FILLER_WORDS or chunk[-1].lower() in FILLER_WORDS:
                continue
            candidate = " ".join(chunk)
            found = resolve_target(candidate, exact_only=True) if len(candidate) >= 2 else None
            # "nghe nhạc trên YouTube" không có nghĩa là mở thư mục Music: thư mục chỉ khi nói rõ "thư mục".
            if found and (found[0] != "folder" or "thư mục" in text.lower()):
                return candidate
    return None


_YT = r"(?:youtube|you tube|du túp|diu túp|iu túp|yu túp)"
MEDIA_VERB_RE = re.compile(r"(?<!\w)(mở|bật|phát|chơi|nghe|xem|tìm|play)(?!\w)", re.IGNORECASE)
MEDIA_KIND_RE = re.compile(r"(?<!\w)(?:bài hát|bài nhạc|ca khúc|bài|video|clip|mv|nhạc)\s+(?P<q>.+)$", re.IGNORECASE)
ON_YT_RE = re.compile(rf"^(?P<q>.+?)\s+(?:trên|ở|qua|bằng)\s+{_YT}(?P<rest>.*)$", re.IGNORECASE)
MEDIA_TAIL_RE = re.compile(
    r"(?:\s+(?:cho|giúp|hộ|giùm)(?:\s+(?:mình|tôi|tớ|em|anh|chị))?|\s+(?:đi|nhé|nha|với|lên|nào|luôn|nghe|xem))+$",
    re.IGNORECASE,
)


# Tìm kiếm ngay trên trang: "tìm bài thất tình trên YouTube", "mở Shopee tìm tai nghe", "tìm trên Google cách nấu phở"
SEARCH_URLS = {
    "youtube": "https://www.youtube.com/results?search_query={}",
    "google": "https://www.google.com/search?q={}",
    "shopee": "https://shopee.vn/search?keyword={}",
    "lazada": "https://www.lazada.vn/catalog/?q={}",
    "tiki": "https://tiki.vn/search?q={}",
    "tiktok": "https://www.tiktok.com/search?q={}",
    "facebook": "https://www.facebook.com/search/top?q={}",
    "github": "https://github.com/search?q={}",
    "wikipedia": "https://vi.wikipedia.org/w/index.php?search={}",
    "wiki": "https://vi.wikipedia.org/w/index.php?search={}",
    "spotify": "https://open.spotify.com/search/{}",
    "google maps": "https://www.google.com/maps/search/{}",
    "bản đồ": "https://www.google.com/maps/search/{}",
    "vnexpress": "https://timkiem.vnexpress.net/?q={}",
    "stack overflow": "https://stackoverflow.com/search?q={}",
}
SEARCH_SITE_ALIASES = {"you tube": "youtube", "du túp": "youtube", "diu túp": "youtube", "iu túp": "youtube",
                       "gu gồ": "google", "phây búc": "facebook", "sô pi": "shopee", "tóp tóp": "tiktok"}
_SITE = "|".join(re.escape(k) for k in sorted([*SEARCH_URLS, *SEARCH_SITE_ALIASES], key=len, reverse=True))
_FIND = r"(?:tìm kiếm|tìm|search|tra cứu|tra)"
_ON = r"(?<!\w)(?:trên|ở|trong|bằng)"
_ME_ = r"(?:\s+(?:giúp|cho|hộ))?(?:\s+(?:mình|tôi|tớ|em))?"
SITE_SEARCH_RES = [
    # tìm X trên YouTube
    re.compile(rf"(?<!\w){_FIND}{_ME_}(?:\s+(?:về|xem))?\s+(?P<q>.+?)\s+{_ON}\s+(?P<site>{_SITE})(?!\w)", re.IGNORECASE),
    # tìm trên YouTube X
    re.compile(rf"(?<!\w){_FIND}{_ME_}\s+{_ON}\s+(?P<site>{_SITE})(?!\w){_ME_}\s+(?:về\s+)?(?P<q>.+)", re.IGNORECASE),
    # trên YouTube tìm X
    re.compile(rf"{_ON}\s+(?P<site>{_SITE})(?!\w)\s+{_FIND}{_ME_}\s+(?:về\s+)?(?P<q>.+)", re.IGNORECASE),
    # mở YouTube (rồi/và) tìm X
    re.compile(rf"(?<!\w)(?:mở|vào|bật|lên)\s+(?P<site>{_SITE})(?!\w)(?:\s+(?:rồi|và|để))?\s+{_FIND}{_ME_}\s+(?P<q>.+)", re.IGNORECASE),
]


# "tìm bomman trên thanh công cụ tìm kiếm": phần chỉ chỗ gõ, không thuộc từ khóa
SEARCH_BAR_RE = re.compile(
    r"\s*(?:(?:trên|ở|trong|vào|tại)\s+)?(?:thanh|ô|khung|mục|hộp)(?:\s+công cụ)?\s+(?:tìm kiếm|tìm|search)(?:\s+(?:của\s+)?(?:nó|youtube|google|trang))?",
    re.IGNORECASE,
)


OPEN_ON_YOUTUBE_RE = re.compile(
    rf"(?<!\w)(?:mở|vào|bật|lên)\s+(?:youtube|yt|du tốp|diu tốp)(?!\w)(?:\s+(?:rồi|và|để))?\s+"
    rf"(?:mở|xem|phát|bật|nghe|coi|chơi|play){_ME_}\s+(?:video\s+|bài\s+|clip\s+)?(?P<q>.+)$",
    re.IGNORECASE,
)

PLAY_FIRST_RE = re.compile(
    r"\s+(?:và|rồi|xong)\s+(?:mở|phát|bật|xem|chạy|chọn|bấm vào|play)\s+"
    r"(?:(?:1|một)\s+(?:video|bài|clip|cái)(?:\s+(?:bất kỳ|đầu tiên|nào đó|nào))?|(?:video|bài|clip|cái|kết quả)\s+đầu tiên|luôn|lên)"
    r"(?:\s+(?:đi|nhé|nha|lên|cho\s+(?:tôi|mình)|giúp\s+(?:tôi|mình)))*$",
    re.IGNORECASE,
)


def find_site_search(text: str) -> tuple[str, str] | None:
    """Trả (tên trang, từ khóa) nếu người dùng muốn tìm kiếm ngay trên một trang cụ thể."""
    for pattern in SITE_SEARCH_RES:
        if m := pattern.search(text):
            site = m.group("site").lower()
            site = SEARCH_SITE_ALIASES.get(site, site)
            query = SEARCH_BAR_RE.sub("", m.group("q")).replace('"', " ").replace("“", " ").replace("”", " ").replace("'", " ")
            query = re.sub(r"\s+", " ", query)
            query = MEDIA_TAIL_RE.sub("", query).strip(" ,.")
            query = re.sub(r"^(?:về|xem|kiếm)\s+", "", query, flags=re.IGNORECASE)
            if query and not all(w in FILLER_WORDS for w in query.lower().split()):
                return site, query
    return None


# Nhận dạng giọng nói hay nghe "Mở" ở đầu câu thành "Mà", "Màu"... (đo trên giọng người dùng).
MISHEARD_OPEN_RE = re.compile(r"^(?:mà|màu|mạ|mỡ|mớ|mổ|mờ|mỏ|mợ)\s+", re.IGNORECASE)


def find_youtube_query(text: str) -> str | None:
    """'Mở bài hát Thất tình trên YouTube cho tôi' -> 'Thất tình'. Không có tên bài/video thì None."""
    if QUESTION_RE.search(text) or re.search(r"(?<!\w)(gì|nào)(?!\w)", text, re.IGNORECASE):
        return None
    verb = MEDIA_VERB_RE.search(text)
    if not verb:
        return None
    rest = text[verb.end():].strip()
    # "mở YouTube bài X" / "mở cho tôi trên YouTube bài X": bỏ phần nói về YouTube ở đầu
    rest = re.sub(rf"^(?:(?:cho|giúp|hộ)\s+)?(?:(?:mình|tôi|tớ|em)\s+)?(?:(?:trên|trong)\s+)?{_YT}\s+", "", rest, flags=re.IGNORECASE)
    m = MEDIA_KIND_RE.search(rest)
    has_kind = m is not None
    query = m.group("q") if m else rest
    if yt := ON_YT_RE.match(query):
        query = yt.group("q")
    elif not has_kind:
        return None  # "mở X" không nói bài hát/video, cũng không nói "trên YouTube": không phải lệnh phát
    query = re.sub(rf"^(?:trên|ở|qua|bằng)\s+{_YT}(?!\w).*$", "", query, flags=re.IGNORECASE)  # "nghe nhạc trên YouTube"
    query = MEDIA_TAIL_RE.sub("", query).strip(" ,.")
    words = query.lower().split()
    if not words or all(w in FILLER_WORDS for w in words) or re.fullmatch(_YT, query.lower()):
        return None
    return query


def _clean_msg(*parts: str) -> str:
    msg = " ".join(p.strip() for p in parts if p and p.strip())
    msg = re.sub(r"^(?:là|để|rằng|nhớ|về việc|về|phải)\s+", "", msg.strip(" ,.")).strip()
    msg = re.sub(r"\s+(?:nhé|nha|với|nhá|đi)$", "", msg).strip(" ,.")
    return msg[:1].upper() + msg[1:] if msg else "Đến giờ rồi"


def _minutes(num: str, unit: str) -> float:
    n = _num(num)
    return n / 60 if unit == "giây" else n * 60 if unit in ("tiếng", "giờ") else n


# ---------------------------------------------------------------- danh bạ chat

def _fold(text: str) -> str:
    """Bỏ dấu, viết thường: 'Minh Thư' -> 'minh thu' (để so tên khi bị nghe nhầm dấu)."""
    import unicodedata

    text = unicodedata.normalize("NFD", text.lower()).replace("đ", "d")
    return re.sub(r"\s+", " ", "".join(c for c in text if unicodedata.category(c) != "Mn")).strip()


class Contacts:
    """Danh bạ: tên -> link mở thẳng cuộc trò chuyện (Messenger, Zalo web, Teams...). Lưu ở data/contacts.tsv."""

    def __init__(self, path: Path):
        self.path = path
        self.items: dict[str, str] = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if "\t" in line and not line.startswith("#"):
                    name, url = line.split("\t", 1)
                    self.items[name.strip()] = url.strip()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["# Danh bạ chat của Sidekick: <tên><TAB><link cuộc trò chuyện>"]
        lines += [f"{n}\t{u}" for n, u in sorted(self.items.items())]
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def add(self, name: str, url: str) -> None:
        for existing in list(self.items):  # lưu lại cùng tên thì thay link cũ
            if _fold(existing) == _fold(name):
                del self.items[existing]
        self.items[name] = url
        self._save()

    def remove(self, name: str) -> str | None:
        found = self.find(name)
        if found:
            del self.items[found[0]]
            self._save()
            return found[0]
        return None

    def find(self, name: str) -> tuple[str, str] | None:
        """Khớp tên không phân biệt dấu, chịu được nghe nhầm nhẹ ('minh thu' ~ 'Minh Thư')."""
        if not self.items:
            return None
        wanted = _fold(name)
        folded = {_fold(n): n for n in self.items}
        if wanted in folded:
            n = folded[wanted]
            return n, self.items[n]
        contains = [f for f in folded if f in wanted or wanted in f]
        best = min(contains, key=lambda f: abs(len(f) - len(wanted))) if contains else None
        if best is None:
            close = difflib.get_close_matches(wanted, list(folded), n=1, cutoff=0.75)
            best = close[0] if close else None
        return (folded[best], self.items[folded[best]]) if best else None

    def names(self) -> list[str]:
        return sorted(self.items)


def read_clipboard() -> str:
    if os.name != "nt":
        return ""
    import subprocess

    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw"],
            capture_output=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.decode("utf-8", "ignore")
        return out.strip()
    except Exception:
        return ""


_URL = r"(?P<url>(?:https?://|tel:|zalo://|msteams:)\S+)"
SAVE_CONTACT_RE = re.compile(
    rf"^(?:hãy\s+)?(?:lưu|thêm|ghi)\s+(?:vào\s+)?(?:liên hệ|danh bạ|số|chat|link chat)\s+(?:của\s+|tên\s+)?(?P<name>.+?)(?:\s*[:,\-]?\s*{_URL})?$",
    re.IGNORECASE,
)
DELETE_CONTACT_RE = re.compile(r"^(?:hãy\s+)?(?:xóa|xoá|bỏ)\s+(?:liên hệ|danh bạ)\s+(?:của\s+)?(?P<name>.+)$", re.IGNORECASE)
LIST_CONTACTS_RE = re.compile(r"(?:danh bạ|liên hệ)\s+(?:có|gồm)\s+(?:những\s+)?(?:ai|gì)|xem\s+danh bạ|mở\s+danh bạ", re.IGNORECASE)
OPEN_CHAT_RE = re.compile(
    r"(?:đoạn\s+|cuộc\s+|phần\s+|khung\s+)?(?:chat|tin nhắn|nhắn tin|trò chuyện|messenger|mess|inbox|ib)"
    r"\s+(?:với|cho|của)\s+(?P<name>.+)$",
    re.IGNORECASE,
)
# Đuôi câu không thuộc tên người: "... trên Facebook", "... cho tao", "... giúp mình nhé"
_PRONOUNS = "mình|tôi|tớ|tao|em|anh|chị|mày|bạn|tui"
_PRONOUN = rf"(?:{_PRONOUNS})"
NAME_TAIL_RE = re.compile(
    rf"(?:\s+(?:trên|trong|ở|qua|bằng)\s+(?:facebook|messenger|mess|zalo|teams)"
    rf"|\s+(?:giúp|cho|hộ|giùm|dùm)(?:\s+{_PRONOUN})?|\s+{_PRONOUN}$|\s+(?:đi|nhé|nha|với|lên|luôn|nào|cái))+$",
    re.IGNORECASE,
)
# Link mở thẳng một cuộc trò chuyện
CHAT_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:facebook\.com/messages/\S+|messenger\.com/\S+|m\.me/\S+|chat\.zalo\.me/\S+"
    r"|zalo\.me/\S+|teams\.microsoft\.com/l/chat/\S+|web\.whatsapp\.com/\S+|wa\.me/\S+|t\.me/\S+)",
    re.IGNORECASE,
)
_SAVE_WORDS = re.compile(
    rf"(?<!\w)(?:hãy|lưu|thêm|ghi|vào|mở|bật|xem|truy cập|liên hệ|danh bạ|link|đường dẫn|chat|trò chuyện|tin nhắn|messenger|"
    rf"của|với|là|đây|này|cho|giúp|hộ|nhé|nha|đi|{_PRONOUNS})(?!\w)",
    re.IGNORECASE,
)


def clean_name(name: str) -> str:
    return NAME_TAIL_RE.sub("", name.strip(" ,.:")).strip(" ,.:")


# "nhắn Minh Thư là tối nay 8 giờ họp", "gửi tin nhắn cho Minh Thư: mai mình đến muộn"
COMPOSE_RE = re.compile(
    r"^(?:hãy\s+)?(?:gửi tin nhắn|soạn tin nhắn|nhắn tin|soạn tin|gửi tin|nhắn|gửi)"
    r"(?:\s+(?:giúp|hộ)(?:\s+(?:mình|tôi|tớ|tao))?)?\s+(?:cho|tới|đến|với)?\s*(?P<rest>.+)$",
    re.IGNORECASE,
)
MESSAGE_SEP_RE = re.compile(r"^(?P<name>.+?)\s*(?:\s(?:là|rằng|nói là|bảo là|với nội dung|nội dung)\s|:\s*)(?P<msg>.+)$", re.IGNORECASE)


def find_contact_command(t: str) -> tuple[str, dict] | None:
    if (m := COMPOSE_RE.match(t)) and not QUESTION_RE.search(t):
        return "compose_message", {"text": m.group("rest").strip()}
    if m := SAVE_CONTACT_RE.match(t):
        name = clean_name(m.group("name"))
        if name:
            return "save_contact", {"name": name, "url": m.group("url") or ""}
    # Tin nhắn có link chat kèm tên ("Minh Thư https://...", "link chat với Minh Thư là https://..."): lưu luôn
    if url := CHAT_URL_RE.search(t):
        rest = (t[: url.start()] + " " + t[url.end():]).strip()
        name = clean_name(re.sub(r"\s+", " ", _SAVE_WORDS.sub(" ", rest)))
        link = url.group(0) if url.group(0).startswith("http") else "https://" + url.group(0)
        if name and len(name.split()) <= 5:
            return "save_contact", {"name": name, "url": link}
    if m := DELETE_CONTACT_RE.match(t):
        return "delete_contact", {"name": clean_name(m.group("name"))}
    if LIST_CONTACTS_RE.search(t):
        return "list_contacts", {}
    if m := OPEN_CHAT_RE.search(t):
        name = clean_name(m.group("name"))
        if name and len(name.split()) <= 5 and not QUESTION_RE.search(t):
            return "open_chat", {"name": name}
    return None


# ---------------------------------------------------------------- điều khiển máy & nhạc

_MEDIA_NOUN = r"(?:nhạc|video|clip|bài hát|bài|youtube|spotify|phim)"
MEDIA_NEXT_RE = re.compile(rf"(?:{_MEDIA_NOUN})\s+(?:tiếp theo|tiếp|kế tiếp|kế|sau)|qua bài|chuyển bài|đổi bài|next", re.IGNORECASE)
MEDIA_PREV_RE = re.compile(rf"(?:{_MEDIA_NOUN})\s+(?:trước|lúc nãy|vừa nãy)|quay lại bài|lùi bài|previous", re.IGNORECASE)
MEDIA_PAUSE_RE = re.compile(rf"(?<!\w)(?:tạm dừng|dừng|ngừng|tắt|pause)\s+(?:cái\s+)?{_MEDIA_NOUN}(?!\w)", re.IGNORECASE)
MEDIA_PLAY_RE = re.compile(
    rf"(?<!\w)(?:phát tiếp|tiếp tục|bật lại|mở lại|cho chạy tiếp|play)\s+(?:cái\s+)?{_MEDIA_NOUN}(?!\w)"
    rf"|(?<!\w){_MEDIA_NOUN}\s+(?:tiếp đi|chạy tiếp)", re.IGNORECASE,
)

VOL_WORD = r"(?:âm lượng|volume|loa)"
MUTE_RE = re.compile(r"(?<!\w)(?:tắt tiếng|tắt âm thanh|tắt loa|mute|bật tiếng|mở tiếng|bật âm thanh|bật loa|bỏ tắt tiếng)(?!\w)", re.IGNORECASE)
VOLUME_SET_RE = re.compile(rf"{VOL_WORD}\s*(?:ở|về|lên|xuống|thành|mức|đến|tới)?\s*(?:mức\s*)?(?P<n>\d{{1,3}})\s*(?:%|phần trăm)?", re.IGNORECASE)
VOLUME_UP_RE = re.compile(
    rf"(?:tăng|vặn to|cho to|mở to|bật to)\s+(?:{VOL_WORD}|tiếng)|{VOL_WORD}\s+(?:to|lớn|cao)\s*(?:lên|hơn)?"
    rf"|(?:to|lớn)\s+(?:tiếng|loa)\s+(?:lên|hơn)", re.IGNORECASE,
)
VOLUME_DOWN_RE = re.compile(
    rf"(?:giảm|vặn nhỏ|cho nhỏ|bớt)\s+(?:{VOL_WORD}|tiếng)|{VOL_WORD}\s+(?:nhỏ|bé|thấp)\s*(?:lại|xuống|hơn)?"
    rf"|(?:nhỏ|bé)\s+(?:tiếng|loa)\s+(?:lại|xuống|hơn)", re.IGNORECASE,
)
STEP_RE = re.compile(r"(?P<n>\d{1,3})\s*(?:%|phần trăm)", re.IGNORECASE)
SCREENSHOT_RE = re.compile(r"chụp\s+(?:ảnh\s+|lại\s+)?màn hình|screenshot", re.IGNORECASE)
LOCK_RE = re.compile(r"^(?:hãy\s+)?khóa\s+(?:máy|màn hình|máy tính)|lock\s+(?:máy|screen)", re.IGNORECASE)
POWER_RE = re.compile(
    rf"^(?:hãy\s+)?(?P<act>tắt máy(?: tính)?|tắt nguồn|khởi động lại(?: máy)?(?: tính)?|restart|shutdown)"
    rf"(?:\s+(?:sau|trong)\s+{_NUM}\s*{_UNIT}(?:\s+nữa)?)?(?:\s+(?:giúp|cho|hộ|đi|nhé|nha|luôn)(?:\s+{_PRONOUN})?)*$",
    re.IGNORECASE,
)
CANCEL_POWER_RE = re.compile(r"(?:hủy|huỷ|thôi|dừng|bỏ)\s+(?:lệnh\s+|việc\s+)?(?:tắt máy|khởi động lại|hẹn giờ tắt máy)|đừng tắt máy", re.IGNORECASE)


def find_system_command(t: str) -> tuple[str, dict] | None:
    if CANCEL_POWER_RE.search(t):
        return "cancel_power", {}
    if m := POWER_RE.match(t):
        act = "restart" if re.search(r"khởi động lại|restart", m.group("act"), re.IGNORECASE) else "shutdown"
        minutes = _minutes(m.group(2), m.group("unit")) if m.group(2) else None
        return "power", {"action": act, "minutes": minutes}
    if LOCK_RE.search(t):
        return "lock_screen", {}
    if SCREENSHOT_RE.search(t):
        return "screenshot", {}
    if MUTE_RE.search(t):
        return "volume", {"mode": "mute"}
    # "giảm âm lượng 20%" là giảm thêm 20%, còn "âm lượng 50%" là đặt về 50%: xét tăng/giảm trước
    for pattern, sign in ((VOLUME_UP_RE, 1), (VOLUME_DOWN_RE, -1)):
        if pattern.search(t):
            step = STEP_RE.search(t)
            return "volume", {"mode": "change", "percent": sign * (int(step.group("n")) if step else 10)}
    if m := VOLUME_SET_RE.search(t):
        return "volume", {"mode": "set", "percent": int(m.group("n"))}
    if MEDIA_NEXT_RE.search(t):
        return "media", {"action": "next"}
    if MEDIA_PREV_RE.search(t):
        return "media", {"action": "prev"}
    if MEDIA_PAUSE_RE.search(t):
        return "media", {"action": "pause"}
    if MEDIA_PLAY_RE.search(t):
        return "media", {"action": "play"}
    return None


def route_intent(text: str, allow_internet: bool) -> tuple[str, dict] | None:
    """Lệnh rõ ràng -> (tên công cụ, tham số). None = để LLM tự hiểu."""
    t = re.sub(r"\s+", " ", text.strip().rstrip(".!?"))
    t = ADDRESS_RE.sub("", t)  # bỏ lời gọi ở đầu câu: "Sidekick ơi, ..."
    routed = _route(t, allow_internet)
    if routed is None and MISHEARD_OPEN_RE.match(t):
        # "Mà bài hát Thất Tình trên YouTube" -> thử lại như "Mở bài hát ..."; chỉ nhận nếu phần sau đúng là lệnh mở/phát
        retry = _route(MISHEARD_OPEN_RE.sub("Mở ", t), allow_internet)
        if retry and retry[0] in {"open_target", "play_youtube", "search_site"}:
            return retry
    return routed


def _route(t: str, allow_internet: bool) -> tuple[str, dict] | None:
    # "xem lịch hẹn", "mình có lịch gì không", "danh sách công việc đã lên lịch"
    if LIST_SCHEDULE_RE.search(t):
        return "list_reminders", {}
    # Hẹn giờ làm một việc: "lên lịch 11h45 mở YouTube tìm bomman", "mở Zalo lúc 9 giờ"
    if found := find_schedule_command(t, allow_internet):
        return found
    # Dạy từ mới cho nhận dạng giọng nói
    if found := find_learn_command(t):
        return found
    # Điều khiển máy và nhạc/video: âm lượng, chụp màn hình, khóa máy, tắt máy, bài tiếp theo...
    if found := find_system_command(t):
        return found

    # Danh bạ chat: "mở chat với Minh Thư", "lưu liên hệ Minh Thư" (trước tìm kiếm: "tìm chat với X trên Facebook" là mở chat)
    if found := find_contact_command(t):
        return found

    # "lên YouTube mở/xem/phát cs2 major": phát luôn video đầu tiên khớp từ khóa
    if m := OPEN_ON_YOUTUBE_RE.search(t):
        query = re.sub(r"\s+", " ", m.group("q").replace('"', " ").replace("'", " ")).strip(" .,!?")
        if query and not re.fullmatch(r"(?:lên|ra|đi|nhé|nha|giúp\s+\w+|cho\s+\w+)", query):
            return "play_youtube", {"query": query}

    # "tìm bomman trên YouTube và mở 1 video": tìm rồi phát luôn video đầu tiên
    if m := PLAY_FIRST_RE.search(t):
        found = find_site_search(t[: m.start()])
        if found and found[0] == "youtube":
            return "play_youtube", {"query": found[1]}

    # Tìm kiếm ngay trên một trang cụ thể (YouTube, Google, Shopee...)
    if found := find_site_search(t):
        return "search_site", {"site": found[0], "query": found[1]}

    # Hẹn giờ / nhắc việc
    if m := TIMER_RE.match(t):
        minutes = _minutes(m.group(1), m.group("unit"))
        return "set_reminder", {"message": f"Hết {fmt_duration(minutes)} rồi", "in_minutes": minutes}
    if m := REMIND_AFTER_RE.match(t):
        return "set_reminder", {"message": _clean_msg(m.group("msg"), m.group("msg2")),
                                "in_minutes": _minutes(m.group(2), m.group("unit"))}
    for pattern in (REMIND_AT_RE, REMIND_AT_FIRST_RE):
        if (m := pattern.match(t)) and (due := parse_vi_clock(m.group("time"))):
            # "nhắc tôi lúc 8 giờ tối gọi mẹ": phần sau giờ cũng là nội dung nhắc
            clock = CLOCK_RE.search(m.group("time").lower())
            after = m.group("time")[clock.end():] if clock else ""
            return "set_reminder", {"message": _clean_msg(m.group("msg"), after), "at_time": due.strftime("%Y-%m-%d %H:%M")}

    # Phát bài hát / video trên YouTube
    if query := find_youtube_query(t):
        return "play_youtube", {"query": query}

    # Mở app / trang web / thư mục: chỉ khi tìm thấy đúng thứ cần mở ("mở rộng ..." không khớp gì -> LLM)
    if (m := OPEN_RE.match(t)) and resolve_target(m.group("target")):
        return "open_target", {"target": m.group("target")}
    if target := find_open_target(t):
        return "open_target", {"target": target}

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


# ---------------------------------------------------------------- hẹn giờ làm việc
LIST_SCHEDULE_RE = re.compile(
    r"^(?:(?:cho\s+(?:tôi|mình|tớ)\s+)?(?:xem|mở|liệt kê|đọc)\s+)?(?:danh sách\s+)?(?:các\s+|những\s+)?"
    r"(?:lịch hẹn|lịch|lời nhắc|nhắc nhở|(?:công\s+)?việc\s+(?:đã\s+)?(?:lên lịch|hẹn giờ|hẹn|đặt lịch))"
    r"(?:\s+(?:của\s+)?(?:tôi|mình|tớ))?(?:\s+(?:đâu|nào|gì|đi|nhé))*$"
    r"|^(?:tôi|mình|tớ)?\s*(?:có|đang có)\s+(?:lịch(?:\s+hẹn)?|lời nhắc|việc)\s+(?:gì|nào)(?:\s+(?:không|chưa|nữa))?$",
    re.IGNORECASE,
)
# Việc làm được khi tới giờ mà không cần hỏi lại người dùng (tắt máy đã có hẹn giờ riêng của Windows).
SCHEDULABLE = {"open_target", "play_youtube", "search_site", "media", "volume", "screenshot", "lock_screen", "open_chat"}
_ACT = (r"(?:mở|bật|tắt|tìm|phát|chơi|nghe|xem|vào|lên|chạy|khóa|chụp|tăng|giảm|dừng|qua|chuyển|"
        r"play|open|search)")
_WHEN = r"(?:vào|lúc|đến|tới|khoảng)"
_SCHEDULE = r"(?:lên lịch|đặt lịch|lập lịch|hẹn giờ|hẹn|đặt giờ)"
SCHEDULE_RES = [
    # lên lịch (cho tôi) (vào) 11h45 (thì/để) mở YouTube ...
    re.compile(rf"^(?:hãy\s+)?{_SCHEDULE}{_ME}\s+(?:{_WHEN}\s+)?(?P<time>.+?)\s+(?:thì\s+|để\s+|sẽ\s+)?(?P<cmd>{_ACT}\s.+)$", re.IGNORECASE),
    # lên lịch mở YouTube vào 11h45
    re.compile(rf"^(?:hãy\s+)?{_SCHEDULE}{_ME}\s+(?:để\s+)?(?P<cmd>{_ACT}\s.+?)\s+(?:{_WHEN}\s+)?(?P<time>\S+.*)$", re.IGNORECASE),
    # 23h57 (thì) lên YouTube ... : giờ trơn ở đầu câu, không có "lúc"
    re.compile(rf"^(?P<time>\d{{1,2}}\s*(?:h|giờ|:)\s*(?:\d{{1,2}}|rưỡi)?(?:\s*phút)?(?:\s*(?:sáng|trưa|chiều|tối|đêm))?(?:\s*(?:nay|mai))?)"
               rf"\s*[,.]?\s+(?:thì\s+|hãy\s+)?(?P<cmd>{_ACT}\s.+)$", re.IGNORECASE),
    # lúc 11h45 (thì) mở YouTube ... / sau 10 phút (thì) chụp màn hình
    re.compile(rf"^(?P<time>(?:{_WHEN}|sau|trong)\s+.+?)\s+(?:thì\s+|hãy\s+)?(?P<cmd>{_ACT}\s.+)$", re.IGNORECASE),
    # 10 phút nữa (thì) chụp màn hình
    re.compile(rf"^(?P<time>{_NUM}\s*{_UNIT}\s+nữa)\s*[,.]?\s+(?:thì\s+|hãy\s+)?(?P<cmd>{_ACT}\s.+)$", re.IGNORECASE),
    # mở Zalo lúc 9 giờ / chụp màn hình sau 10 phút (nữa)
    re.compile(rf"^(?P<cmd>{_ACT}\s.+?)\s+(?P<time>(?:{_WHEN}|sau)\s+.+)$", re.IGNORECASE),
]
# Khoảng thời gian phải có "sau/trong" hoặc "nữa": "9 giờ" là 9 giờ đúng, "9 giờ nữa"/"sau 9 tiếng" mới là khoảng
_RELATIVE_RE = re.compile(rf"^(?P<pre>(?:sau|trong)\s+)?{_NUM}\s*{_UNIT}(?P<post>\s+nữa)?$", re.IGNORECASE)


def parse_when(text: str) -> datetime | None:
    """'11h45', '8 giờ tối mai', 'sau 10 phút', '2 tiếng nữa' -> thời điểm; không phải thời gian -> None."""
    text = re.sub(rf"^{_WHEN}\s+", "", text.strip(" ,."), flags=re.IGNORECASE)
    text = re.sub(r"\s+(?:nhé|nha|nhá|đi|nữa nhé)$", "", text, flags=re.IGNORECASE)
    if (m := _RELATIVE_RE.match(text)) and (m.group("pre") or m.group("post")):
        return datetime.now() + timedelta(minutes=_minutes(m.group(2), m.group("unit")))
    # Chỉ nhận khi cả cụm là giờ giấc ("11h45 tối"), không nhận "8 giờ" lẫn trong câu dài
    if re.fullmatch(r"\d{1,2}\s*(?:giờ|h|:)\s*(?:\d{1,2}|rưỡi)?\s*(?:phút)?\s*(?:sáng|trưa|chiều|tối|đêm)?\s*(?:mai|ngày mai)?"
                    r"(?:\s+(?:sáng|trưa|chiều|tối|đêm)\s*(?:nay|mai)?)?", text, re.IGNORECASE):
        return parse_vi_clock(text)
    return None


def describe_action(name: str, args: dict, fallback: str) -> str:
    if name == "search_site":
        return f"tìm {args['query']} trên {SITE_NAMES.get(args['site'], args['site'])}"
    if name == "play_youtube":
        return f"phát {args['query']} trên YouTube"
    if name == "open_target":
        found = resolve_target(args["target"])
        return f"mở {found[1] if found else args['target']}"
    if name == "open_chat":
        return f"mở chat với {args.get('name', '')}".strip()
    return fallback[:1].lower() + fallback[1:]


def find_schedule_command(t: str, allow_internet: bool) -> tuple[str, dict] | None:
    for pattern in SCHEDULE_RES:
        m = pattern.match(t)
        if not m or not (due := parse_when(m.group("time"))):
            continue
        command = m.group("cmd").strip(" ,.")
        routed = _route(command, allow_internet)
        if routed is None or routed[0] not in SCHEDULABLE:
            continue
        return "schedule_action", {"command": command, "at_time": due.strftime("%Y-%m-%d %H:%M")}
    return None


# ---------------------------------------------------------------- dạy từ cho nhận dạng giọng nói
# "sửa từ đét lai thành deadline", "dạy từ: chiu là chill", "học từ "phây" nghĩa là "Facebook""
LEARN_RE = re.compile(
    r"^(?:hãy\s+)?(?:sửa|dạy|học)(?:\s+(?:cho\s+)?(?:mình|tôi|tớ|tao|em|bạn))?\s+(?:từ|chữ)\s*:?\s*"
    r"[\"“'‘]?(?P<heard>[^\"”'’]+?)[\"”'’]?\s+(?:thành|nghĩa là|là|=|->|→)\s+"
    r"[\"“'‘]?(?P<word>[^\"”'’]+?)[\"”'’]?(?:\s+(?:nhé|nha|đi))?$",
    re.IGNORECASE,
)


def find_learn_command(t: str) -> tuple[str, dict] | None:
    m = LEARN_RE.match(t)
    if not m:
        return None
    heard, word = m.group("heard").strip(), m.group("word").strip()
    if not heard or not word or len(heard.split()) > 6 or len(word.split()) > 4 or heard.lower() == word.lower():
        return None
    # "sửa từ này thành tiếng Anh", "sửa chữ đó thành in hoa": nhờ sửa văn bản, không phải dạy từ
    if heard.lower() in {"này", "đó", "kia", "ấy", "trên", "dưới", "sau", "trước"} or re.match(
        r"(?:tiếng|chữ|in |viết|số)", word, re.IGNORECASE
    ):
        return None
    return "learn_word", {"heard": heard, "word": word}


def load_learned_words(path: Path) -> list[tuple[str, str]]:
    if not path.exists():
        return []
    pairs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if "\t" in line and not line.startswith("#"):
            heard, word = line.split("\t", 1)
            pairs.append((heard.strip(), word.strip()))
    return pairs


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
    def __init__(self, settings: Settings, reminders: Reminders, kb=None, on_contacts_changed=None, on_words_changed=None):
        self.settings = settings
        self.reminders = reminders
        self.kb = kb
        self.contacts = Contacts(settings.contacts_file)
        self.on_contacts_changed = on_contacts_changed or (lambda: None)
        self.on_words_changed = on_words_changed or (lambda: None)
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

    # chỉ dùng cho lệnh xử lý trực tiếp, không đưa cho LLM
    INTERNAL = {
        "open_target", "play_youtube", "search_site", "open_chat", "save_contact", "delete_contact", "list_contacts",
        "compose_message", "media", "volume", "screenshot", "lock_screen", "power", "cancel_power", "learn_word",
        "schedule_action",
    }

    # --- điều khiển máy & nhạc/video
    def _t_media(self, action: str) -> ToolResult:
        from . import system

        if action == "next":
            system.media("next")
            return ToolResult("Đã chuyển bài tiếp theo.", "⏭️", "Bài tiếp theo", reply="Chuyển bài tiếp theo.")
        if action == "prev":
            system.media("prev")
            return ToolResult("Đã quay lại bài trước.", "⏮️", "Bài trước", reply="Quay lại bài trước.")
        system.media("play_pause")  # phím Play/Pause: bật/tắt luân phiên
        if action == "pause":
            return ToolResult("Đã tạm dừng nhạc/video.", "⏸️", "Tạm dừng nhạc/video", reply="Đã dừng.")
        return ToolResult("Đã phát tiếp nhạc/video.", "▶️", "Phát tiếp nhạc/video", reply="Phát tiếp nhé.")

    def _t_volume(self, mode: str, percent: int = 10) -> ToolResult:
        from . import system

        if mode == "mute":
            system.volume_mute_toggle()
            return ToolResult("Đã bật/tắt tiếng loa.", "🔇", "Bật/tắt tiếng", reply="Xong.")
        if mode == "set":
            system.volume_set(int(percent))
            return ToolResult(f"Đã chỉnh âm lượng về {percent}%.", "🔊", f"Âm lượng {percent}%",
                              reply=f"Âm lượng {percent} phần trăm.")
        system.volume_change(int(percent))
        word = "tăng" if percent > 0 else "giảm"
        return ToolResult(f"Đã {word} âm lượng {abs(percent)}%.", "🔊" if percent > 0 else "🔉",
                          f"{word.capitalize()} âm lượng {abs(percent)}%", reply=f"Đã {word} âm lượng.")

    def _t_screenshot(self) -> ToolResult:
        from . import system

        path = system.screenshot()
        return ToolResult(f"Đã chụp màn hình, lưu ở {path}.", "📸", f"Đã chụp màn hình: {path.name}",
                          reply="Đã chụp màn hình, ảnh nằm trong thư mục Ảnh, mục Screenshots.")

    def _t_lock_screen(self) -> ToolResult:
        from . import system

        system.lock()
        return ToolResult("Đã khóa máy.", "🔒", "Đã khóa máy", reply="Đã khóa máy.")

    def _t_power(self, action: str, minutes: float | None = None) -> ToolResult:
        from . import system

        seconds = 60 if minutes is None else int(minutes * 60)  # luôn chừa thời gian để kịp hủy
        system.schedule_power(action, seconds)
        what = "tắt máy" if action == "shutdown" else "khởi động lại"
        when = fmt_duration(seconds / 60) + " nữa"
        return ToolResult(f"Máy sẽ {what} sau {when}.", "⏻", f"Hẹn {what} sau {when}",
                          reply=f"Máy sẽ {what} sau {when}. Nói hủy tắt máy nếu bạn đổi ý.")

    def _t_cancel_power(self) -> ToolResult:
        from . import system

        if system.cancel_power():
            return ToolResult("Đã hủy lệnh tắt máy.", "✅", "Đã hủy tắt máy", reply="Đã hủy, máy sẽ không tắt nữa.")
        return ToolResult("Không có lệnh tắt máy nào đang chờ.", "ℹ️", "Không có lệnh tắt máy",
                          reply="Không có lệnh tắt máy nào đang chờ cả.")

    # --- soạn tin nhắn hộ
    def _split_recipient(self, text: str) -> tuple[str, str]:
        """'Minh Thư là tối nay 8 giờ họp' -> ('Minh Thư', 'tối nay 8 giờ họp'). Không có dấu tách thì dò theo danh bạ."""
        if m := MESSAGE_SEP_RE.match(text):
            return clean_name(m.group("name")), m.group("msg").strip()
        words = text.split()
        for k in range(min(5, len(words)), 0, -1):
            candidate = " ".join(words[:k])
            found = self.contacts.find(candidate)
            if found and difflib.SequenceMatcher(None, _fold(found[0]), _fold(candidate)).ratio() >= 0.8:
                return candidate, " ".join(words[k:]).strip(" ,:.")
        return clean_name(text), ""

    def _t_compose_message(self, text: str) -> ToolResult:
        name, message = self._split_recipient(text)
        if all(w.lower() in FILLER_WORDS | {"nhé", "nha", "nhá", "đi", "với", "giùm", "dùm"} for w in message.split()):
            message = ""  # "nhắn tin cho Minh Thư nhé": không có nội dung, chỉ mở chat
        if not message:
            return self._t_open_chat(name)
        from . import system

        system.write_clipboard(message)
        found = self.contacts.find(name)
        if found is None:
            result = self._t_open_chat(name)
            hint = f"Mình đã copy sẵn tin nhắn. {result.reply}"
            return ToolResult(hint, "💬", result.summary, reply=hint, ok=False)
        contact, url = found
        webbrowser.open(url) if url.startswith("http") else os.startfile(url)
        if self.settings.auto_paste_message:
            # đợi trang chat mở xong rồi dán (Ctrl+V) vào ô soạn tin; KHÔNG tự gửi, người dùng tự bấm Enter
            threading.Timer(self.settings.paste_delay_s, system.paste).start()
        return ToolResult(f"Đã mở chat với {contact} và dán sẵn tin nhắn: {message}", "✉️",
                          f"Soạn tin cho {contact}: {message}",
                          reply=f"Mình mở chat với {contact} và dán sẵn tin nhắn rồi, bạn xem lại rồi bấm Enter để gửi nhé.")

    # --- danh bạ chat
    def _t_open_chat(self, name: str) -> ToolResult:
        found = self.contacts.find(name)
        if found is None:
            webbrowser.open("https://www.facebook.com/messages/")
            hint = (f"Mình chưa có link chat với {name}. Mình mở Messenger rồi đó: bạn vào cuộc trò chuyện, "
                    f"copy link trên thanh địa chỉ rồi nói 'lưu liên hệ {name}', lần sau mình mở thẳng được.")
            return ToolResult(hint, "💬", f"Chưa có {name} trong danh bạ, đã mở Messenger", reply=hint, ok=False)
        contact, url = found
        if url.startswith("http"):
            webbrowser.open(url)
        else:
            os.startfile(url)
        return ToolResult(f"Đã mở chat với {contact}.", "💬", f"Mở chat với {contact}", reply=f"Đã mở chat với {contact}.")

    def _t_save_contact(self, name: str, url: str = "") -> ToolResult:
        url = url or read_clipboard()
        if not re.match(r"^(?:https?://|tel:|zalo://|msteams:)\S+$", url):
            hint = (f"Bạn mở cuộc trò chuyện với {name}, bấm vào thanh địa chỉ, copy link (Ctrl+C), "
                    f"rồi nói lại 'lưu liên hệ {name}' nhé.")
            return ToolResult(hint, "⚠️", "Chưa có link để lưu", reply=hint, ok=False)
        name = " ".join(w[:1].upper() + w[1:] for w in name.split())
        self.contacts.add(name, url)
        self.on_contacts_changed()
        return ToolResult(f"Đã lưu liên hệ {name}: {url}", "📇", f"Đã lưu {name} vào danh bạ",
                          reply=f"Đã lưu {name}. Lần sau bạn chỉ cần nói mở chat với {name}.")

    def _t_learn_word(self, heard: str, word: str) -> ToolResult:
        path = self.settings.learned_words_file
        pairs = [(h, w) for h, w in load_learned_words(path) if h.lower() != heard.lower()]
        pairs.append((heard, word))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "# Từ bạn dạy Sidekick: <cách máy nghe nhầm><TAB><từ đúng>\n" + "".join(f"{h}\t{w}\n" for h, w in pairs),
            encoding="utf-8",
        )
        self.on_words_changed()
        return ToolResult(f"Đã học: {heard} -> {word}", "🧠", f'Đã học: "{heard}" → "{word}"',
                          reply=f"Nhớ rồi, lần sau nghe thấy {heard} mình sẽ hiểu là {word}.")

    def _t_delete_contact(self, name: str) -> ToolResult:
        removed = self.contacts.remove(name)
        if not removed:
            return ToolResult(f"Không có {name} trong danh bạ.", "⚠️", f"Không có {name} trong danh bạ",
                              reply=f"Danh bạ không có {name}.", ok=False)
        self.on_contacts_changed()
        return ToolResult(f"Đã xóa {removed} khỏi danh bạ.", "🗑️", f"Đã xóa {removed}", reply=f"Đã xóa {removed} khỏi danh bạ.")

    def _t_list_contacts(self) -> ToolResult:
        names = self.contacts.names()
        text = ("Danh bạ có: " + ", ".join(names) + ".") if names else "Danh bạ đang trống."
        return ToolResult(text, "📇", f"Danh bạ: {len(names)} người", reply=text)

    def _t_search_site(self, site: str, query: str) -> ToolResult:
        url = SEARCH_URLS[site].format(urllib.parse.quote(query))
        webbrowser.open(url)
        name = SITE_NAMES.get(site, site.title())
        return ToolResult(f"Đã mở kết quả tìm '{query}' trên {name} ({url})", "🔎", f"Tìm trên {name}: {query}",
                          reply=f"Đây là kết quả tìm {query} trên {name}.")

    def _t_play_youtube(self, query: str) -> ToolResult:
        """Tìm trên YouTube và mở luôn video đầu tiên (tự phát); không lấy được thì mở trang kết quả tìm kiếm."""
        search_url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
        url, title = search_url, query
        if self.settings.allow_internet:
            try:
                html = _http_get(search_url, timeout=6).decode("utf-8", "ignore")
                if m := re.search(r'"videoId":"([\w-]{11})"', html):
                    url = f"https://www.youtube.com/watch?v={m.group(1)}"
                    if t := re.search(r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)+)"', html):
                        title = json.loads(f'"{t.group(1)}"')
            except Exception:
                pass
        webbrowser.open(url)
        return ToolResult(f"Đã mở trên YouTube: {title} ({url})", "▶️", f"Đang phát: {title}",
                          reply=f"Đang mở {title} trên YouTube.")

    def run(self, name: str, args: dict) -> ToolResult:
        fn = getattr(self, f"_t_{name}", None)
        if fn is None or name not in {t["function"]["name"] for t in self.schemas} | self.INTERNAL:
            return ToolResult(f"Không có công cụ {name}.", "⚠️", f"Không có công cụ {name}", ok=False)
        try:
            return fn(**{k: v for k, v in args.items() if v not in (None, "")})
        except Exception as e:  # trả lỗi cho LLM để nó giải thích với người dùng
            return ToolResult(f"Lỗi khi chạy {name}: {e}", "⚠️", f"Không làm được: {e}",
                              reply=f"Xin lỗi, mình không làm được: {e}", ok=False)

    # --- nhắc việc
    def _t_set_reminder(self, message: str, in_minutes: float | None = None, at_time: str | None = None) -> ToolResult:
        due = parse_due(in_minutes, at_time)
        self.reminders.add(message, due)
        when = fmt_due(due)
        spoken = fmt_spoken(due)
        if in_minutes is not None:
            reply = f"Được, {fmt_duration(float(in_minutes))} nữa, tức {spoken}, mình sẽ nhắc bạn: {message}."
        else:
            reply = f"Được, {spoken} mình sẽ nhắc bạn: {message}."
        return ToolResult(f"Đã đặt nhắc lúc {when} ({spoken}): {message}", "⏰", f"Sẽ nhắc lúc {when}: {message}", reply)

    def _t_schedule_action(self, command: str, at_time: str) -> ToolResult:
        routed = route_intent(command, self.settings.allow_internet)
        if routed is None or routed[0] not in SCHEDULABLE:
            return ToolResult(f"Không hẹn giờ được lệnh '{command}'.", "⚠️", "Không hẹn giờ được lệnh này",
                              reply="Việc này mình chưa hẹn giờ làm tự động được.", ok=False)
        due = parse_due(None, at_time)
        what = describe_action(*routed, command)
        self.reminders.add(what[:1].upper() + what[1:], due, action=command)
        spoken = fmt_spoken(due)
        return ToolResult(f"Đã hẹn lúc {fmt_due(due)} sẽ {what}.", "🗓️", f"Hẹn {fmt_due(due)}: {what}",
                          reply=f"Được, {spoken} mình sẽ {what}.")

    def run_scheduled(self, item: dict) -> ToolResult:
        """Tới giờ của một lệnh đã hẹn: chạy lệnh đó."""
        routed = route_intent(item["action"], self.settings.allow_internet)
        if routed is None or routed[0] not in SCHEDULABLE:
            return ToolResult(f"Không chạy được lệnh đã hẹn: {item['action']}", "⚠️", "Không chạy được lệnh đã hẹn", ok=False)
        return self.run(*routed)

    # --- mở (lệnh trực tiếp)
    def _t_open_target(self, target: str) -> ToolResult:
        found = resolve_target(target)
        if found is None:
            return ToolResult(f"Không tìm thấy '{target}'.", "⚠️", f"Không tìm thấy {target}",
                              reply=f"Mình không tìm thấy {target} trên máy.", ok=False)
        kind, label, dest = found
        if kind == "site":
            webbrowser.open(dest)
            return ToolResult(f"Đã mở {dest}.", "🌐", f"Đã mở {label}", reply=f"Đã mở {label}.")
        os.startfile(dest)
        icon = "📂" if kind == "folder" else "🚀"
        what = f"thư mục {label}" if kind == "folder" else label
        return ToolResult(f"Đã mở {what}.", icon, f"Đã mở {what}", reply=f"Đã mở {what}.")

    def _t_list_reminders(self) -> ToolResult:
        items = self.reminders.pending()
        if not items:
            return ToolResult("Không có lời nhắc nào đang chờ.", "🗓️", "Lịch hẹn đang trống",
                              reply="Lịch của bạn đang trống, chưa có việc nào được hẹn.")
        lines = [f"{fmt_due(datetime.fromisoformat(r['due']))}: {r['message']}" for r in items]
        spoken = "; ".join(f"{fmt_spoken(datetime.fromisoformat(r['due']))} {r['message'][:1].lower() + r['message'][1:]}"
                           for r in items[:5])
        more = f", và {len(items) - 5} việc nữa" if len(items) > 5 else ""
        return ToolResult("Các lời nhắc đang chờ: " + "; ".join(lines), "🗓️", f"{len(items)} việc trong lịch hẹn",
                          reply=f"Bạn có {len(items)} việc trong lịch: {spoken}{more}. Bấm nút lịch ở trên để xem hoặc xóa.")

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
        os.startfile(found.target)
        return ToolResult(f"Đã mở {found.name}.", "🚀", f"Đã mở {found.name}")

    def _t_open_website(self, site: str) -> ToolResult:
        # Mô hình hay tự bịa link video (từng mở nhầm video Rick Astley thay vì video người dùng muốn): không mở.
        if re.search(r"youtube\.com/(?:watch|shorts/)|youtu\.be/", site, re.IGNORECASE):
            hint = 'Mình không chắc link video đó. Bạn nói "lên YouTube mở <tên video>" để mình tìm đúng video nhé.'
            return ToolResult("Không mở link video tự đoán. " + hint, "⚠️", "Không mở link video đoán bừa", reply=hint, ok=False)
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
        return ToolResult(f"Đã lưu ghi chú: {content}", "📝", "Đã lưu ghi chú", reply="Đã ghi lại rồi nhé.")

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
