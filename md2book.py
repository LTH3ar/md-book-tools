#!/usr/bin/env python3
"""Merge chapter Markdown files into an EPUB and/or PDF, with a table of contents.

Chapter file names are detected automatically: the text shared by all names (e.g.
"My Novel - Chapter ") is removed and the rest is the chapter, sorted naturally:
    My Novel - Chapter 01.md, ... 320.md, 320.2 (Side story 1).md, 343 (Epilogue).md
    001 - The Beginning.md, 002 - The Road.md
    Ch1.md, Ch2.md, ... Ch10.md
If that's not right, describe the names with --name-format, e.g.
    --name-format "{novel} - Chapter {chapter}"     (the classic format)
    --name-format "{chapter} - {title}"
    --name-format "Vol 1 Ch {chapter} {*}"          ({*} = anything, ignored)
    --name-format "re:^(?P<chapter>\\d+)_(?P<title>.+)$"   (regex)
Check the result first with --list.

Usage:
    python3 md2book.py [input_dir] [-t TITLE] [-a AUTHOR ...] [-s SERIES] [--status STATUS] [-c COVER]
Anything not given on the command line is asked for interactively.
Cover: JPG or PNG recommended; a file named cover.jpg/cover.png next to this script
(or in the input folder) is offered as the default.
Requires: markdown (EPUB + PDF), pymupdf (PDF only)  ->  run ./setup.sh
"""
import argparse
import datetime
import html
import html.entities
import io
import os
import re
import sys
import uuid
import zipfile
from collections import defaultdict, namedtuple

try:
    import markdown
except ImportError:
    sys.exit("Missing package 'markdown'. Run ./setup.sh (or: pip install markdown pymupdf)")

DEFAULT_FORMAT = "{novel} - Chapter {chapter}"
NOT_LETTER = r"(?![^\W\d_])"                     # a word in a format must end where a word ends
TITLE_SEP = re.compile(r"[\s\-_.:,#|~–—]+")       # literal made only of these before {title} is optional


class BookError(Exception):
    """A problem to show to the user (CLI: printed and exit; UI: message box)."""
NUM_RE = re.compile(r"^(?P<num>\d+(?:\.\d+)*)(?P<rest>.*)$")
FRONT_WORDS = ("prologue", "prolog", "preface", "foreword", "introduction", "intro")
BACK_WORDS = ("epilogue", "afterword", "postscript", "author's note", "author note")
LEADING_CHAPTER_WORD = re.compile(r"^(?:chapter|chap|ch|episode|ep|c)[\s_.#:\-]*(?=\d)", re.IGNORECASE)
PLACEHOLDERS = {"novel": r"(?P<novel>.+?)",
                # whole number first (+ optional "(Side story)"), otherwise any text
                "chapter": r"(?P<chapter>\d+(?:\.\d+)*(?:\s*[(\[][^)\]]*[)\]])?|.+?)",
                "title": r"(?P<title>.*?)", "*": r".*?"}
CHAPTER_WORD_END = re.compile(r"(?:^|(?<=[\s_.\-]))(?:chapter|chap|ch|episode|ep|part|pt|c)$", re.IGNORECASE)
SEPARATORS = " -_.:#,"
NAME_TRIM = " -_:#,"          # like SEPARATORS, but keeps a final "." of a name/title
INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}


# ------------------------------------------------------------------ helpers
def sanitize_filename(name: str) -> str:
    name = INVALID_CHARS.sub("", name)
    name = re.sub(r"\s+", " ", name).strip().rstrip(".")
    return name[:200] or "book"


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def xml_safe_entities(markup: str) -> str:
    """Replace HTML-only named entities (&nbsp; ...) with numeric ones, valid in XHTML."""
    def repl(m):
        name = m.group(1)
        if name in XML_ENTITIES or name not in html.entities.name2codepoint:
            return m.group(0)
        return f"&#{html.entities.name2codepoint[name]};"
    return re.sub(r"&([A-Za-z][A-Za-z0-9]*);", repl, markup)


def natural_key(text):
    """'Chapter 10' sorts after 'Chapter 9'; '320.2' after '320' and before '321'."""
    return tuple((0, int(t)) if t.isdigit() else (1, t.lower()) for t in re.split(r"(\d+)", text) if t)


class Chapter:
    def __init__(self, path, novel, label, extra_title=""):
        self.path = path
        self.label = LEADING_CHAPTER_WORD.sub("", label.strip())
        extra = f": {extra_title}" if extra_title else ""
        m = NUM_RE.match(self.label)
        if m:
            parts = m.group("num").split(".")
            self.number = ".".join(str(int(p)) for p in parts)   # "01" -> "1"
            rest = m.group("rest").strip()
            if rest and rest[0] not in "([":                      # "12 - The Return" -> ": The Return"
                rest = rest.lstrip(SEPARATORS).strip()
                rest = f": {rest}" if rest else ""
            elif rest:                                            # "343 (Epilogue)" stays as is
                rest = f" {rest}"
            self.sort_key = (1, natural_key(self.label))
            self.title = f"Chapter {self.number}{rest}{extra}"
        else:  # words only, e.g. "Prologue", "Side Story 2"
            self.number = None
            first = self.label.lower()
            group = 0 if first.startswith(FRONT_WORDS) else 3 if first.startswith(BACK_WORDS) else 2
            self.sort_key = (group, natural_key(self.label))
            self.title = f"{self.label}{extra}"

        try:
            with open(path, encoding="utf-8-sig") as f:
                text = f.read().replace("\r\n", "\n").replace("\r", "\n")
        except (OSError, UnicodeDecodeError) as e:
            raise BookError(f"Can't read {os.path.basename(path)}: {e}")
        # Drop a leading "# ..." heading; the book adds its own. If the heading holds a real
        # chapter title (not just the file name again), use it.
        lines = text.lstrip("\n").split("\n")
        if lines and re.match(r"#\s", lines[0]):
            heading = lines[0].lstrip("#").strip()
            prefix = f"{novel} - "
            if novel and heading.startswith(prefix) and len(heading) > len(prefix):
                heading = heading[len(prefix):]
            stem = os.path.splitext(os.path.basename(path))[0]
            same = {self.label.lower(), f"chapter {self.label}".lower(), self.title.lower(), stem.lower()}
            repeats_name = stem.lower().endswith(heading.lower())   # "# <file name>" or its tail
            if heading and heading.lower() not in same and not repeats_name:
                if self.number and not re.search(r"\d", heading):
                    self.title = f"Chapter {self.number}: {heading}"   # "# The Beginning"
                else:
                    self.title = heading                                # "# Chapter 1: The Beginning"
            lines = lines[1:]
        self.markdown = "\n".join(lines).strip()
        self._html = None

    @property
    def html(self):
        """The chapter body as XHTML (converted on first use, so previews stay fast)."""
        if self._html is None:
            self._html = xml_safe_entities(markdown.markdown(self.markdown, output_format="xhtml"))
        return self._html


def format_to_regex(fmt):
    """Turn a name format like '{novel} - Chapter {chapter}' into a regex for the file name
    (without '.md'). '{Chapter|Ch}' matches either word. A separator right before {title}
    (' - ', ': ', '_' ...) is optional, so files without a title still match.
    're:<regex>' uses a regex directly; it needs a (?P<chapter>...) group."""
    fmt = fmt.strip()
    if fmt.lower().endswith(".md"):
        fmt = fmt[:-3]
    try:
        if fmt.startswith("re:"):
            rx = re.compile(fmt[3:], re.IGNORECASE)
        else:
            out, prev_sep = [], False
            for part in re.split(r"(\{[^{}]*\})", fmt):
                if part.startswith("{") and part.endswith("}"):
                    key = part[1:-1].strip()
                    if "|" in key:                                  # {Chapter|Ch|Chap}
                        words = sorted((w.strip() for w in key.split("|") if w.strip()), key=len, reverse=True)
                        alts = "|".join(r"\s*".join(map(re.escape, w.split())) for w in words)
                        out.append(f"(?:{alts}){NOT_LETTER}")
                        prev_sep = False
                        continue
                    key = key.lower()
                    if key not in PLACEHOLDERS:
                        raise BookError(f"Unknown placeholder {part} in the name format. Use {{novel}}, "
                                        "{chapter}, {title}, {*} or alternatives like {Chapter|Ch}.")
                    if key == "title" and prev_sep:
                        out[-1] = f"(?:{out[-1]})?"
                    out.append(PLACEHOLDERS[key])
                    prev_sep = False
                elif part:  # literal text; any run of spaces may be 0+ spaces; words end at a word end
                    words = re.split(r"\s+", part)
                    out.append(r"\s*".join(re.escape(w) + (NOT_LETTER if w[-1:].isalpha() else "")
                                           for w in words))
                    prev_sep = bool(TITLE_SEP.fullmatch(part))
            rx = re.compile("^" + "".join(out) + "$", re.IGNORECASE)
    except re.error as e:
        raise BookError(f"Invalid name format '{fmt}': {e}")
    if "chapter" not in rx.groupindex:
        raise BookError("The name format must contain {chapter} (or a (?P<chapter>...) group for re:).")
    return rx


def auto_split(stems):
    """Find the text shared by all names at the start/end; the part in between is the chapter."""
    if len(stems) < 2:
        return "", ""
    prefix = os.path.commonprefix(stems)
    prefix = re.sub(r"[\d.]*\d[\d.]*$", "", prefix)       # never cut into the chapter number
    suffix = os.path.commonprefix([s[::-1] for s in stems])[::-1]
    suffix = re.sub(r"^[\d.]*\d[\d.]*", "", suffix)
    shortest = min(len(s) for s in stems)
    if len(prefix) + len(suffix) >= shortest:
        suffix = ""
    return prefix, suffix


def novel_from_prefix(prefix):
    """'My Novel - Chapter ' -> 'My Novel'"""
    name = prefix.strip(SEPARATORS)
    name = CHAPTER_WORD_END.sub("", name).strip(NAME_TRIM)
    return re.sub(r"\s+", " ", name.replace("_", " ")).strip()


Collection = namedtuple("Collection", "novel chapters how skipped warnings extras")


def list_chapter_files(input_dir):
    return sorted(n for n in os.listdir(input_dir)
                  if n.lower().endswith(".md") and not n.startswith("."))


def collect_chapters(input_dir, novel=None, name_format=None, include_unmatched=False):
    """Find, parse and sort the chapter files. Returns a Collection; raises BookError.
    include_unmatched: keep files that don't fit name_format (e.g. "Prologue", "Afterword"),
    titled by their file name without the novel name."""
    if not os.path.isdir(input_dir):
        raise BookError(f"Folder not found: {input_dir}")
    names = list_chapter_files(input_dir)
    if not names:
        raise BookError(f"No .md files found in {input_dir}")
    stems = [n[:-3] for n in names]
    fallback_novel = os.path.basename(os.path.abspath(input_dir))

    # Without --name-format: use the classic "<Novel> - Chapter <x>" format if most files fit
    # (this also keeps several novels in one folder apart); otherwise auto-detect.
    if name_format is None:
        classic = format_to_regex(DEFAULT_FORMAT)
        if sum(1 for s in stems if classic.match(s)) * 2 > len(stems):
            name_format = DEFAULT_FORMAT

    groups, skipped = defaultdict(list), []
    if name_format:
        rx = format_to_regex(name_format)
        for name, stem in zip(names, stems):
            m = rx.match(stem)
            if not m or not (m.group("chapter") or "").strip():
                skipped.append(name)
                continue
            found = m.groupdict()
            key = (found.get("novel") or "").strip(NAME_TRIM)
            chapter = m.group("chapter")
            title = (found.get("title") or "").strip(NAME_TRIM)
            if title and not NUM_RE.match(chapter.strip()) and m.end("chapter") == m.start("title"):
                chapter, title = chapter + found["title"], ""   # "Prologue", not "P" + "rologue"
            groups[key].append((name, chapter.strip(" -_:#,"), title))
        how = f"name format \"{name_format}\""
    else:
        numbered = [s for s in stems if re.search(r"\d", s)]
        prefix, suffix = auto_split(numbered or stems)
        key = novel_from_prefix(prefix)
        raw_novel = prefix.strip(SEPARATORS)
        raw_novel = CHAPTER_WORD_END.sub("", raw_novel).strip(NAME_TRIM)
        for name, stem in zip(names, stems):
            if stem.startswith(prefix) and stem.endswith(suffix) and \
                    len(stem) > len(prefix) + len(suffix):
                label = stem[len(prefix):len(stem) - len(suffix)]
            elif raw_novel and stem.lower().startswith(raw_novel.lower()):
                label = stem[len(raw_novel):]          # e.g. "My Novel - Afterword"
            else:
                label = stem
            groups[key].append((name, label.strip(SEPARATORS) or stem, ""))
        shown = f"\"{prefix}<chapter>{suffix}\"" if prefix or suffix else "\"<chapter>\""
        how = f"auto-detected {shown}"

    extras = []
    if name_format and not groups:
        raise BookError(f"No file matches the pattern {name_format}")
    if skipped and include_unmatched and name_format:
        known = [n for n in groups if n] + ([novel] if novel else [])
        target = novel if novel is not None else (next(iter(groups)) if len(groups) == 1 else None)
        if target is not None:
            for name in skipped:
                label = name[:-3]
                for n in sorted(known, key=len, reverse=True):
                    if label.lower().startswith(n.lower()) and len(label) > len(n):
                        label = label[len(n):]
                        break
                groups[target].append((name, label.strip(SEPARATORS) or name[:-3], ""))
            extras, skipped = skipped, []
    if not groups:
        raise BookError(f"No chapter files matched {how} in {input_dir}.\n"
                        "Check the names with --list, or set the pattern with --name-format.")
    if novel is not None and novel not in groups:
        match = [n for n in groups if n.lower() == novel.strip().lower()]
        novel = match[0] if match else (None if len(groups) > 1 else next(iter(groups)))
        if novel is None:
            raise BookError("No chapters found for that novel. Novels in the folder:\n"
                            + "\n".join(f"   {n or '(no name)'}  ({len(v)} chapters)"
                                         for n, v in sorted(groups.items())))
    if novel is None:
        if len(groups) > 1:
            raise BookError("Several novels found; choose one with --novel:\n"
                            + "\n".join(f"   {n or '(no name)'}  ({len(v)} chapters)"
                                         for n, v in sorted(groups.items())))
        novel = next(iter(groups))
    other = sorted(f for n, items in groups.items() if n != novel for f, _, _ in items)

    chapters = [Chapter(os.path.join(input_dir, f), novel, label, title)
                for f, label, title in groups[novel]]
    chapters.sort(key=lambda c: c.sort_key)
    seen, warnings = defaultdict(list), []
    for c in chapters:
        seen[c.title.lower()].append(os.path.basename(c.path))
    for title, files in seen.items():
        if len(files) > 1:
            warnings.append(f"Duplicate chapter '{title}': {', '.join(files)}")
    if other:
        warnings.append(f"{len(other)} file(s) belong to other novels and were left out")
    return Collection(novel or fallback_novel, chapters, how, skipped, warnings, extras)


# ------------------------------------------------------------------ pattern from an example
MARKS = ("novel", "word", "number", "title")      # in the order they usually appear
MARK_TOKENS = {"novel": "{novel}", "number": "{chapter}", "title": "{title}"}


def _word_token(text):
    """'Chapter' -> 'Chapter';  'Chapter, Ch, Chap' -> '{Chapter|Ch|Chap}'"""
    words = [w.strip() for w in re.split(r"[,|/]", text) if w.strip()]
    return words[0] if len(words) == 1 else "{" + "|".join(words) + "}"


def build_format(example, marks, spans=None):
    """Build a name format from one example file name and the parts marked in it.

    marks: {"novel": "My Novel", "word": "Chapter" or "Chapter, Ch", "number": "01",
            "title": "The Beginning"}  (empty = not in the name; "number" is required)
    spans: optional {"novel": (start, end), ...} where a part was selected in the example.
    The first word of "word" must appear in the example; extra words are alternatives.
    Returns the format string; raises BookError if a part can't be found.
    """
    if example.lower().endswith(".md"):
        example = example[:-3]
    if not (marks.get("number") or "").strip():
        raise BookError("Mark the chapter number (Numbering) in the example.")
    if "{" in example or "}" in example:
        raise BookError("File names containing { or } aren't supported by the pattern builder.")
    spans = spans or {}
    found, pos = {}, 0
    for key in MARKS:
        text = (marks.get(key) or "").strip()
        if not text:
            continue
        needle = text
        if key == "word":   # any of the alternatives, preferring one at the marked spot / longest
            words = sorted((w.strip() for w in re.split(r"[,|/]", text) if w.strip()), key=len, reverse=True)
            span = spans.get(key)
            picked = [w for w in words if span and example[span[0]:span[1]].strip().lower() == w.lower()]
            picked = picked or [w for w in words if re.search(rf"(?<![^\W\d_]){re.escape(w.lower())}{NOT_LETTER}",
                                                               example.lower())]
            needle = picked[0] if picked else words[0]
        span = spans.get(key)
        if span and example[span[0]:span[1]].strip().lower() == needle.lower():
            start = span[0] + (len(example[span[0]:span[1]]) - len(example[span[0]:span[1]].lstrip()))
        else:
            pat = re.escape(needle.lower())
            if key == "word":
                pat = rf"(?<![^\W\d_]){pat}{NOT_LETTER}"
            if key == "number" and needle[:1].isdigit():
                pat = rf"(?<!\d){pat}(?!\d)"        # "1" shouldn't match inside "10"
            hit = re.compile(pat).search(example.lower(), pos) or re.compile(pat).search(example.lower())
            start = hit.start() if hit else -1
        if start < 0:
            label = {"novel": "Novel title", "word": "Chapter", "number": "Numbering",
                     "title": "Chapter title"}[key]
            raise BookError(f"{label} '{needle}' isn't in the example file name.")
        found[key] = (start, start + len(needle), text)
        pos = start + len(needle)

    ordered = sorted(found.items(), key=lambda kv: kv[1][0])
    for (k1, (s1, e1, _)), (k2, (s2, e2, _)) in zip(ordered, ordered[1:]):
        if s2 < e1:
            raise BookError(f"The marked parts '{example[s1:e1]}' and '{example[s2:e2]}' overlap.")

    out, cursor = [], 0
    for key, (start, end, text) in ordered:
        out.append(example[cursor:start])                 # literal text between parts
        out.append(_word_token(text) if key == "word" else MARK_TOKENS[key])
        cursor = end
    rest = example[cursor:]
    # "(Side story 1)" etc. right after the number belongs to the chapter; let other files vary there
    if ordered[-1][0] == "number" and re.fullmatch(r"\s*[(\[].*[)\]]\s*", rest):
        rest = ""
    out.append(rest)
    return "".join(out)


def guess_marks(example, stems):
    """Guess the parts of an example file name, using what all file names share.
    Returns (marks, spans) in the form build_format() takes."""
    if example.lower().endswith(".md"):
        example = example[:-3]
    marks, spans = dict.fromkeys(MARKS, ""), {}
    numbered = [s for s in stems if re.search(r"\d", s)]
    prefix, suffix = auto_split(numbered or stems)
    if not example.startswith(prefix) or not example.endswith(suffix):
        prefix, suffix = "", ""
    if not prefix:   # no shared start: take the text before the first number
        m = re.match(r"^(\D*)", example)
        prefix = m.group(1) if m and re.search(r"\d", example) else ""

    def mark(key, start, end):
        text = example[start:end]
        lead = len(text) - len(text.lstrip(NAME_TRIM))
        text = text.strip(NAME_TRIM) if key == "novel" else text.strip()
        if text:
            start += lead if key == "novel" else len(example[start:end]) - len(example[start:end].lstrip())
            marks[key], spans[key] = text, (start, start + len(text))

    head_end = len(prefix.rstrip(SEPARATORS))
    m = re.search(r"(?:^|(?<=[\s_.\-]))(chapter|chap|ch|episode|ep|part|pt|c)$",
                  example[:head_end], re.IGNORECASE)
    if m:
        mark("word", m.start(1), m.end(1))
        head_end = m.start(1)
    mark("novel", 0, head_end)
    m = re.compile(r"\s*(?:(chapter|chap|ch|episode|ep|c)[\s_.#:\-]*)?(\d+(?:\.\d+)*)(.*)$", re.IGNORECASE
                   ).match(example, len(prefix), len(example) - len(suffix))
    if m:
        if m.group(1) and not marks["word"]:
            mark("word", m.start(1), m.end(1))
        mark("number", m.start(2), m.end(2))
        rest = m.group(3)
        if rest.strip() and rest.strip()[0] not in "([":
            offset = m.start(3) + (len(rest) - len(rest.lstrip(SEPARATORS)))
            mark("title", offset, m.end(3))
    if marks["word"]:   # other files may use other words at the same spot ("Ch", "Chap" ...)
        start = spans["word"][0]
        lead = example[:start]
        used = {marks["word"].lower(): marks["word"]}
        for stem in stems:
            if stem[:start].lower() == lead.lower():
                w = re.match(r"(chapter|chap|ch|episode|ep|c)(?![^\W\d_])", stem[start:], re.IGNORECASE)
                if w:
                    used.setdefault(w.group(1).lower(), w.group(1))
        if len(used) > 1:
            others = sorted((v for k, v in used.items() if k != marks["word"].lower()), key=len, reverse=True)
            marks["word"] = ", ".join([marks["word"]] + others)
    return marks, spans


# ------------------------------------------------------------------ cover
COVER_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".jxr", ".pnm")


def clean_path(text):
    """Accept paths typed, pasted or dragged into Terminal ('quoted' or with escaped spaces)."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1]
    else:
        text = re.sub(r"\\(.)", r"\1", text)
    return os.path.abspath(os.path.expanduser(text))


def find_default_cover(*folders):
    for folder in folders:
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            stem, ext = os.path.splitext(name)
            if stem.lower() == "cover" and ext.lower() in COVER_EXTS:
                return os.path.join(folder, name)
    return ""


def convert_to_jpeg(path):
    """Convert an image to JPEG bytes with Pillow, or macOS's built-in `sips`. None if neither works."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            out = io.BytesIO()
            im.convert("RGB").save(out, "JPEG", quality=92)
            return out.getvalue()
    except Exception:
        pass
    if sys.platform == "darwin":
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "cover.jpg")
            result = subprocess.run(["sips", "-s", "format", "jpeg", path, "--out", target],
                                    capture_output=True)
            if result.returncode == 0 and os.path.isfile(target):
                with open(target, "rb") as f:
                    return f.read()
    return None


def load_cover(path):
    """Read the cover image; JPG/PNG are kept as-is, other formats are converted to JPG."""
    try:
        import pymupdf
    except ImportError:
        raise BookError("Missing package 'pymupdf' (needed for the cover). Run ./setup.sh (or: pip install pymupdf)")
    ext = os.path.splitext(path)[1].lower()
    try:
        pix = pymupdf.Pixmap(path)
    except Exception:
        data = convert_to_jpeg(path)        # e.g. WebP/HEIC: not readable by PyMuPDF
        if data is None:
            raise BookError(f"Can't read cover image: {path}\nPlease convert it to JPG or PNG.")
        pix = pymupdf.Pixmap(data)
        return {"path": path, "data": data, "ext": "jpg", "media_type": "image/jpeg",
                "width": pix.width, "height": pix.height}
    if ext in (".jpg", ".jpeg", ".png"):
        with open(path, "rb") as f:
            data = f.read()
        ext, media_type = ("png", "image/png") if ext == ".png" else ("jpg", "image/jpeg")
    else:
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        if pix.colorspace is None or pix.colorspace.n != 3:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        data, ext, media_type = pix.tobytes("jpg", jpg_quality=92), "jpg", "image/jpeg"
    return {"path": path, "data": data, "ext": ext, "media_type": media_type,
            "width": pix.width, "height": pix.height}


# ------------------------------------------------------------------ EPUB
EPUB_CSS = """
body { font-family: serif; line-height: 1.5; margin: 0 4%; }
p { margin: 0 0 0.8em 0; text-indent: 0; }
h1.chapter { text-align: center; font-size: 1.5em; margin: 1.5em 0 1.2em 0; page-break-before: always; }
.titlepage { text-align: center; margin-top: 20%; }
.titlepage h1 { font-size: 2em; margin-bottom: 0.8em; }
.titlepage .authors { font-size: 1.2em; margin-bottom: 2em; }
.titlepage .meta { margin: 0.3em 0; }
nav ol { list-style: none; padding-left: 0; }
nav li { margin: 0.25em 0; }
"""


def xhtml_page(title, body, lang, extra_ns=""):
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml"{extra_ns} xml:lang="{lang}" lang="{lang}">\n'
            f'<head><meta charset="utf-8"/><title>{esc(title)}</title>'
            f'<link rel="stylesheet" type="text/css" href="../style.css"/></head>\n'
            f'<body>\n{body}\n</body>\n</html>\n')


def title_page_html(book, chapters):
    rows = []
    if book["series"]:
        s = book["series"] + (f" (Book {book['series_index']})" if book["series_index"] else "")
        rows.append(f'<p class="meta"><b>Series:</b> {esc(s)}</p>')
    if book["status"]:
        rows.append(f'<p class="meta"><b>Status:</b> {esc(book["status"])}</p>')
    rows.append(f'<p class="meta"><b>Chapters:</b> {len(chapters)}</p>')
    return (f'<div class="titlepage"><h1>{esc(book["title"])}</h1>'
            f'<p class="authors">by {esc(", ".join(book["authors"]))}</p>{"".join(rows)}</div>')


def build_epub(book, chapters, out_path, cover=None):
    lang = book["lang"]
    book_id = "urn:uuid:" + str(uuid.uuid5(uuid.NAMESPACE_URL, book["title"] + "|" + "|".join(book["authors"])))
    modified = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    files = []  # (zip path, content)

    files.append(("META-INF/container.xml",
                  '<?xml version="1.0" encoding="utf-8"?>\n'
                  '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                  '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                  '</rootfiles></container>\n'))
    files.append(("OEBPS/style.css", EPUB_CSS))
    files.append(("OEBPS/text/title.xhtml", xhtml_page(book["title"], title_page_html(book, chapters), lang)))
    if cover:
        cover_name = f"cover.{cover['ext']}"
        w, h = cover["width"], cover["height"]
        files.append((f"OEBPS/images/{cover_name}", cover["data"]))
        files.append(("OEBPS/text/cover.xhtml",
                      '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
                      f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
                      f'xml:lang="{lang}" lang="{lang}">\n<head><meta charset="utf-8"/><title>Cover</title>'
                      '<style type="text/css">html, body { margin: 0; padding: 0; height: 100%; text-align: center; }'
                      ' svg { display: block; width: 100%; height: 100%; }</style></head>\n'
                      '<body epub:type="cover"><div>'
                      '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                      f'version="1.1" width="100%" height="100%" viewBox="0 0 {w} {h}" '
                      'preserveAspectRatio="xMidYMid meet">'
                      f'<image width="{w}" height="{h}" xlink:href="../images/{cover_name}"/></svg>'
                      '</div></body>\n</html>\n'))

    names = [f"ch{i:04d}.xhtml" for i in range(1, len(chapters) + 1)]
    for name, ch in zip(names, chapters):
        body = f'<h1 class="chapter">{esc(ch.title)}</h1>\n{ch.html}'
        files.append((f"OEBPS/text/{name}", xhtml_page(ch.title, body, lang)))

    # EPUB3 navigation document (also shown as the visible Contents page)
    items = "\n".join(f'<li><a href="{n}">{esc(c.title)}</a></li>' for n, c in zip(names, chapters))
    nav = (f'<nav epub:type="toc" id="toc"><h1>Contents</h1><ol>\n{items}\n</ol></nav>\n'
           f'<nav epub:type="landmarks" hidden="hidden"><ol>'
           + ('<li><a epub:type="cover" href="cover.xhtml">Cover</a></li>' if cover else '') +
           f'<li><a epub:type="titlepage" href="title.xhtml">Title Page</a></li>'
           f'<li><a epub:type="toc" href="nav.xhtml">Contents</a></li>'
           f'<li><a epub:type="bodymatter" href="{names[0]}">Start</a></li></ol></nav>')
    files.append(("OEBPS/text/nav.xhtml",
                  xhtml_page("Contents", nav, lang, ' xmlns:epub="http://www.idpf.org/2007/ops"')))

    # EPUB2 NCX (for older readers / Kindle conversion)
    points = "\n".join(
        f'<navPoint id="np{i}" playOrder="{i}"><navLabel><text>{esc(c.title)}</text></navLabel>'
        f'<content src="text/{n}"/></navPoint>'
        for i, (n, c) in enumerate(zip(names, chapters), start=1))
    files.append(("OEBPS/toc.ncx",
                  '<?xml version="1.0" encoding="utf-8"?>\n'
                  '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
                  f'<head><meta name="dtb:uid" content="{book_id}"/><meta name="dtb:depth" content="1"/>'
                  '<meta name="dtb:totalPageCount" content="0"/><meta name="dtb:maxPageNumber" content="0"/></head>'
                  f'<docTitle><text>{esc(book["title"])}</text></docTitle>\n<navMap>\n{points}\n</navMap></ncx>\n'))

    # Package document
    meta = [f'<dc:identifier id="bookid">{book_id}</dc:identifier>',
            f'<dc:title>{esc(book["title"])}</dc:title>',
            f'<dc:language>{esc(lang)}</dc:language>',
            f'<meta property="dcterms:modified">{modified}</meta>']
    if cover:
        meta.append('<meta name="cover" content="cover-image"/>')
    for i, a in enumerate(book["authors"], start=1):
        meta.append(f'<dc:creator id="creator{i}">{esc(a)}</dc:creator>'
                    f'<meta refines="#creator{i}" property="role" scheme="marc:relators">aut</meta>')
    if book["series"]:
        meta.append(f'<meta property="belongs-to-collection" id="series">{esc(book["series"])}</meta>'
                    '<meta refines="#series" property="collection-type">series</meta>')
        meta.append(f'<meta name="calibre:series" content="{esc(book["series"])}"/>')
        if book["series_index"]:
            meta.append(f'<meta refines="#series" property="group-position">{esc(book["series_index"])}</meta>'
                        f'<meta name="calibre:series_index" content="{esc(book["series_index"])}"/>')
    desc = []
    if book["status"]:
        desc.append(f"Status: {book['status']}")
        meta.append(f'<dc:subject>{esc(book["status"])}</dc:subject>')
    desc.append(f"{len(chapters)} chapters ({chapters[0].title} – {chapters[-1].title})")
    meta.append(f'<dc:description>{esc(". ".join(desc))}</dc:description>')

    manifest = ['<item id="nav" href="text/nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
                '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
                '<item id="css" href="style.css" media-type="text/css"/>',
                '<item id="title" href="text/title.xhtml" media-type="application/xhtml+xml"/>']
    manifest += [f'<item id="c{i}" href="text/{n}" media-type="application/xhtml+xml"/>'
                 for i, n in enumerate(names, start=1)]
    spine = ['<itemref idref="title"/>', '<itemref idref="nav"/>']
    guide = ""
    if cover:
        manifest += [f'<item id="cover-image" href="images/{cover_name}" media-type="{cover["media_type"]}" '
                     'properties="cover-image"/>',
                     '<item id="cover" href="text/cover.xhtml" media-type="application/xhtml+xml" properties="svg"/>']
        spine.insert(0, '<itemref idref="cover"/>')
        guide = '<guide><reference type="cover" title="Cover" href="text/cover.xhtml"/></guide>\n'

    spine += [f'<itemref idref="c{i}"/>' for i in range(1, len(names) + 1)]
    opf = ('<?xml version="1.0" encoding="utf-8"?>\n'
           f'<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="{lang}">\n'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">\n'
           + "\n".join(meta) + "\n</metadata>\n<manifest>\n" + "\n".join(manifest)
           + '\n</manifest>\n<spine toc="ncx">\n' + "\n".join(spine) + "\n</spine>\n" + guide + "</package>\n")
    files.append(("OEBPS/content.opf", opf))

    with zipfile.ZipFile(out_path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for name, content in files:
            z.writestr(name, content, compress_type=zipfile.ZIP_DEFLATED)


# ------------------------------------------------------------------ PDF
PDF_CSS = """
body { font-family: serif; font-size: 11pt; }
p { margin: 0 0 0.55em 0; text-align: justify; }
h1 { font-size: 16pt; text-align: center; margin: 0.5em 0 1.2em 0; }
.titlepage { text-align: center; }
.titlepage h1 { font-size: 22pt; margin: 4em 0 0.6em 0; }
.titlepage .authors { font-size: 13pt; margin-bottom: 2.5em; text-align: center; }
.titlepage .meta { text-align: center; margin: 0.2em 0; }
table.toc { width: 100%; border-collapse: collapse; }
table.toc td { padding: 2pt 0; vertical-align: top; }
table.toc td.pg { text-align: right; padding-left: 12pt; }
"""


def build_pdf(book, chapters, out_path, paper, cover=None):
    try:
        import pymupdf
    except ImportError:
        raise BookError("Missing package 'pymupdf' (needed for PDF). Run ./setup.sh (or: pip install pymupdf)")

    page_rect = pymupdf.paper_rect(paper)
    offset = 1 if cover else 0          # the cover takes the first page
    mx, my = page_rect.width * 0.11, page_rect.height * 0.08
    where = page_rect + (mx, my, -mx, -my)

    def write_story(writer, markup, on_page=None):
        """Lay out one HTML story on fresh pages; returns number of pages used."""
        story = pymupdf.Story(markup, user_css=PDF_CSS)
        pages, more = 0, True
        while more:
            device = writer.begin_page(page_rect)
            more, _ = story.place(where)
            if on_page:
                story.element_positions(on_page, {"page_no": pages})
            story.draw(device)
            writer.end_page()
            pages += 1
        return pages

    # 1) Body: every chapter starts on a new page; remember where.
    print("  laying out chapters...")
    body_buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(body_buf)
    starts, total = [], 0
    for ch in chapters:
        starts.append(total)
        total += write_story(writer, f"<h1>{esc(ch.title)}</h1>\n{ch.html}")
    writer.close()

    # 2) Front matter: title page + contents. Lay out until the page count is stable.
    def front_matter(front_pages):
        rows = "\n".join(
            f'<tr id="toc{i}"><td>{esc(c.title)}</td><td class="pg">{offset + front_pages + s + 1}</td></tr>'
            for i, (c, s) in enumerate(zip(chapters, starts)))
        entries = f'<table class="toc">{rows}</table>'
        positions = {}

        def on_page(pos):
            if pos.id and pos.id.startswith("toc") and pos.open_close & 1:
                positions[int(pos.id[3:])] = (pos.page_no, pymupdf.Rect(pos.rect))

        buf = io.BytesIO()
        w = pymupdf.DocumentWriter(buf)
        n = write_story(w, title_page_html(book, chapters))
        toc_start = n
        n += write_story(w, f"<h1>Contents</h1>\n{entries}",
                         lambda pos: on_page(pos) if pos.id else None)
        w.close()
        return buf, n, toc_start, positions

    front_pages = 2
    for _ in range(5):
        buf, n, toc_start, positions = front_matter(front_pages)
        if n == front_pages:
            break
        front_pages = n

    # 3) Merge, add links, bookmarks, page numbers, metadata.
    doc = pymupdf.open()
    if cover:  # full-bleed cover page: paper width, height following the image's proportions
        height = page_rect.width * cover["height"] / cover["width"]
        cover_page = doc.new_page(width=page_rect.width, height=height)
        cover_page.insert_image(cover_page.rect, stream=cover["data"])
    doc.insert_pdf(pymupdf.open("pdf", buf.getvalue()))
    doc.insert_pdf(pymupdf.open("pdf", body_buf.getvalue()))
    for i, (pno, rect) in positions.items():
        doc[offset + toc_start + pno].insert_link({"kind": pymupdf.LINK_GOTO, "from": rect,
                                                   "page": offset + front_pages + starts[i],
                                                   "to": pymupdf.Point(0, 0)})
    outline = [[1, "Cover", 1]] if cover else []
    outline += [[1, "Title Page", offset + 1], [1, "Contents", offset + toc_start + 1]]
    outline += [[1, c.title, offset + front_pages + s + 1] for c, s in zip(chapters, starts)]
    doc.set_toc(outline)
    for pno in range(1 + offset, doc.page_count):
        page = doc[pno]
        label = str(pno + 1)
        width = pymupdf.get_text_length(label, fontname="helv", fontsize=9)
        page.insert_text(((page_rect.width - width) / 2, page_rect.height - my / 2),
                         label, fontname="helv", fontsize=9, color=(0.4, 0.4, 0.4))
    keywords = [f"Status: {book['status']}"] if book["status"] else []
    doc.set_metadata({"title": book["title"], "author": ", ".join(book["authors"]),
                      "subject": f"Series: {book['series']}" if book["series"] else "",
                      "keywords": "; ".join(keywords), "creator": "md2book.py"})
    print("  embedding fonts...")
    doc.subset_fonts()
    doc.save(out_path, garbage=3, deflate=True)
    return doc.page_count


# ------------------------------------------------------------------ main
def ask(prompt, default=""):
    if not sys.stdin.isatty():
        return default
    suffix = f" [{default}]" if default else ""
    value = input(f"{prompt}{suffix}: ").strip()
    return value or default


def split_authors(values):
    authors = []
    for v in values:
        authors += [a.strip() for a in re.split(r"[;,]|\s&\s", v) if a.strip()]
    return authors


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    p = argparse.ArgumentParser(description="Merge chapter .md files into EPUB/PDF with a table of contents.")
    p.add_argument("input_dir", nargs="?", default=os.path.join(here, "raw"),
                   help="folder with the chapter .md files (default: raw/ next to this script)")
    p.add_argument("-t", "--title", help="book title (default: novel name from the file names)")
    p.add_argument("-a", "--author", action="append", default=[],
                   help="author; repeat, or separate several with commas")
    p.add_argument("-s", "--series", help="series name")
    p.add_argument("--series-index", help="number of this book in the series (optional)")
    p.add_argument("--status", help="e.g. Completed, Ongoing, Hiatus")
    p.add_argument("-c", "--cover", help="cover image (JPG/PNG recommended)")
    p.add_argument("--no-cover", action="store_true", help="don't use or ask for a cover image")
    p.add_argument("-n", "--name-format",
                   help='how chapter files are named, e.g. "{novel} - Chapter {chapter}" or '
                        '"{chapter} - {title}" ({*} = ignore); default: auto-detect')
    p.add_argument("-u", "--include-unmatched", action="store_true",
                   help="with --name-format: keep files that don't match (e.g. Prologue, Afterword)")
    p.add_argument("-l", "--list", action="store_true",
                   help="only show the detected chapter order and titles, then stop")
    p.add_argument("--novel", help="which novel to use if the folder has several")
    p.add_argument("-o", "--output-dir", default=here, help="where to write the files (default: script folder)")
    p.add_argument("-f", "--format", choices=["both", "epub", "pdf"], default="both")
    p.add_argument("--paper", default="a5", help="PDF page size: a5 (default), a4, letter, ...")
    p.add_argument("--lang", default="en", help="book language code (default: en)")
    args = p.parse_args()

    found = collect_chapters(args.input_dir, args.novel, args.name_format, args.include_unmatched)
    novel, chapters, how = found.novel, found.chapters, found.how
    if found.skipped:
        print(f"Skipping {len(found.skipped)} file(s) that don't match {how}:")
        for name in found.skipped:
            print(f"   {name}")
    for w in found.warnings:
        print(f"Warning: {w}")
    print(f"Found {len(chapters)} chapters of '{novel}' using {how} "
          f"({chapters[0].title} … {chapters[-1].title})\n")
    if args.list:
        width = max(len(c.title) for c in chapters)
        for i, c in enumerate(chapters, start=1):
            print(f"{i:>4}. {c.title:<{width}}  <- {os.path.basename(c.path)}")
        return

    title = args.title or ask("Title", novel)
    authors = split_authors(args.author) or split_authors([ask("Author(s), comma-separated", "Unknown")])
    series = args.series if args.series is not None else ask("Series (optional)")
    status = args.status if args.status is not None else ask("Status (e.g. Completed/Ongoing, optional)")
    cover = None
    if not args.no_cover:
        if args.cover:
            cover_path = clean_path(args.cover)
            if not os.path.isfile(cover_path):
                raise BookError(f"Cover image not found: {cover_path}")
        else:
            cover_path = ""
            default = find_default_cover(here, args.input_dir)
            for _ in range(3):
                answer = ask("Cover image (optional; drag the file here)", default)
                if not answer:
                    break
                candidate = clean_path(answer)
                if os.path.isfile(candidate):
                    cover_path = candidate
                    break
                print(f"  Not found: {candidate}")
        if cover_path:
            cover = load_cover(cover_path)
            print(f"Cover: {cover_path} ({cover['width']}×{cover['height']})")
    book = {"title": title, "authors": authors or ["Unknown"], "series": series,
            "series_index": args.series_index, "status": status, "lang": args.lang}

    os.makedirs(args.output_dir, exist_ok=True)
    base = os.path.join(args.output_dir, sanitize_filename(title))
    if args.format in ("both", "epub"):
        print(f"\nWriting EPUB...")
        build_epub(book, chapters, base + ".epub", cover)
        print(f"  ✔ {base}.epub")
    if args.format in ("both", "pdf"):
        print(f"\nWriting PDF ({args.paper.upper()})...")
        pages = build_pdf(book, chapters, base + ".pdf", args.paper, cover)
        print(f"  ✔ {base}.pdf ({pages} pages)")


if __name__ == "__main__":
    try:
        main()
    except BookError as e:
        sys.exit(str(e))
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
