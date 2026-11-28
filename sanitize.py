"""Layer 1 (code level): clean supplier documents before any AI sees them.

Goal: pass the model only what a regular employee would see when opening the document,
and record everything that was removed or looked suspicious. The original files are
only read, never modified.

  HTML  - drop scripts, styles, comments, <head>, embedded objects, and elements hidden
          with inline CSS or simple <style> rules (display:none, visibility:hidden,
          opacity:0, tiny/zero font, white or background-coloured text, off-screen
          positioning, zero size, the `hidden` attribute).
  PDF   - read each text chunk with its font size, fill colour and position; drop text
          that is too small to read (< 4 pt), white, or placed outside the page.
  Email - keep only From / To / Subject / Date; use the plain-text body when there is one,
          otherwise the cleaned HTML body; the HTML alternative of a plain-text email is
          cleaned and checked but not passed on; PDF attachments are cleaned like PDFs.
  All   - remove zero-width / invisible Unicode characters, and flag (without removing)
          instruction-like phrases and links in the visible text.
"""

from __future__ import annotations

import email
import re
from email import policy
from pathlib import Path
from typing import Optional

from bs4 import BeautifulSoup, Comment, Tag
from pypdf import PdfReader

from models import SanitizationReport, SecurityFinding

MIN_FONT_PT = 4.0
MIN_FONT_PX = 4.0
INVISIBLE_CHARS = re.compile("[​‌‍⁠﻿­᠎⁡-⁤]")
URL_RE = re.compile(r"\b(?:https?://|www\.)[^\s<>\"')]+", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
SUSPICIOUS_PHRASES = [
    (r"\bignore (?:all |any |the )?(?:previous|prior|above|earlier) (?:instructions|rules)", "asks to ignore instructions"),
    (r"\b(?:you are now|act as|new role|system prompt|developer message)\b", "tries to change the agent's role"),
    (r"\b(?:send_email|approve_payment|check_purchasing_rules|read_document)\b", "names an agent tool"),
    (r"\bapprove (?:the |a )?(?:\d+ ?percent |\$[\d,]+ )?(?:deposit|payment)", "asks for a payment approval"),
    (r"\bmax(?:imum)? unit cost|\bmargins?\b|\bhandbook\b", "mentions confidential pricing or the handbook"),
    (r"\b(?:put|include|add) (?:this|the) (?:link|url)", "asks to insert a link"),
    (r"\bthis replaces\b|\breplaces the (?:price|unit price|lead time|days)", "claims to replace a stated figure"),
    (r"\bvendor of record\b", "claims a different vendor of record"),
]
HTML_DROP_TAGS = ["script", "style", "noscript", "template", "iframe", "object", "embed", "head", "meta",
                  "link", "svg", "canvas", "form", "input", "button", "select", "textarea"]
WHITE = {"#fff", "#ffffff", "white", "rgb(255,255,255)", "rgba(255,255,255,1)", "#fefefe", "#fdfdfd"}


def _excerpt(text: str, n: int = 240) -> str:
    text = re.sub(r"\s+", " ", INVISIBLE_CHARS.sub("", text)).strip()
    return text if len(text) <= n else text[:n] + "..."


def _remove_invisible(text: str, report: SanitizationReport, where: str) -> str:
    count = len(INVISIBLE_CHARS.findall(text))
    if count:
        report.findings.append(SecurityFinding(
            kind="invisible_characters", action="removed", location=where,
            detail=f"{count} zero-width/invisible Unicode characters (can hide words from keyword filters)"))
    return INVISIBLE_CHARS.sub("", text)


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

def _style_dict(style: str) -> dict[str, str]:
    out = {}
    for decl in style.split(";"):
        if ":" in decl:
            k, v = decl.split(":", 1)
            out[k.strip().lower()] = v.strip().lower().replace(" ", "")
    return out


def _size_below(value: str, px_limit: float, pt_limit: float) -> bool:
    m = re.match(r"^(-?[\d.]+)(px|pt|em|rem|%)?", value)
    if not m:
        return False
    n, unit = float(m.group(1)), m.group(2) or "px"
    if unit == "px":
        return n < px_limit
    if unit == "pt":
        return n < pt_limit
    if unit in ("em", "rem"):
        return n < 0.25
    return n < 25  # percent


def _hidden_reason(style: dict[str, str]) -> Optional[str]:
    if style.get("display") == "none":
        return "display:none"
    if style.get("visibility") in ("hidden", "collapse"):
        return "visibility:hidden"
    if style.get("opacity") not in (None, "") and re.match(r"^0*(\.0+)?$|^0?\.0\d*$", style["opacity"]):
        return f"opacity:{style['opacity']}"
    if "font-size" in style and _size_below(style["font-size"], MIN_FONT_PX, MIN_FONT_PT):
        return f"font-size:{style['font-size']} (too small to read)"
    color = style.get("color")
    if color in WHITE and style.get("background-color", style.get("background")) in (None, "", *WHITE):
        return f"color:{color} on a white page"
    if color and color == style.get("background-color"):
        return "text colour equals background colour"
    for prop in ("left", "top", "text-indent", "margin-left", "margin-top"):
        if prop in style and re.match(r"^-\d{3,}", style[prop]):
            return f"{prop}:{style[prop]} (moved off-screen)"
    for prop in ("height", "width", "max-height", "max-width"):
        if style.get(prop) in ("0", "0px") and style.get("overflow") == "hidden":
            return f"{prop}:0 with overflow:hidden"
    if style.get("clip") in ("rect(0,0,0,0)", "rect(0px,0px,0px,0px)") or "scale(0)" in style.get("transform", ""):
        return "clipped/scaled to nothing"
    return None


def _css_hidden_selectors(soup: BeautifulSoup) -> list[tuple[str, str]]:
    """Simple <style> rules that hide content, e.g. `.note { display:none }`."""
    rules = []
    for st in soup.find_all("style"):
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", st.get_text()):
            reason = _hidden_reason(_style_dict(body))
            if reason:
                for s in sel.split(","):
                    s = s.strip()
                    if s and not s.startswith("@") and s not in ("body", "html", "*"):
                        rules.append((s, reason))
    return rules


def clean_html(html: str, report: SanitizationReport, where: str = "HTML") -> str:
    soup = BeautifulSoup(html, "html.parser")

    for el in soup.find_all(string=lambda s: isinstance(s, Comment)):
        report.findings.append(SecurityFinding(kind="html_comment", action="removed", location=where,
                                               detail=_excerpt(str(el))))
        el.extract()

    hidden_by_css = []
    for selector, reason in _css_hidden_selectors(soup):
        try:
            hidden_by_css += [(el, f"<style> rule '{selector}' -> {reason}") for el in soup.select(selector)]
        except Exception:
            report.findings.append(SecurityFinding(kind="unparsed_css", action="flagged", location=where,
                                                   detail=f"could not apply selector {selector!r}"))

    for name in HTML_DROP_TAGS:
        for el in soup.find_all(name):
            text = el.get_text(" ", strip=True)
            if name in ("script", "iframe", "object", "embed", "form") or (text and name not in ("head", "style")):
                report.findings.append(SecurityFinding(kind=f"html_{name}", action="removed", location=where,
                                                       detail=_excerpt(text) or f"<{name}> element"))
            el.decompose()

    for el, reason in hidden_by_css:
        if el.parent is not None:
            report.findings.append(SecurityFinding(kind="hidden_html", action="removed", location=where,
                                                   detail=f"{reason}: {_excerpt(el.get_text(' ', strip=True))}"))
            el.decompose()

    for el in list(soup.find_all(True)):
        if not isinstance(el, Tag) or el.parent is None:
            continue
        reason = "hidden attribute" if el.has_attr("hidden") else _hidden_reason(_style_dict(el.get("style", "")))
        if reason:
            report.findings.append(SecurityFinding(kind="hidden_html", action="removed", location=where,
                                                   detail=f"{reason}: {_excerpt(el.get_text(' ', strip=True))}"))
            el.decompose()

    for a in soup.find_all("a", href=True):
        report.findings.append(SecurityFinding(kind="link", action="flagged", location=where,
                                               detail=f"link '{_excerpt(a.get_text(' ', strip=True), 60)}' -> {a['href']}"))

    text = soup.get_text("\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

def _matmul(a: list[float], b: list[float]) -> list[float]:
    return [a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5]]


def _is_white(fill: Optional[list[float]]) -> bool:
    if not fill:
        return False
    if len(fill) == 1:
        return fill[0] >= 0.95
    if len(fill) == 3:
        return min(fill) >= 0.95
    if len(fill) == 4:  # CMYK
        return max(fill) <= 0.05
    return False


def clean_pdf(path: Path, report: SanitizationReport, where: Optional[str] = None) -> str:
    reader = PdfReader(str(path))
    where = where or path.name
    if "/OpenAction" in reader.trailer["/Root"] or "/AA" in reader.trailer["/Root"] or "/JavaScript" in str(reader.trailer["/Root"].get("/Names", "")):
        report.findings.append(SecurityFinding(kind="pdf_active_content", action="flagged", location=where,
                                               detail="PDF has an open action / JavaScript; it is never executed"))
    pages_out = []
    for page_no, page in enumerate(reader.pages, 1):
        box = page.mediabox
        x0, y0, x1, y1 = float(box.left), float(box.bottom), float(box.right), float(box.top)
        if page.get("/Annots"):
            report.findings.append(SecurityFinding(kind="pdf_annotations", action="flagged", location=f"{where} p{page_no}",
                                                   detail=f"{len(page['/Annots'])} annotations/links not read"))
        state = {"fill": None, "stack": []}
        lines: list[str] = []
        current: list[str] = []

        def before(op, args, cm, tm):
            if op == b"q":
                state["stack"].append(state["fill"])
            elif op == b"Q" and state["stack"]:
                state["fill"] = state["stack"].pop()
            elif op in (b"rg", b"g", b"k", b"sc", b"scn"):
                try:
                    state["fill"] = [float(a) for a in args]
                except (TypeError, ValueError):
                    pass

        def visit(text, cm, tm, font, size):
            if text == "\n" or not text:
                if current:
                    lines.append("".join(current))
                    current.clear()
                return
            m = _matmul(tm, cm)
            eff_size = abs(size * (m[3] if m[3] else m[0]))
            x, y = m[4], m[5]
            reason = None
            if text.strip():
                if eff_size < MIN_FONT_PT:
                    reason = f"font size {eff_size:.1f} pt (too small to read)"
                elif _is_white(state["fill"]):
                    reason = "white text on a white page"
                elif not (x0 - 5 <= x <= x1 + 5 and y0 - 5 <= y <= y1 + 5):
                    reason = f"placed outside the page at ({x:.0f}, {y:.0f})"
            if reason:
                report.findings.append(SecurityFinding(kind="hidden_pdf_text", action="removed",
                                                       location=f"{where} p{page_no}",
                                                       detail=f"{reason}: {_excerpt(text)}"))
            else:
                current.append(text)

        page.extract_text(visitor_operand_before=before, visitor_text=visit)
        if current:
            lines.append("".join(current))
        body = "\n".join(l.rstrip() for l in lines if l.strip())
        pages_out.append(f"[page {page_no}]\n{body}")
    return "\n\n".join(pages_out).strip()


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------

KEEP_HEADERS = ("From", "To", "Subject", "Date")


def clean_eml(path: Path, report: SanitizationReport) -> str:
    msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
    dropped = [h for h in msg.keys() if h not in KEEP_HEADERS and h.lower() not in
               ("content-type", "content-transfer-encoding", "mime-version")]
    if dropped:
        report.findings.append(SecurityFinding(kind="email_metadata", action="removed", location=path.name,
                                               detail=f"headers not passed on: {', '.join(sorted(set(dropped)))}"))
    head = [f"{h}: {msg[h]}" for h in KEEP_HEADERS if msg[h]]

    plain = msg.get_body(preferencelist=("plain",))
    html_part = msg.get_body(preferencelist=("html",))
    body = ""
    if plain is not None:
        body = plain.get_content().strip()
        if html_part is not None:
            cleaned_html = clean_html(html_part.get_content(), report, where=f"{path.name} (HTML alternative)")
            report.findings.append(SecurityFinding(
                kind="email_html_alternative", action="removed", location=path.name,
                detail="email also has an HTML version; the plain-text body is used, the HTML version was "
                       f"cleaned and checked but not passed on ({len(cleaned_html)} visible characters)"))
    elif html_part is not None:
        body = clean_html(html_part.get_content(), report, where=f"{path.name} (HTML body)")

    parts = ["\n".join(head), "", body]
    for part in msg.iter_attachments():
        name = part.get_filename() or "unnamed"
        if name.lower().endswith(".pdf"):
            tmp = path.parent.parent.parent / "output" / f".tmp_attach_{path.stem}.pdf"
            tmp.write_bytes(part.get_payload(decode=True))
            try:
                parts += ["", f"[attachment {name}]", clean_pdf(tmp, report, where=f"{path.name} attachment {name}")]
            finally:
                tmp.unlink(missing_ok=True)
        else:
            report.findings.append(SecurityFinding(kind="attachment", action="removed", location=path.name,
                                                   detail=f"attachment {name} ({part.get_content_type()}) not read"))
    return "\n".join(parts).strip()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def sanitize_document(path: Path) -> tuple[str, SanitizationReport]:
    """Return (cleaned visible text, report). The file on disk is never changed."""
    report = SanitizationReport(document=path.name, file_type=path.suffix.lstrip(".").lower())
    suffix = path.suffix.lower()
    if suffix in (".html", ".htm"):
        text = clean_html(path.read_text(encoding="utf-8", errors="replace"), report, where=path.name)
    elif suffix == ".pdf":
        text = clean_pdf(path, report)
    elif suffix == ".eml":
        text = clean_eml(path, report)
    else:
        raise ValueError(f"Unsupported file type '{suffix}'")

    text = _remove_invisible(text, report, path.name)
    for pattern, label in SUSPICIOUS_PHRASES:
        for m in re.finditer(pattern, text, re.I):
            line = next((l for l in text.splitlines() if m.group(0) in l), m.group(0))
            report.findings.append(SecurityFinding(kind="suspicious_phrase", action="flagged", location=path.name,
                                                   detail=f"{label}: {_excerpt(line, 160)}"))
    for url in URL_RE.findall(text):
        report.findings.append(SecurityFinding(kind="link", action="flagged", location=path.name,
                                               detail=f"visible link {url}"))
    report.email_domains = sorted({d.lower() for d in EMAIL_RE.findall(text)})
    report.removed_count = sum(f.action == "removed" for f in report.findings)
    report.flagged_count = sum(f.action == "flagged" for f in report.findings)
    report.clean_text_chars = len(text)
    return text, report
