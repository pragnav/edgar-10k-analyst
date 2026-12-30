"""10-K HTML -> plain text -> sections -> chunks (standard library only)."""
import html
import re

CHUNKER_VERSION = "v2"   # bump when sectioning/chunking changes: ingestion then rebuilds every filing's chunks

# Heading lines that start a section. Banks word these differently ("Item 1A. Risk Factors", "RISK FACTORS",
# "Compliance Risk Management"), so match the heading text, not the item number. First match wins.
_RISK_KINDS = (r"credit|liquidity|market|operational|compliance|reputation(al)?|strategic|climate|capital|model|"
               r"country|interest\s+rate|conduct|legal|technology|third[\s-]party|fiduciary|price|counterparty")
SECTION_PATTERNS = [
    ("Risk Factors", re.compile(r"^(item\s*1a\.?\s*[:.\-]?\s*)?risk\s+factors\b", re.I)),
    ("Cybersecurity", re.compile(r"^(item\s*1c\.?\s*[:.\-]?\s*)?cybersecurity(\s+risk(\s+management)?)?\s*\d*$", re.I)),
    ("Risk Management", re.compile(rf"^({_RISK_KINDS})\s+risk(\s+management)?\s*\d*$", re.I)),
    ("Business", re.compile(r"^(item\s*1\.?\s*[:.\-]?\s*)?business\s*\d*$", re.I)),
    ("Legal Proceedings", re.compile(r"^(item\s*3\.?\s*[:.\-]?\s*)?legal\s+proceedings\b", re.I)),
    ("MD&A", re.compile(r"^(item\s*7\.?\s*[:.\-]?\s*)?management'?s\s+discussion\s+and\s+analysis", re.I)),
    ("MD&A", re.compile(r"^executive\s+(summary|overview)\s*\d*$", re.I)),
    ("Market Risk", re.compile(r"^(item\s*7a\.?\s*[:.\-]?\s*)?quantitative\s+and\s+qualitative\s+disclosures?\s+about\s+market\s+risk", re.I)),
    ("Financial Statements", re.compile(r"^(item\s*8\.?\s*[:.\-]?\s*)?financial\s+statements\s+and\s+supplementary\s+data", re.I)),
    ("Financial Statements", re.compile(r"^(notes\s+to\s+(the\s+)?)?consolidated\s+financial\s+statements\s*\d*$", re.I)),
    ("Financial Statements", re.compile(r"^report\s+of\s+independent\s+registered\s+public\s+accounting\s+firm", re.I)),
    ("Other", re.compile(r"^item\s*\d+[a-c]?\.?\s+\S", re.I)),                     # any other 10-K item heading
]
MAX_HEADING_WORDS = 14


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<ix:header>.*?</ix:header>", " ", raw)            # hidden inline-XBRL header
    raw = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h[1-6]|table|section)>", "\n", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


def heading_section(line: str):
    if len(line.split()) > MAX_HEADING_WORDS:
        return None
    for name, pattern in SECTION_PATTERNS:
        if pattern.match(line):
            return name
    return None


def split_sections(text: str):
    """Label every line with the most recent section heading seen (table-of-contents entries get overridden)."""
    section, out = "Other", []
    for line in text.split("\n"):
        found = heading_section(line)
        if found:
            section = found
            continue
        out.append((section, line))
    return out


def chunk(sectioned, target_words: int = 220, min_words: int = 25):
    """Group consecutive lines of the same section into ~target_words chunks; split over-long lines."""
    chunks, buf, buf_words, current = [], [], 0, None

    def flush():
        nonlocal buf, buf_words
        if buf and buf_words >= min_words:
            chunks.append({"section": current, "text": " ".join(buf)})
        buf, buf_words = [], 0

    for section, line in sectioned:
        if section != current:
            flush()
            current = section
        words = line.split()
        while len(words) > target_words:                       # very long paragraph: split it
            flush()
            chunks.append({"section": section, "text": " ".join(words[:target_words])})
            words = words[target_words:]
        if buf_words + len(words) > target_words:
            flush()
        buf.append(" ".join(words))
        buf_words += len(words)
    flush()
    for i, c in enumerate(chunks):
        c["seq"] = i
    return chunks
