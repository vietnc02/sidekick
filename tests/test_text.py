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
