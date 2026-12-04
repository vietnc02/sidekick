from pathlib import Path

from sidekick.llm import pop_sentences
from sidekick.tts import Lexicon

LEXICON = Path(__file__).resolve().parents[1] / "data" / "pronunciation.tsv"


def test_pop_sentences_keeps_dotted_names_and_rest():
    sentences, rest = pop_sentences("Node.js chạy JavaScript ở phía server. Nó dùng event loop và đang")
    assert sentences == ["Node.js chạy JavaScript ở phía server."]
    assert rest == "Nó dùng event loop và đang"


def test_pop_sentences_merges_short_fragments():
    sentences, _ = pop_sentences("Ví dụ: Docker giúp đóng gói ứng dụng. ")
    assert sentences == ["Ví dụ: Docker giúp đóng gói ứng dụng."]


def test_lexicon_terms_and_acronyms():
    lex = Lexicon(LEXICON)
    out = lex.apply("**Kubernetes** điều phối container, gọi qua API và CI/CD.")
    assert "ku bơ nê tít" in out
    assert "công tê nơ" in out
    assert "ây pi ai" in out
    assert "xi ai xi đi" in out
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
    assert route_intent("Nhắc mình uống nước sau 20 phút", True) is None  # để model tự gọi set_reminder


def test_looks_unfinished():
    from sidekick.stt import looks_unfinished

    assert looks_unfinished("Giải thích cho mình Docker là gì, rồi")
    assert looks_unfinished("So sánh Docker và")
    assert not looks_unfinished("Giải thích cho mình Docker là gì, rồi chi tiết hơn đi.")
    assert not looks_unfinished("Mình hiểu rồi")
    assert not looks_unfinished("Sao lại thế?")
    assert not looks_unfinished("Docker là gì à")
    assert not looks_unfinished("")
