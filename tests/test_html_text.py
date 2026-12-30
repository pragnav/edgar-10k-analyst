from tenk.html_text import chunk, html_to_text, split_sections
from tests.conftest import FIXTURES


def fixture_chunks():
    return chunk(split_sections(html_to_text((FIXTURES / "tenk_JPM.htm").read_text(encoding="utf-8"))))


def test_html_to_text_drops_hidden_xbrl_scripts_and_styles():
    text = html_to_text((FIXTURES / "tenk_JPM.htm").read_text(encoding="utf-8"))
    assert "HIDDEN XBRL" not in text and "SCRIPT TEXT" not in text and "display: none" not in text
    assert "Management's Discussion" in text          # &#8217; unescaped and straightened
    assert "credit losses & higher" in text           # &amp; unescaped


def test_sections_follow_headings_and_table_of_contents_is_overridden():
    chunks = fixture_chunks()
    by_section = {c["section"]: c["text"] for c in chunks}
    assert set(by_section) == {"Business", "Risk Factors", "Cybersecurity", "MD&A", "Risk Management"}
    assert "Chief Information Security Officer" in by_section["Cybersecurity"]
    assert "Physical risks" in by_section["Risk Factors"]
    assert [c["seq"] for c in chunks] == list(range(len(chunks)))


def test_short_sections_are_dropped_and_long_paragraphs_split():
    assert not any("Too short to keep" in c["text"] for c in fixture_chunks())
    long_paragraph = " ".join(f"w{i}" for i in range(500))
    pieces = chunk([("MD&A", long_paragraph)], target_words=220, min_words=25)
    assert [len(p["text"].split()) for p in pieces] == [220, 220, 60]
