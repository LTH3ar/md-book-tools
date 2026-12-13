#!/usr/bin/env python3
"""Merge chapter Markdown files into an EPUB and/or PDF, with a table of contents.

Expected file names:  <Novel name> - Chapter <number and/or words>.md
    e.g.  My Novel - Chapter 01.md
          My Novel - Chapter 320.2 (Side story 1).md
          My Novel - Chapter 343 (Epilogue).md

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
from collections import defaultdict

try:
    import markdown
except ImportError:
    sys.exit("Missing package 'markdown'. Run ./setup.sh (or: pip install markdown pymupdf)")

FILE_RE = re.compile(r"^(?P<novel>.+) - Chapter (?P<label>.+)\.md$", re.IGNORECASE)
NUM_RE = re.compile(r"^(?P<num>\d+(?:\.\d+)*)\s*(?P<rest>.*)$")
FRONT_WORDS = ("prologue", "prolog", "preface", "foreword", "introduction", "intro")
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


class Chapter:
    def __init__(self, path, novel, label):
        self.path = path
        self.label = label.strip()
        m = NUM_RE.match(self.label)
        if m:
            parts = m.group("num").split(".")
            self.number = ".".join(str(int(p)) for p in parts)   # "01" -> "1"
            rest = m.group("rest").strip()
            self.sort_key = (1, tuple(int(p) for p in parts), rest.lower())
            self.title = f"Chapter {self.number}" + (f" {rest}" if rest else "")
        else:  # words only, e.g. "Prologue"
            self.number = None
            first = self.label.lower()
            self.sort_key = (0 if first.startswith(FRONT_WORDS) else 2, (), first)
            self.title = self.label if first.startswith(FRONT_WORDS) else f"Chapter {self.label}"

        with open(path, encoding="utf-8-sig") as f:
            text = f.read().replace("\r\n", "\n").replace("\r", "\n")
        # Drop the leading "# <Novel> - Chapter X" heading; the book adds its own.
        lines = text.lstrip("\n").split("\n")
        if lines and re.match(r"#\s", lines[0]):
            heading = lines[0].lstrip("#").strip()
            prefix = f"{novel} - "
            if heading.startswith(prefix) and len(heading) > len(prefix):
                heading = heading[len(prefix):]
            if heading and heading.lower() != self.label.lower() and \
                    heading.lower() != f"chapter {self.label}".lower():
                self.title = heading          # heading has a better/longer title
            lines = lines[1:]
        self.markdown = "\n".join(lines).strip()
        self.html = xml_safe_entities(markdown.markdown(self.markdown, output_format="xhtml"))


def collect_chapters(input_dir, novel=None):
    groups, skipped = defaultdict(list), []
    for name in os.listdir(input_dir):
        if not name.lower().endswith(".md"):
            continue
        m = FILE_RE.match(name)
        if not m:
            skipped.append(name)
            continue
        groups[m.group("novel").strip()].append((name, m.group("label")))
    if skipped:
        print(f"Skipping {len(skipped)} file(s) not named '<Novel> - Chapter <x>.md':")
        for s in sorted(skipped):
            print(f"   {s}")
    if not groups:
        sys.exit(f"No chapter files found in {input_dir}")
    if novel is None:
        if len(groups) > 1:
            print("Several novels found; choose one with --novel:")
            for n, items in sorted(groups.items()):
                print(f"   {n}  ({len(items)} chapters)")
            sys.exit(1)
        novel = next(iter(groups))
    elif novel not in groups:
        sys.exit(f"No chapters found for novel: {novel}")

    chapters = [Chapter(os.path.join(input_dir, f), novel, label) for f, label in groups[novel]]
    chapters.sort(key=lambda c: c.sort_key)
    seen = defaultdict(list)
    for c in chapters:
        seen[c.title.lower()].append(os.path.basename(c.path))
    for title, files in seen.items():
        if len(files) > 1:
            print(f"Warning: duplicate chapter '{title}': {files}")
    return novel, chapters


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
        sys.exit("Missing package 'pymupdf' (needed for the cover). Run ./setup.sh (or: pip install pymupdf)")
    ext = os.path.splitext(path)[1].lower()
    try:
        pix = pymupdf.Pixmap(path)
    except Exception:
        data = convert_to_jpeg(path)        # e.g. WebP/HEIC: not readable by PyMuPDF
        if data is None:
            sys.exit(f"Can't read cover image: {path}\nPlease convert it to JPG or PNG.")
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
        sys.exit("Missing package 'pymupdf' (needed for PDF). Run ./setup.sh (or: pip install pymupdf)")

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
    p.add_argument("--novel", help="which novel to use if the folder has several")
    p.add_argument("-o", "--output-dir", default=here, help="where to write the files (default: script folder)")
    p.add_argument("-f", "--format", choices=["both", "epub", "pdf"], default="both")
    p.add_argument("--paper", default="a5", help="PDF page size: a5 (default), a4, letter, ...")
    p.add_argument("--lang", default="en", help="book language code (default: en)")
    args = p.parse_args()

    if not os.path.isdir(args.input_dir):
        sys.exit(f"Input folder not found: {args.input_dir}")
    novel, chapters = collect_chapters(args.input_dir, args.novel)
    print(f"Found {len(chapters)} chapters of '{novel}' "
          f"({chapters[0].title} … {chapters[-1].title})\n")

    title = args.title or ask("Title", novel)
    authors = split_authors(args.author) or split_authors([ask("Author(s), comma-separated", "Unknown")])
    series = args.series if args.series is not None else ask("Series (optional)")
    status = args.status if args.status is not None else ask("Status (e.g. Completed/Ongoing, optional)")
    cover = None
    if not args.no_cover:
        if args.cover:
            cover_path = clean_path(args.cover)
            if not os.path.isfile(cover_path):
                sys.exit(f"Cover image not found: {cover_path}")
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
    main()
