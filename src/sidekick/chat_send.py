"""Dán và gửi tin nhắn vào ô soạn tin của một app chat (Messenger web, Zalo, Telegram, Discord, Teams...).

Dùng UI Automation của Windows để TÌM đúng ô soạn tin, đặt con trỏ vào đó, dán, rồi ĐỌC LẠI nội dung ô. Chỉ bấm Enter khi
ô chứa đúng tin nhắn, cửa sổ vẫn đang ở trên cùng và con trỏ vẫn nằm trong ô đó. Có gì không khớp thì dừng ở bước dán
sẵn, để người dùng tự kiểm tra; không bao giờ gửi "nhắm mắt".

Hai cách tới được cuộc trò chuyện:
- deliver(): đã mở thẳng bằng link trong danh bạ (vd facebook.com/messages/t/...), chỉ việc chờ trang chat hiện ra.
- deliver_in_app(): app không có link riêng cho từng người (Zalo, Telegram, Discord...): tìm tên người trong ô tìm kiếm
  của app, chọn đúng kết quả, kiểm tra tên trên đầu khung chat rồi mới dán.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

BROWSER_CLASSES = {"Chrome_WidgetWin_1", "MozillaWindowClass"}  # Chrome, Edge, Cốc Cốc, Brave, Opera; Firefox
# Tên (aria-label / placeholder) của ô soạn tin trên các app chat phổ biến
COMPOSER_NAME_RE = re.compile(
    r"^(?:tin nhắn|nhắn tin|soạn tin|nhập tin nhắn|nhập @|aa$|message|type a message|write a message|send a message"
    r"|gửi tin nhắn|viết tin nhắn)",
    re.IGNORECASE,
)
SEARCH_NAME_RE = re.compile(r"tìm|search|quick ?switch", re.IGNORECASE)
SITE_TITLE_RE = re.compile(r"messenger|facebook|zalo|teams|whatsapp|telegram|discord", re.IGNORECASE)
# Phím tắt mở ô tìm kiếm khi app không để sẵn ô tìm kiếm trên màn hình (Discord/Slack: Ctrl+K; Teams: Ctrl+E)
SEARCH_SHORTCUTS = ("k", "e", "f")


@dataclass
class Outcome:
    status: str  # "sent" | "opened" (đã mở đúng chat) | "pasted" (dán xong, người dùng tự gửi) | "cancelled" | "failed"
    detail: str = ""


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("​", "").replace("﻿", "")
    return re.sub(r"\s+", " ", text).strip()


def fold(text: str) -> str:
    """So tên không phân biệt hoa thường / dấu: 'Minh Thư' == 'minh thu'."""
    text = unicodedata.normalize("NFD", _norm(text).lower()).replace("đ", "d")
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


VALUE_PATTERN_ID = 10002  # UIA_ValuePatternId: đọc được cả ô soạn tin không khai báo là ô nhập (Zalo: khung richInput)
# Mã (AutomationId) hay gặp của ô soạn tin không phải ô nhập chuẩn
COMPOSER_ID_RE = re.compile(r"richinput|composer|message.?(?:input|box|editor)|chat.?input|editor", re.IGNORECASE)


def _read(ctrl, keep: str = "") -> str | None:
    """Nội dung đang có trong ô nhập; None nếu app không cho đọc.

    Ô trống mà app trả về chữ mờ gợi ý ("Nhập @, tin nhắn tới Bin", "Aa") thì coi là rỗng (trừ khi đó đúng là `keep`)."""
    for get in (lambda: ctrl.GetValuePattern().Value, lambda: ctrl.GetPattern(VALUE_PATTERN_ID).Value,
                lambda: ctrl.GetTextPattern().DocumentRange.GetText(-1)):
        try:
            value = get()
        except Exception:
            continue
        if value is not None:
            if COMPOSER_NAME_RE.match(_norm(value)) and _norm(value) != _norm(keep):
                return ""
            return value
    return None


def _browser_window(auto, prefer_title: bool):
    """Cửa sổ trình duyệt trên cùng (ưu tiên cửa sổ đang mở trang chat)."""
    wins = [w for w in auto.GetRootControl().GetChildren()
            if w.ClassName in BROWSER_CLASSES and w.Name and _is_browser(w)]  # không nhầm với app Zalo, Discord...
    if prefer_title:
        wins = [w for w in wins if SITE_TITLE_RE.search(w.Name)] or wins
    return wins[0] if wins else None  # GetChildren trả theo thứ tự chồng lớp: phần tử đầu ở trên cùng


BROWSER_TITLE_RE = re.compile(r"(?:google chrome|microsoft\W*edge|cốc cốc|brave|opera|firefox|vivaldi)\s*$", re.IGNORECASE)


def _is_browser(win) -> bool:
    """Cửa sổ trình duyệt thật (app Electron như Zalo, Discord cũng dùng lớp cửa sổ của Chrome nhưng không phải)."""
    return win.ClassName == "MozillaWindowClass" or bool(BROWSER_TITLE_RE.search(win.Name or ""))


def find_app_window(auto, title_re: re.Pattern):
    """Cửa sổ của app (theo tiêu đề), cửa sổ nằm trên cùng trước; app trên máy được ưu tiên hơn tab trình duyệt."""
    wins = [w for w in auto.GetRootControl().GetChildren() if w.Name and title_re.search(w.Name)]
    apps = [w for w in wins if not _is_browser(w)]
    return (apps or wins or [None])[0]


def _client():
    from uiautomation.uiautomation import _AutomationClient

    return _AutomationClient.instance()


def _all(auto, root, control_type=None) -> list:
    """Mọi phần tử con cháu đang hiện trên màn hình (gọi thẳng FindAll của Windows cho nhanh)."""
    client = _client()
    cond = (client.IUIAutomation.CreatePropertyCondition(auto.PropertyId.ControlTypeProperty, control_type)
            if control_type is not None else client.IUIAutomation.CreateTrueCondition())
    found = root.Element.FindAll(client.UIAutomationCore.TreeScope_Descendants, cond)
    out = []
    for i in range(found.Length):
        c = auto.Control.CreateControlFromElement(found.GetElement(i))
        try:
            if c and not c.IsOffscreen:
                out.append(c)
        except Exception:
            continue
    return out


def _is_search(ctrl) -> bool:
    try:
        return bool(SEARCH_NAME_RE.search(f"{ctrl.Name} {ctrl.AutomationId} {ctrl.HelpText}"))
    except Exception:
        return False


def _content(auto, win):
    """Phần nội dung của cửa sổ: với trình duyệt là trang web (bỏ thanh địa chỉ, gợi ý tìm kiếm của trình duyệt)."""
    if win.ClassName not in BROWSER_CLASSES:
        return win
    docs = _all(auto, win, auto.ControlType.DocumentControl)
    return docs[0] if docs else None


def _find_composer(auto, win, exclude=None):
    """Ô soạn tin: ô nhập có tên kiểu 'Tin nhắn'/'Aa'; không thì ô nhập DUY NHẤT không phải ô tìm kiếm."""
    root = _content(auto, win)
    if root is None:
        return None
    edits = [e for e in _all(auto, root, auto.ControlType.EditControl) if e.IsEnabled and not _same(e, exclude)]
    named = [e for e in edits if COMPOSER_NAME_RE.search(e.Name or "")]
    if named:
        return named[-1]
    # Ô soạn tin là một khung soạn thảo (contenteditable) mang mã quen, vd Zalo: richInput
    boxes = [c for c in _all(auto, root) if c.ControlTypeName != "EditControl" and not _same(c, exclude)
             and COMPOSER_ID_RE.search(c.AutomationId or "") and c.IsKeyboardFocusable and not _is_search(c)]
    if boxes:
        return boxes[-1]
    rest = [e for e in edits if not _is_search(e)]
    return rest[-1] if len(rest) == 1 else None  # không chắc thì thôi, không đoán


def _same(a, b) -> bool:
    try:
        return a is not None and b is not None and a.GetRuntimeId() == b.GetRuntimeId()
    except Exception:
        return False


def _activate(ctrl) -> bool:
    """Bấm vào một kết quả tìm kiếm: dùng Invoke/Select của chính nó hoặc cha nó, không được thì click chuột."""
    node = ctrl
    for _ in range(4):
        for action in (lambda c: c.GetInvokePattern().Invoke(), lambda c: c.GetSelectionItemPattern().Select(),
                       lambda c: c.GetLegacyIAccessiblePattern().DoDefaultAction()):
            try:
                action(node)
                return True
            except Exception:
                continue
        try:
            node = node.GetParentControl()
        except Exception:
            break
        if node is None:
            break
    try:
        ctrl.Click(simulateMove=False)
        return True
    except Exception:
        return False


def bring_to_front(auto, win) -> bool:
    """Đưa cửa sổ lên trên cùng. Windows chặn app chạy nền tự giành cửa sổ, nên nếu cách thường không được thì tạm
    "gắn" luồng của mình vào luồng của cửa sổ đang dùng (AttachThreadInput) rồi chuyển, không cần bấm phím giả."""
    hwnd = win.NativeWindowHandle
    try:
        win.SetActive()
    except Exception:
        pass
    if auto.GetForegroundWindow() == hwnd:
        return True
    try:
        import ctypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        fg_thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
        me = kernel32.GetCurrentThreadId()
        attached = fg_thread != me and user32.AttachThreadInput(fg_thread, me, True)
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(fg_thread, me, False)
    except Exception:
        return False
    time.sleep(0.2)
    return auto.GetForegroundWindow() == hwnd


def _rect(ctrl):
    r = ctrl.BoundingRectangle
    return r.left, r.top, r.right, r.bottom


ALIAS_LABEL_RE = re.compile(r"^(?:tên cũ|biệt danh|tên gợi nhớ|old name|nickname)\s*:\s*", re.IGNORECASE)


def _named(auto, win, name: str, exclude=None) -> tuple[list, list]:  # [(phần tử, tên hiển thị)]
    """Các phần tử mang đúng tên người (khớp hẳn) và các phần tử chỉ khớp một phần.

    Khớp một phần: tên bắt đầu bằng tên đã nói ("Lan" -> "Lan Anh"), hoặc khớp theo tên cũ / biệt danh. Ô tìm kiếm của
    nhiều app tô đậm chữ khớp nên cắt tên thành nhiều mảnh ("Thu", " ", "Hà"): ghép các mảnh chữ cùng một cha lại."""
    want = fold(name)
    exact, prefix = [], []
    root = _content(auto, win)
    labels: list[tuple[object, str]] = []
    groups: dict = {}
    for c in _all(auto, root) if root is not None else []:
        if _same(c, exclude) or c.ControlTypeName == "EditControl":
            continue
        try:
            label = c.Name or ""
        except Exception:
            continue
        labels.append((c, label))
        if c.ControlTypeName == "TextControl":
            try:
                parent = c.GetParentControl()
                key = tuple(parent.GetRuntimeId())
            except Exception:
                continue
            groups.setdefault(key, [parent, c, []])[2].append(label)
    for parent, first, parts in groups.values():
        if len(parts) > 1:
            labels.append((first, "".join(parts)))
    for c, label in labels:
        alias = ALIAS_LABEL_RE.match(_norm(label))
        text = fold(ALIAS_LABEL_RE.sub("", _norm(label)))
        if not text or len(text) > 80:
            continue
        shown = _norm(ALIAS_LABEL_RE.sub("", _norm(label)))
        if text == want and not alias:
            exact.append((c, shown))
        elif text == want or text.startswith(want + " "):
            prefix.append((c, shown))
    return exact, prefix


def _is_header(ctrl, composer) -> bool:
    """Tên người nằm phía trên ô soạn tin, cùng cột với nó: đó là tên trên đầu khung chat (không phải danh sách bên trái)."""
    try:
        left, top, right, _ = _rect(ctrl)
        c_left, c_top, c_right, _ = _rect(composer)
    except Exception:
        return False
    return top < c_top and left >= c_left - 80 and left < c_right


def _paste_and_send(auto, win, composer, message: str, *, send, countdown_s, cancelled, hold, paste,
                    press_enter, refind) -> Outcome:
    """Đặt con trỏ vào ô soạn tin, dán, kiểm tra, đếm ngược rồi bấm Enter (nếu send)."""
    want = _norm(message)

    def read() -> str | None:
        """Đọc ô soạn tin; app vừa vẽ lại ô (đổi cuộc trò chuyện, vừa gửi xong) thì tìm lại ô mới rồi đọc."""
        nonlocal composer
        value = _read(composer, keep=message)
        if value is None and (fresh := refind()) is not None:
            composer = fresh
            value = _read(composer, keep=message)
        return value

    time.sleep(0.3)
    before = read()
    if before and _norm(before) and _norm(before) != want:
        return Outcome("failed", "ô soạn tin đang có sẵn chữ khác, mình không đụng vào")
    bring_to_front(auto, win)
    try:
        composer.SetFocus()
    except Exception:
        pass
    time.sleep(0.3)
    hwnd = win.NativeWindowHandle
    if auto.GetForegroundWindow() != hwnd or not _same(auto.GetFocusedControl(), composer):
        return Outcome("failed", "không đưa được con trỏ vào ô soạn tin")
    if not (before and _norm(before) == want):  # tin đã nằm sẵn trong ô (lần trước dán rồi) thì không dán thêm
        paste()
    value = None
    for _ in range(10):
        time.sleep(0.2)
        value = read()
        if value is not None and _norm(value) == want:
            break
    if value is None:
        return Outcome("pasted", "không đọc lại được ô soạn tin để kiểm tra")
    if _norm(value) != want:
        return Outcome("pasted", "nội dung trong ô không khớp tin nhắn")
    if not send:
        return Outcome("pasted")

    # Đếm ngược, cho người dùng kịp hủy
    left = countdown_s
    while left > 0:
        if cancelled():
            return Outcome("cancelled")
        time.sleep(0.1)
        if not hold():
            left -= 0.1
    if cancelled():
        return Outcome("cancelled")

    # Kiểm tra lần cuối rồi mới gửi: vẫn đúng cửa sổ, đúng ô, đúng nội dung
    value = read()
    if auto.GetForegroundWindow() != hwnd or not _same(auto.GetFocusedControl(), composer):
        return Outcome("pasted", "bạn đang dùng cửa sổ khác nên mình không bấm gửi")
    if value is None or _norm(value) != want:
        return Outcome("pasted", "nội dung trong ô đã thay đổi nên mình không bấm gửi")
    press_enter()
    for _ in range(15):
        time.sleep(0.2)
        value = _read(composer)
        if value is None:  # app vẽ lại ô soạn tin sau khi gửi: tìm lại ô mới
            composer = refind() or composer
            continue
        if not _norm(value):
            return Outcome("sent")
    return Outcome("pasted", "đã bấm gửi nhưng ô soạn tin vẫn còn chữ, bạn xem lại giúp mình")


def deliver(
    message: str,
    *,
    send: bool,
    countdown_s: float,
    timeout_s: float,
    cancelled: Callable[[], bool],
    hold: Callable[[], bool] = lambda: False,
    paste: Callable[[], None],
    press_enter: Callable[[], None],
) -> Outcome:
    """Trang chat đã được mở bằng link: chờ nó hiện ô soạn tin, dán `message` (đã nằm sẵn trong clipboard), gửi nếu send.

    countdown_s: thời gian chờ trước khi gửi để người dùng kịp hủy; không đếm lúc hold() đúng (Sidekick đang nói,
    người dùng đang nói), để câu "nói hủy nếu đổi ý" đọc xong rồi mới bắt đầu đếm.
    """
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        deadline = time.monotonic() + timeout_s
        win = composer = None
        while time.monotonic() < deadline:
            if cancelled():
                return Outcome("cancelled")
            win = _browser_window(auto, prefer_title=True)
            if win is not None:
                composer = _find_composer(auto, win)
                if composer is not None:
                    break
            time.sleep(0.5)
        if composer is None:
            return Outcome("failed", "không tìm thấy ô soạn tin")
        time.sleep(0.4)  # trang vừa hiện ô soạn tin, đợi nó ổn định
        return _paste_and_send(auto, win, composer, message, send=send, countdown_s=countdown_s,
                               cancelled=cancelled, hold=hold, paste=paste, press_enter=press_enter,
                               refind=lambda: _find_composer(auto, win))


def deliver_in_app(
    name: str,
    message: str,
    *,
    title_re: re.Pattern,
    send: bool,
    countdown_s: float,
    timeout_s: float,
    cancelled: Callable[[], bool],
    hold: Callable[[], bool] = lambda: False,
    set_clipboard: Callable[[str], None],
    paste: Callable[[], None],
    press_enter: Callable[[], None],
    hotkey: Callable[[str], None],
) -> Outcome:
    """App đã được mở (cửa sổ có tiêu đề khớp title_re): tìm `name`, mở đúng cuộc trò chuyện, rồi dán/gửi `message`.

    message rỗng: chỉ mở cuộc trò chuyện. hotkey("k") = bấm Ctrl+K (mở ô tìm kiếm ở app không hiện sẵn ô đó).
    """
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        # 1) Chờ cửa sổ app hiện ra rồi đưa nó lên trên cùng
        deadline = time.monotonic() + timeout_s
        win = None
        while time.monotonic() < deadline and win is None:
            if cancelled():
                return Outcome("cancelled")
            win = find_app_window(auto, title_re)
            if win is None:
                time.sleep(0.5)
        if win is None:
            return Outcome("failed", "app chưa mở lên được")
        time.sleep(0.5)
        if not bring_to_front(auto, win):
            return Outcome("failed", "không đưa được cửa sổ app lên trên")

        # 2) Ô tìm kiếm: có sẵn trên màn hình thì dùng, không thì thử phím tắt Ctrl+K / Ctrl+E / Ctrl+F
        search = None
        while time.monotonic() < deadline and search is None:
            root = _content(auto, win)  # trong trình duyệt: ô tìm kiếm của trang, không phải thanh địa chỉ
            if root is not None:
                search = next((e for e in _all(auto, root, auto.ControlType.EditControl) if _is_search(e)), None)
            if search is None:
                time.sleep(0.5)
        if search is None and not _is_browser(win):  # trong trình duyệt, Ctrl+K/E/F là phím của trình duyệt
            for key in SEARCH_SHORTCUTS:
                hotkey(key)
                time.sleep(0.6)
                focused = auto.GetFocusedControl()
                if focused is not None and focused.ControlTypeName == "EditControl":
                    search = focused
                    break
        if search is None:
            return Outcome("failed", "không tìm thấy ô tìm kiếm trong app")

        # 3) Gõ tên người vào ô tìm kiếm (thử đặt giá trị trực tiếp, không được thì dán)
        try:
            search.SetFocus()
        except Exception:
            pass
        typed = False
        try:
            search.GetValuePattern().SetValue(name)
            typed = fold(_read(search) or "") == fold(name)
        except Exception:
            pass
        if not typed:
            set_clipboard(name)
            hotkey("a")
            paste()
            time.sleep(0.3)
            typed = fold(_read(search) or "") == fold(name)
        set_clipboard(message or "")  # trả lại tin nhắn vào clipboard (bước dán sau cần nó)
        if not typed:
            return Outcome("failed", "không gõ được tên vào ô tìm kiếm")

        # 4) Chờ kết quả: chỉ chọn khi có đúng một người khớp tên
        target, partial = None, False
        for _ in range(12):
            if cancelled():
                return Outcome("cancelled")
            time.sleep(0.4)
            exact, prefix = _named(auto, win, name, exclude=search)
            labels = {shown for _, shown in prefix}
            if exact:
                target, chosen = exact[0]
                break
            if len(labels) == 1:
                (target, chosen), partial = prefix[0], True  # chỉ khớp một phần tên: mở chat nhưng không tự gửi
                break
            if len(labels) > 1:
                return Outcome("failed", f"có nhiều người tên gần giống ({', '.join(sorted(labels)[:3])}), "
                                         "bạn chọn giúp mình")
        if target is None:
            return Outcome("failed", f"không thấy ai tên {name} trong kết quả tìm kiếm")
        if not _activate(target):
            return Outcome("failed", "không bấm được vào kết quả tìm kiếm")

        # 5) Kiểm tra đã vào đúng cuộc trò chuyện: có ô soạn tin, và tên người nằm trên đầu khung chat
        composer = verified = None
        until = time.monotonic() + 8
        while time.monotonic() < until:
            if cancelled():
                return Outcome("cancelled")
            time.sleep(0.4)
            composer = _find_composer(auto, win, exclude=search)
            if composer is None:
                continue
            exact, _ = _named(auto, win, chosen, exclude=search)
            verified = next((c for c, _ in exact if _is_header(c, composer)), None)
            if verified is not None:
                break
        if composer is None:
            return Outcome("failed", f"đã chọn {chosen} nhưng không thấy ô soạn tin")
        if not message:
            return Outcome("opened", chosen)
        if verified is None or partial:
            send = False  # không chắc đúng người: chỉ dán sẵn, để người dùng nhìn rồi tự gửi
        out = _paste_and_send(auto, win, composer, message, send=send, countdown_s=countdown_s, cancelled=cancelled,
                              hold=hold, paste=paste, press_enter=press_enter,
                              refind=lambda: _find_composer(auto, win, exclude=search))
        if out.status == "pasted" and not out.detail:
            if partial:
                out.detail = f"mình chỉ tìm thấy {chosen}, không đúng hẳn tên {name}"
            elif verified is None:
                out.detail = f"mình không chắc khung chat đang mở đúng là {chosen}"
        return out
