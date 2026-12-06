from pathlib import Path

from sidekick.llm import pop_sentences
from sidekick.tts import Lexicon

LEXICON = Path(__file__).resolve().parents[1] / "data" / "pronunciation.tsv"


def test_pop_sentences_keeps_dotted_names_and_rest():
    sentences, rest = pop_sentences("Trang Zing.vn có nhiều tin giải trí mới. Nó cập nhật liên tục và đang")
    assert sentences == ["Trang Zing.vn có nhiều tin giải trí mới."]
    assert rest == "Nó cập nhật liên tục và đang"


def test_pop_sentences_merges_short_fragments():
    sentences, _ = pop_sentences("Ví dụ: YouTube giúp xem video miễn phí. ")
    assert sentences == ["Ví dụ: YouTube giúp xem video miễn phí."]


def test_lexicon_terms_and_acronyms():
    lex = Lexicon(LEXICON)
    out = lex.apply("**Mở YouTube** rồi nhắn Messenger, xem MV của AI.")
    assert "diu túp" in out
    assert "mét xen giơ" in out
    assert "em vi" in out  # viết tắt tự đánh vần
    assert "ây ai" in out
    assert "*" not in out


def test_small_talk_detection():
    from sidekick.llm import SMALL_TALK

    def is_small_talk(q: str) -> bool:
        q = q.strip(" ,.!?")
        m = SMALL_TALK.match(q)
        return m is not None and len(q[m.end() :].split()) <= 2

    assert is_small_talk("Hello.")
    assert is_small_talk("Xin chào Sidekick")
    assert is_small_talk("cảm ơn nhé")
    assert not is_small_talk("Xin chào, cho mình hỏi Docker là gì?")
    assert not is_small_talk("HTTP là gì")


def test_clean_transcript_removes_whisper_junk():
    from sidekick.stt import clean_transcript

    assert clean_transcript("cho mình hỏi Kubernetes là gì vậy. a.c. a.c. a.c. a") == "Cho mình hỏi Kubernetes là gì vậy."
    assert clean_transcript("H hôm nay trời mưa to quá.") == "Hôm nay trời mưa to quá."
    assert clean_transcript("bạn có thể nhắc mình được không..........") == "Bạn có thể nhắc mình được không."
    assert clean_transcript("Chi tiết hơn đi.") == "Chi tiết hơn đi."
    assert clean_transcript("Docker là gì. Ok") == "Docker là gì. Ok"  # "Ok" có chữ hoa đầu nhưng vẫn ngắn


def test_term_fixer_restores_english_terms(tmp_path):
    from sidekick.stt import TermFixer

    lexicon = tmp_path / "pronunciation.tsv"
    lexicon.write_text("Docker\tđốc cơ\nbranch\tbờ ranh\nbug\tbấc\n", encoding="utf-8")
    fixes = tmp_path / "asr_fixes.tsv"
    fixes.write_text("cuber li tít\tKubernetes\n", encoding="utf-8")
    fixer = TermFixer(lexicon, fixes)
    assert fixer.apply("đốc cơ khác gì cuber li tít") == "Docker khác gì Kubernetes"
    assert fixer.apply("bờ ranh giới") == "bờ ranh giới"  # từ tiếng Việt thật, không đổi
    assert fixer.apply("gió bấc") == "gió bấc"  # cách đọc 1 âm tiết không tự đổi ngược


def test_route_intent_for_explicit_commands():
    from sidekick.tools import route_intent

    assert route_intent("Ghi chú giúp mình: mật khẩu wifi phòng họp là sidekick2026", True) == (
        "save_note", {"content": "mật khẩu wifi phòng họp là sidekick2026"})
    assert route_intent("ghi lại rằng mai họp lúc 9 giờ", True) == ("save_note", {"content": "mai họp lúc 9 giờ"})
    assert route_intent("Tìm giúp mình giá vàng SJC hôm nay", True) == ("web_search", {"query": "giá vàng SJC hôm nay"})
    assert route_intent("tra cứu trên mạng về lịch nghỉ Tết 2027", True) == ("web_search", {"query": "lịch nghỉ Tết 2027"})
    assert route_intent("Tỷ giá đô la hôm nay bao nhiêu?", True)[0] == "web_search"
    assert route_intent("Tỷ giá đô la hôm nay bao nhiêu?", False) is None  # tắt Internet
    assert route_intent("Tìm hiểu về Docker giúp mình", True) is None  # "tìm hiểu" = muốn giải thích
    assert route_intent("Docker là gì?", True) is None
    assert route_intent("Nhắc mình uống nước sau 20 phút", True)[0] == "set_reminder"  # xử lý trực tiếp


def test_looks_unfinished():
    from sidekick.stt import looks_unfinished

    assert looks_unfinished("Giải thích cho mình Docker là gì, rồi")
    assert looks_unfinished("So sánh Docker và")
    assert not looks_unfinished("Giải thích cho mình Docker là gì, rồi chi tiết hơn đi.")
    assert not looks_unfinished("Mình hiểu rồi")
    assert not looks_unfinished("Sao lại thế?")
    assert not looks_unfinished("Docker là gì à")
    assert not looks_unfinished("")


def test_route_open_commands():
    from sidekick.tools import route_intent

    for q in ["bật youtube giúp tôi", "Bật YouTube giúp tôi.", "mở youtube", "vào facebook đi",
              "mở cho mình cái youtube nhé", "hãy mở github.com", "mở thư mục tải xuống", "bật máy tính bỏ túi"]:
        r = route_intent(q, True)
        assert r is not None and r[0] == "open_target", q
    # Không phải lệnh mở (hoặc không tìm thấy thứ cần mở) -> để model trả lời
    for q in ["mở rộng hệ thống thì nên dùng Kubernetes không", "Docker là gì?", "chạy thử code Python thế nào",
              "bật mí cho mình cách học lập trình", "vào lúc nào thì nên dùng cache"]:
        assert route_intent(q, True) is None, q


def test_route_reminders():
    from datetime import datetime

    from sidekick.tools import parse_vi_clock, route_intent

    assert route_intent("hẹn giờ 10 phút", True) == ("set_reminder", {"message": "Hết 10 phút rồi", "in_minutes": 10.0})
    assert route_intent("hẹn giờ cho mình 30 giây", True)[1]["in_minutes"] == 0.5
    name, args = route_intent("nhắc tôi uống nước sau 20 phút nữa nhé", True)
    assert (name, args["message"], args["in_minutes"]) == ("set_reminder", "Uống nước", 20.0)
    name, args = route_intent("nhắc mình gọi mẹ lúc 8 giờ tối", True)
    assert name == "set_reminder" and args["message"] == "Gọi mẹ" and args["at_time"].endswith("20:00")
    name, args = route_intent("lúc 3 giờ rưỡi chiều nhắc tôi họp nhóm", True)
    assert args["message"] == "Họp nhóm" and args["at_time"].endswith("15:30")
    assert parse_vi_clock("7h30 sáng mai").hour == 7
    assert parse_vi_clock("7h30 sáng mai").date() > datetime.now().date()
    assert parse_vi_clock("không có giờ nào") is None


def test_fmt_spoken_says_correct_part_of_day():
    from datetime import datetime

    from sidekick.tools import fmt_spoken

    today = datetime.now()
    assert fmt_spoken(today.replace(hour=1, minute=8)).startswith("1 giờ 8 phút sáng")
    assert fmt_spoken(today.replace(hour=20, minute=0)).startswith("8 giờ tối")
    assert fmt_spoken(today.replace(hour=15, minute=30)).startswith("3 giờ rưỡi chiều")


def test_route_natural_open_phrasings():
    from sidekick.tools import route_intent

    for q, target in [("Sidekick ơi, bật YouTube giúp tôi", "youtube"), ("Mở YouTube lên cho tôi xem", "youtube"),
                      ("cho tôi xem youtube", "youtube"), ("bật du túp đi", "du túp"),
                      ("bạn mở giúp mình youtube nhé", "youtube"), ("nghe nhạc trên youtube", "youtube")]:
        r = route_intent(q, True)
        assert r is not None and r[0] == "open_target" and r[1]["target"].lower() == target, (q, r)
    for q in ["Làm sao để mở Excel bằng Python?", "xem phim gì hay", "mở rộng cluster thế nào", "Mình muốn xem thời tiết"]:
        assert route_intent(q, True) is None, q


def test_route_youtube_play():
    from sidekick.tools import route_intent

    cases = {
        "Mở bài hát thất tình trên YouTube cho tôi.": "thất tình",
        "bật bài Lạc trôi đi": "Lạc trôi",
        "phát video hướng dẫn nấu phở": "hướng dẫn nấu phở",
        "Mở YouTube bài Em của ngày hôm qua": "Em của ngày hôm qua",
        "mở thất tình trên youtube": "thất tình",
        "cho tôi nghe bài hát Nơi này có anh nhé": "Nơi này có anh",
    }
    for q, query in cases.items():
        assert route_intent(q, True) == ("play_youtube", {"query": query}), q
    assert route_intent("nghe nhạc trên youtube", True)[0] == "open_target"  # không có tên bài -> mở YouTube
    assert route_intent("Bật YouTube giúp tôi", True)[0] == "open_target"
    assert route_intent("bật nhạc gì đó đi", True) is None


def test_route_site_search_and_misheard_open():
    from sidekick.tools import route_intent

    assert route_intent("tìm bài thất tình trên youtube", True) == ("search_site", {"site": "youtube", "query": "bài thất tình"})
    assert route_intent("mở shopee tìm tai nghe bluetooth", True) == ("search_site", {"site": "shopee", "query": "tai nghe bluetooth"})
    assert route_intent("tìm trên google cách nấu phở", True) == ("search_site", {"site": "google", "query": "cách nấu phở"})
    assert route_intent("trên YouTube tìm giúp mình video nấu ăn", True)[1] == {"site": "youtube", "query": "video nấu ăn"}
    assert route_intent("tìm giúp mình giá vàng hôm nay", True)[0] == "web_search"  # không nói trang -> Sidekick tự tra
    # "Mở" bị nghe thành "Mà"/"Màu": vẫn hiểu là lệnh khi phần sau rõ ràng là lệnh
    assert route_intent("Mà bài hát Thất Tình trên YouTube.", True) == ("play_youtube", {"query": "Thất Tình"})
    assert route_intent("Màu YouTube cho tôi", True)[0] == "open_target"
    assert route_intent("Mà thôi không cần nữa", True) is None


def test_app_names_heard_phonetically(monkeypatch):
    import sidekick.tools as tools

    fake = {
        "microsoft teams": tools.App("Microsoft Teams", r"shell:AppsFolder\MSTeams_8wekyb3d8bbwe!MSTeams"),
        "discord": tools.App("Discord", "Discord.lnk"),
        "zalo": tools.App("Zalo", "Zalo.lnk"),
    }
    monkeypatch.setattr(tools, "_apps_cache", fake)
    for q in ["Mở ứng dụng Tim cho tôi.", "Mở ứng dụng Team cho tôi", "mở teams"]:
        kind, name, target = tools.resolve_target(tools.route_intent(q, True)[1]["target"])
        assert (kind, name) == ("app", "Microsoft Teams"), q
    assert tools.resolve_target("đít cọt")[1] == "Discord"
    assert tools.vocabulary_hint() == "Microsoft Teams, Zalo, Discord"


def test_contact_commands_route():
    from sidekick.tools import route_intent

    assert route_intent("nhắn tin cho Minh Thư nhé", True) == ("compose_message", {"text": "Minh Thư nhé"})  # mở chat
    for q in ["mở chat với Minh Thư", "Tìm phần chat với Minh Thư trong Facebook",
              "mở tin nhắn với Minh Thư trên messenger giúp tôi", "Sidekick ơi, mở cuộc trò chuyện với Minh Thư"]:
        assert route_intent(q, True) == ("open_chat", {"name": "Minh Thư"}), q
    assert route_intent("lưu liên hệ Minh Thư", True) == ("save_contact", {"name": "Minh Thư", "url": ""})
    assert route_intent("lưu liên hệ Minh Thư https://www.facebook.com/messages/t/123", True) == (
        "save_contact", {"name": "Minh Thư", "url": "https://www.facebook.com/messages/t/123"})
    assert route_intent("xóa liên hệ Minh Thư", True) == ("delete_contact", {"name": "Minh Thư"})
    assert route_intent("danh bạ có những ai", True) == ("list_contacts", {})
    assert route_intent("Làm sao để nhắn tin cho nhiều người cùng lúc?", True) is None


def test_contacts_fuzzy_and_clipboard(tmp_path, monkeypatch):
    import sidekick.tools as tools
    from sidekick.config import Settings

    s = Settings()
    s.contacts_file = tmp_path / "contacts.tsv"
    opened = []
    monkeypatch.setattr(tools.webbrowser, "open", lambda url: opened.append(url))
    monkeypatch.setattr(tools, "read_clipboard", lambda: "https://www.facebook.com/messages/t/1")
    box = tools.Toolbox(s, reminders=None)
    r = box.run("save_contact", {"name": "minh thư", "url": ""})  # không kèm link -> lấy link vừa copy
    assert r.ok and "Minh Thư" in r.reply
    for heard in ["Minh Thư", "minh thu", "minh thu"]:  # nghe nhầm / không dấu vẫn khớp
        assert box.run("open_chat", {"name": heard}).ok, heard
    assert opened == ["https://www.facebook.com/messages/t/1"] * 3
    assert not box.run("open_chat", {"name": "Minh Anh"}).ok  # chưa lưu -> mở Messenger và hướng dẫn
    assert tools.Contacts(s.contacts_file).names() == ["Minh Thư"]  # đã lưu ra file


def test_route_system_and_media():
    from sidekick.tools import route_intent

    cases = {
        "tăng âm lượng": ("volume", {"mode": "change", "percent": 10}),
        "giảm âm lượng 20%": ("volume", {"mode": "change", "percent": -20}),
        "âm lượng 50%": ("volume", {"mode": "set", "percent": 50}),
        "tắt tiếng": ("volume", {"mode": "mute"}),
        "chụp màn hình": ("screenshot", {}),
        "khóa máy": ("lock_screen", {}),
        "tắt máy sau 30 phút": ("power", {"action": "shutdown", "minutes": 30.0}),
        "khởi động lại máy": ("power", {"action": "restart", "minutes": None}),
        "hủy tắt máy": ("cancel_power", {}),
        "bài tiếp theo": ("media", {"action": "next"}),
        "bài trước": ("media", {"action": "prev"}),
        "dừng nhạc": ("media", {"action": "pause"}),
        "phát tiếp nhạc": ("media", {"action": "play"}),
    }
    for q, expected in cases.items():
        assert route_intent(q, True) == expected, q
    for q in ["tắt máy lạnh", "dịch câu này sang tiếng Anh", "dừng", "tiếng Anh khó không"]:
        assert route_intent(q, True) is None, q


def test_compose_message(tmp_path, monkeypatch):
    import sidekick.system as system
    import sidekick.tools as tools
    from sidekick.config import Settings

    s = Settings()
    s.contacts_file = tmp_path / "contacts.tsv"
    s.paste_delay_s = 0
    clip, opened, pasted = [], [], []
    monkeypatch.setattr(system, "write_clipboard", clip.append)
    monkeypatch.setattr(system, "paste", lambda: pasted.append(True))
    monkeypatch.setattr(tools.webbrowser, "open", opened.append)
    box = tools.Toolbox(s, reminders=None)
    box.contacts.add("Minh Thư", "https://www.facebook.com/messages/t/1")
    for text, message in [("Minh Thư là tối nay 8 giờ họp", "tối nay 8 giờ họp"),
                          ("Minh Thư: mai mình đến muộn", "mai mình đến muộn"),
                          ("minh thư tối nay họp", "tối nay họp")]:  # không có "là": dò tên trong danh bạ
        r = box.run("compose_message", {"text": text})
        assert r.ok and clip[-1] == message, (text, clip)
    import time

    time.sleep(0.2)
    assert opened == ["https://www.facebook.com/messages/t/1"] * 3 and len(pasted) == 3
    n = len(clip)
    assert box.run("compose_message", {"text": "Minh Thư"}).ok  # không có nội dung -> chỉ mở chat
    assert box.run("compose_message", {"text": "Minh Thư nhé"}).ok and len(clip) == n  # "nhé" không phải tin nhắn


def test_youth_english_words_restored():
    from sidekick.stt import TermFixer

    data = LEXICON.parent
    fixer = TermFixer(LEXICON, data / "asr_fixes.tsv")
    assert fixer.apply("Mai đét lai rồi, tối nay chiu thôi") == "Mai deadline rồi, tối nay chill thôi"
    assert fixer.apply("Đừng ô vơ thinh kinh nữa") == "Đừng overthinking nữa"
    assert fixer.apply("xem lai xtrim của ai đôn") == "xem livestream của idol"
    # Cụm tiếng Việt thật không bị đổi
    assert fixer.apply("Áo của ai đồ này?") == "Áo của ai đồ này?"
    assert fixer.apply("Chiều nay đi mít tinh") == "Chiều nay đi mít tinh"


def test_tts_reads_youth_english_words():
    lex = Lexicon(LEXICON)
    assert lex.apply("Mai deadline rồi") == "Mai đét lai rồi"
    assert lex.apply("Gửi feedback nhé") == "Gửi phít bách nhé"


def test_learn_word_command(tmp_path):
    from sidekick.config import Settings
    from sidekick.tools import Reminders, Toolbox, load_learned_words, route_intent
    from sidekick.stt import TermFixer

    assert route_intent("sửa từ đét lai thành deadline", True) == ("learn_word", {"heard": "đét lai", "word": "deadline"})
    assert route_intent("dạy từ: chiu là chill", True) == ("learn_word", {"heard": "chiu", "word": "chill"})
    assert route_intent("sửa từ này thành tiếng Anh", True) is None
    assert route_intent("sửa câu này thành tiếng Anh", True) is None
    assert route_intent("từ deadline là gì", True) is None

    settings = Settings(learned_words_file=tmp_path / "learned.tsv", reminders_file=tmp_path / "r.json",
                        contacts_file=tmp_path / "c.tsv")
    changed = []
    box = Toolbox(settings, Reminders(settings.reminders_file, on_due=lambda *a: None), on_words_changed=lambda: changed.append(1))
    assert box.run("learn_word", {"heard": "xờ lây", "word": "slay"}).ok
    assert box.run("learn_word", {"heard": "xờ lây", "word": "Slay"}).ok  # dạy lại thì thay, không trùng
    assert load_learned_words(settings.learned_words_file) == [("xờ lây", "Slay")]
    assert changed == [1, 1]
    fixer = TermFixer(tmp_path / "none.tsv", settings.learned_words_file)
    assert fixer.apply("cô ấy xờ lây quá") == "cô ấy Slay quá"


def test_scheduled_actions_route():
    from sidekick.tools import route_intent

    name, args = route_intent("lên lịch cho tôi vào 11h45 mở youtube tìm bomman trên thanh công cụ tìm kiếm", True)
    assert name == "schedule_action" and args["command"].startswith("mở youtube tìm bomman")
    assert route_intent("mở zalo lúc 9h", True)[0] == "schedule_action"
    assert route_intent("sau 10 phút chụp màn hình", True)[0] == "schedule_action"
    # Không phải hẹn giờ làm việc
    assert route_intent("tắt máy sau 30 phút", True)[0] == "power"
    assert route_intent("hẹn giờ 10 phút", True)[0] == "set_reminder"
    assert route_intent("lúc 8 giờ tối mình đi ăn", True) is None
    assert route_intent("tìm lịch thi đấu lúc 8 giờ tối trên google", True)[0] == "search_site"


def test_search_bar_words_removed_from_query():
    from sidekick.tools import route_intent

    assert route_intent("mở youtube tìm bomman trên thanh công cụ tìm kiếm", True) == (
        "search_site", {"site": "youtube", "query": "bomman"})
    assert route_intent("tìm sơn tùng trên youtube ở ô tìm kiếm", True)[1]["query"] == "sơn tùng"


def test_reminder_text_after_time_kept():
    from sidekick.tools import route_intent

    assert route_intent("nhắc tôi lúc 8 giờ tối gọi mẹ", True)[1]["message"] == "Gọi mẹ"


def test_schedule_action_stores_and_runs(tmp_path):
    from sidekick.config import Settings
    from sidekick.tools import Reminders, ToolResult, Toolbox

    settings = Settings(reminders_file=tmp_path / "r.json", contacts_file=tmp_path / "c.tsv",
                        learned_words_file=tmp_path / "l.tsv")
    box = Toolbox(settings, Reminders(settings.reminders_file, on_due=lambda *a: None))
    result = box.run("schedule_action", {"command": "mở youtube tìm bomman", "at_time": "2099-01-01 23:45"})
    assert result.ok and "tìm bomman trên YouTube" in result.reply
    [item] = box.reminders.pending()
    assert item["action"] == "mở youtube tìm bomman" and item["message"] == "Tìm bomman trên YouTube"

    ran = []
    box.run = lambda name, args: ran.append((name, args)) or ToolResult("ok", "🔎", "ok")
    box.run_scheduled(item)
    assert ran == [("search_site", {"site": "youtube", "query": "bomman"})]


def test_list_schedule_command_and_cancel_by_id(tmp_path):
    from sidekick.config import Settings
    from sidekick.tools import Reminders, Toolbox, route_intent

    for t in ["xem lịch hẹn", "mình có lịch gì không", "danh sách công việc đã lên lịch"]:
        assert route_intent(t, True) == ("list_reminders", {})
    assert route_intent("lịch thi đấu bóng đá hôm nay", True)[0] != "list_reminders"

    changes = []
    settings = Settings(reminders_file=tmp_path / "r.json", contacts_file=tmp_path / "c.tsv")
    box = Toolbox(settings, Reminders(settings.reminders_file, on_due=lambda *a: None, on_change=lambda: changes.append(1)))
    assert "trống" in box.run("list_reminders", {}).reply
    box.run("schedule_action", {"command": "mở youtube tìm bomman", "at_time": "2099-01-01 23:45"})
    assert "1 việc" in box.run("list_reminders", {}).reply
    item_id = box.reminders.pending()[0]["id"]
    assert box.reminders.cancel_id(item_id)["message"] == "Tìm bomman trên YouTube"
    assert box.reminders.pending() == [] and len(changes) == 2


def test_schedule_with_len_youtube_and_play_first_video():
    from sidekick.tools import route_intent

    name, args = route_intent('lên lịch đến 23h52 lên youtube tìm "bomman" và mở 1 video', True)
    assert name == "schedule_action" and route_intent(args["command"], True) == ("play_youtube", {"query": "bomman"})
    assert route_intent("lên YouTube tìm 'bomman' và mở 1 video", True) == ("play_youtube", {"query": "bomman"})
    assert route_intent("lên youtube tìm bomman", True) == ("search_site", {"site": "youtube", "query": "bomman"})


def test_schedule_bare_time_and_durations():
    from sidekick.tools import parse_when, route_intent

    assert route_intent('23h57 lên youtube tìm "bomman" và mở video đầu tiên', True)[0] == "schedule_action"
    assert route_intent("10 phút nữa chụp màn hình", True)[0] == "schedule_action"
    # "9 giờ" là 9 giờ đúng, không phải 9 tiếng nữa
    when = parse_when("9 giờ")
    assert (when.hour, when.minute) == (9, 0)
    assert route_intent("3 người mở cửa", True) is None


def test_open_on_youtube_and_midnight_twelve(monkeypatch):
    from datetime import datetime as real_dt

    import sidekick.tools as tools
    from sidekick.tools import route_intent

    assert route_intent("lên youtube mở cs2 major singapore", True) == ("play_youtube", {"query": "cs2 major singapore"})
    name, args = route_intent("12h17 lên youtube mở cs2 major singapore", True)
    assert name == "schedule_action" and args["command"] == "lên youtube mở cs2 major singapore"

    class FakeNow(real_dt):
        @classmethod
        def now(cls, tz=None):
            return real_dt(2026, 12, 6, 0, 14)
    monkeypatch.setattr(tools, "datetime", FakeNow)
    assert tools.parse_vi_clock("12h17") == real_dt(2026, 12, 6, 0, 17)
    assert tools.parse_vi_clock("12h trưa") == real_dt(2026, 12, 6, 12, 0)

    # link video do mô hình tự bịa không được mở
    box = tools.Toolbox.__new__(tools.Toolbox)
    assert not box._t_open_website("https://www.youtube.com/watch?v=dQw4w9WgXcQ").ok


def test_document_focus_routing_and_reset(tmp_path):
    from sidekick.config import Settings
    from sidekick.llm import DOCUMENT_QUESTION_RE, Sidekick

    class FakeKB:
        last_document = "tài liệu/ke-hoach.docx"
        focus_document = "tài liệu/ke-hoach.docx"
        calls = []

        def search(self, query, focus=False, source=None):
            self.calls.append((query, focus, source))
            return [{"id": "x#0", "title": "Kế hoạch", "source": source or "tài liệu/khac.pdf", "text": "Trưởng dự án là chị Minh Anh."}]

        def document_chunks(self, source, limit=2):
            return [{"id": "x#0", "title": "Kế hoạch", "source": source, "text": "Lumen là ứng dụng đặt lịch."}]

    kb = FakeKB()
    agent = Sidekick(Settings(reminders_file=tmp_path / "r.json"), kb, None)
    # vừa gửi file: câu hỏi không nhắc "tài liệu" vẫn tra trong đúng file đó, ngưỡng nới rộng
    msg = agent._build_user_message("ai là trưởng dự án", "ai là trưởng dự án")
    assert kb.calls[-1] == ("ai là trưởng dự án", True, "tài liệu/ke-hoach.docx") and "Minh Anh" in msg
    assert "Lumen" in agent._build_user_message("tài liệu này nói về gì", "tài liệu này nói về gì")
    # "làm mới": thôi bám tài liệu; hỏi có nhắc tài liệu thì vẫn tra (focus), hỏi thường thì ngưỡng chặt
    agent.reset()
    assert kb.focus_document is None
    agent._build_user_message("trong file ai là trưởng dự án", "trong file ai là trưởng dự án")
    assert kb.calls[-1][1:] == (True, None)
    agent._build_user_message("thủ đô của Pháp là gì", "thủ đô của Pháp là gì")
    assert kb.calls[-1][1:] == (False, None)
    for q in ["tìm trong tài liệu xem đối thủ là ai", "theo file thì ngân sách bao nhiêu", "CV của mình ghi gì"]:
        assert DOCUMENT_QUESTION_RE.search(q)
    assert not DOCUMENT_QUESTION_RE.search("mở youtube tìm nhạc chill")


def _fake_speaker(monkeypatch, synth_s=0.05, play_s=0.15):
    import threading as th
    import time

    import numpy as np

    import sidekick.tts as tts

    log, lock = [], th.Lock()

    class Chunk:
        audio_float_array = np.zeros(10, dtype=np.float32)
        sample_rate = 22050

    class Voice:
        def synthesize(self, text, cfg):
            with lock:
                log.append(("synth", text, time.perf_counter()))
            time.sleep(synth_s)
            return [Chunk()]

    def play(self, audio, sr, gen):
        with lock:
            log.append(("play", gen, time.perf_counter()))
        end = time.perf_counter() + play_s
        while time.perf_counter() < end and gen == self._gen:
            time.sleep(0.005)

    sp = tts.Speaker.__new__(tts.Speaker)
    monkeypatch.setattr(tts.Speaker, "_play", play)
    sp.voice, sp.syn_config, sp.lexicon = Voice(), None, tts.Lexicon(tts.Path("khong-co-file.tsv"))
    import queue

    sp._texts, sp._audio, sp._gen, sp._paused = queue.Queue(), queue.Queue(maxsize=2), 0, th.Event()
    th.Thread(target=sp._synth_loop, daemon=True).start()
    th.Thread(target=sp._play_loop, daemon=True).start()
    return sp, log


def test_speaker_synthesizes_next_sentence_while_playing(monkeypatch):
    import time

    sp, log = _fake_speaker(monkeypatch)
    t0 = time.perf_counter()
    for t in ["Câu một.", "Câu hai.", "Câu ba."]:
        sp.say(t)
    assert sp.busy
    sp.wait()
    elapsed = time.perf_counter() - t0
    plays = [e for e in log if e[0] == "play"]
    synths = [e for e in log if e[0] == "synth"]
    assert len(plays) == 3 and not sp.busy
    # câu 2 được tổng hợp trong lúc câu 1 đang phát; nối tiếp thì phải mất 3*(0.05+0.15)=0.6 giây
    assert synths[1][2] < plays[0][2] + 0.15
    assert elapsed < 0.55


def test_speaker_stop_drops_queued_sentences(monkeypatch):
    import time

    sp, log = _fake_speaker(monkeypatch, play_s=0.5)
    for t in ["Một.", "Hai.", "Ba.", "Bốn."]:
        sp.say(t)
    time.sleep(0.15)  # câu 1 đang phát
    sp.stop()
    sp.wait()  # không bị treo
    assert not sp.busy and len([e for e in log if e[0] == "play"]) == 1
    sp.say("Câu mới.")  # sau khi dừng vẫn đọc tiếp được
    sp.wait()
    assert [e for e in log if e[0] == "play"][-1][1] == 1
