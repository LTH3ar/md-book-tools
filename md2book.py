#!/usr/bin/env python3
"""Merge chapter files into an EPUB and a PDF, each with a cover and a table of contents.

Each .md file in the folder is one chapter. Its first line "# ..." is the chapter title;
the rest is the text (plain text, e.g. copied from a web page; blank lines split paragraphs).
Files are sorted by name, numbers counted as numbers (2 before 10); files named Prologue,
Preface ... come first and Epilogue, Afterword ... last.

Text that all chapter titles start with (e.g. "My Novel - ") is left out of the table of
contents and used as the book title.

Usage:
    python3 md2book.py [folder] [-c cover.jpg] [-t "Book title"] [-o output_folder]

Author, series etc. can be added afterwards in Calibre.
Requires: pymupdf  ->  run ./setup.sh
"""
import argparse
import html
import io
import os
import re
import sys
import uuid
import zipfile
from datetime import datetime, timezone

FRONT_WORDS = ("prologue", "prolog", "preface", "foreword", "introduction")
BACK_WORDS = ("epilogue", "afterword", "postscript")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic")


class BookError(Exception):
    pass


def esc(text):
    return html.escape(text, quote=True)


def safe_filename(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "", name)
    return re.sub(r"\s+", " ", name).strip().rstrip(".")[:200] or "book"


# ------------------------------------------------------------------ chapters
def sort_key(filename):
    stem = os.path.splitext(filename)[0].lower()
    group = 1
    if any(w in stem for w in FRONT_WORDS):
        group = 0
    elif any(w in stem for w in BACK_WORDS):
        group = 2
    natural = tuple((0, int(t)) if t.isdigit() else (1, t) for t in re.split(r"(\d+)", stem) if t)
    return group, natural


def text_to_html(text):
    """Plain text -> <p> paragraphs. Blank lines split paragraphs; single line breaks are kept."""
    paragraphs = re.split(r"\n\s*\n", text.strip())
    return "\n".join("<p>" + "<br/>".join(esc(line.strip()) for line in p.split("\n")) + "</p>"
                     for p in paragraphs if p.strip())


def read_chapters(folder):
    files = sorted((f for f in os.listdir(folder) if f.lower().endswith(".md") and not f.startswith(".")),
                   key=sort_key)
    if not files:
        raise BookError(f"No .md files in {folder}")
    chapters = []
    for f in files:
        try:
            with open(os.path.join(folder, f), encoding="utf-8-sig") as fh:
                text = fh.read().replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        except (OSError, UnicodeDecodeError) as e:
            raise BookError(f"Can't read {f}: {e}")
        first, _, rest = text.partition("\n")
        if first.startswith("#"):
            title, body = first.lstrip("#").strip(), rest
        else:
            title, body = "", text
        chapters.append({"file": f, "title": title or os.path.splitext(f)[0], "html": text_to_html(body)})
    return chapters


def shared_prefix(titles):
    """Text all titles start with, up to the last ' - ' / ': ' / ' | ' in it ('' if none)."""
    if len(titles) < 2:
        return ""
    common = os.path.commonprefix(titles)
    cut = max((common.rfind(sep) + len(sep) for sep in (" - ", " – ", " — ", ": ", " | ") if sep in common),
              default=0)
    return common[:cut]


# ------------------------------------------------------------------ cover
def find_cover(*folders):
    for folder in folders:
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            stem, ext = os.path.splitext(name)
            if stem.lower() == "cover" and ext.lower() in IMAGE_EXTS:
                return os.path.join(folder, name)
    return None


def load_cover(path):
    """Read the cover; JPG/PNG are used as is, other formats are converted to JPG."""
    import pymupdf
    ext = os.path.splitext(path)[1].lower()
    try:
        pix = pymupdf.Pixmap(path)
        if ext in (".jpg", ".jpeg", ".png"):
            with open(path, "rb") as f:
                data = f.read()
        else:
            if pix.alpha:
                pix = pymupdf.Pixmap(pix, 0)
            if pix.colorspace is None or pix.colorspace.n != 3:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            data, ext = pix.tobytes("jpg", jpg_quality=92), ".jpg"
    except Exception:
        data, ext = convert_with_sips(path), ".jpg"      # WebP/HEIC on macOS
        if data is None:
            raise BookError(f"Can't read the cover image {path}. Please use a JPG or PNG file.")
        pix = pymupdf.Pixmap(data)
    png = ext == ".png"
    return {"data": data, "ext": "png" if png else "jpg", "type": "image/png" if png else "image/jpeg",
            "width": pix.width, "height": pix.height}


def convert_with_sips(path):
    if sys.platform != "darwin":
        return None
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "cover.jpg")
        if subprocess.run(["sips", "-s", "format", "jpeg", path, "--out", out], capture_output=True).returncode == 0:
            with open(out, "rb") as f:
                return f.read()
    return None


# ------------------------------------------------------------------ EPUB
EPUB_CSS = """body { font-family: serif; line-height: 1.5; margin: 0 4%; }
p { margin: 0 0 0.8em 0; }
h1 { text-align: center; font-size: 1.5em; margin: 1.5em 0 1.2em 0; }
nav ol { list-style: none; padding-left: 0; }
nav li { margin: 0.25em 0; }
"""


def xhtml(title, body, extra=""):
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"{extra}>\n'
            f'<head><meta charset="utf-8"/><title>{esc(title)}</title>'
            '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
            f'<body>\n{body}\n</body>\n</html>\n')


def build_epub(title, chapters, cover, path):
    book_id = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, title)}"
    names = [f"ch{i:04d}.xhtml" for i in range(1, len(chapters) + 1)]
    files = {"style.css": EPUB_CSS}
    manifest = ['<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
                '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
                '<item id="css" href="style.css" media-type="text/css"/>']
    spine, meta, guide = [], [], ""
    if cover:
        img = f"cover.{cover['ext']}"
        files[img] = cover["data"]
        w, h = cover["width"], cover["height"]
        files["cover.xhtml"] = xhtml("Cover", (
            '<div style="margin:0;padding:0;text-align:center;height:100%">'
            f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" '
            f'width="100%" height="100%" viewBox="0 0 {w} {h}" preserveAspectRatio="xMidYMid meet">'
            f'<image width="{w}" height="{h}" xlink:href="{img}"/></svg></div>'))
        manifest += [f'<item id="cover-image" href="{img}" media-type="{cover["type"]}" properties="cover-image"/>',
                     '<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml" properties="svg"/>']
        spine.append('<itemref idref="cover"/>')
        meta.append('<meta name="cover" content="cover-image"/>')
        guide = '<guide><reference type="cover" title="Cover" href="cover.xhtml"/></guide>'
    spine.append('<itemref idref="nav"/>')

    items = "\n".join(f'<li><a href="{n}">{esc(c["toc"])}</a></li>' for n, c in zip(names, chapters))
    files["nav.xhtml"] = xhtml("Contents", f'<nav epub:type="toc" id="toc"><h1>Contents</h1><ol>\n{items}\n</ol></nav>')
    points = "\n".join(f'<navPoint id="p{i}" playOrder="{i}"><navLabel><text>{esc(c["toc"])}</text></navLabel>'
                       f'<content src="{n}"/></navPoint>' for i, (n, c) in enumerate(zip(names, chapters), 1))
    files["toc.ncx"] = ('<?xml version="1.0" encoding="utf-8"?>\n<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" '
                        f'version="2005-1"><head><meta name="dtb:uid" content="{book_id}"/></head>'
                        f'<docTitle><text>{esc(title)}</text></docTitle><navMap>\n{points}\n</navMap></ncx>\n')
    for i, (n, c) in enumerate(zip(names, chapters), 1):
        files[n] = xhtml(c["toc"], f'<h1>{esc(c["toc"])}</h1>\n{c["html"]}')
        manifest.append(f'<item id="c{i}" href="{n}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="c{i}"/>')

    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    files["content.opf"] = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">\n'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'<dc:identifier id="id">{book_id}</dc:identifier><dc:title>{esc(title)}</dc:title>'
        f'<dc:language>en</dc:language><meta property="dcterms:modified">{modified}</meta>{"".join(meta)}\n'
        '</metadata>\n<manifest>\n' + "\n".join(manifest) + '\n</manifest>\n'
        '<spine toc="ncx">\n' + "\n".join(spine) + f'\n</spine>\n{guide}\n</package>\n')

    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0" encoding="utf-8"?>\n<container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>', compress_type=zipfile.ZIP_DEFLATED)
        for name, content in files.items():
            z.writestr(f"OEBPS/{name}", content, compress_type=zipfile.ZIP_DEFLATED)


# ------------------------------------------------------------------ PDF
PDF_CSS = """body { font-family: serif; font-size: 11pt; }
p { margin: 0 0 0.55em 0; text-align: justify; }
h1 { font-size: 16pt; text-align: center; margin: 0.5em 0 1.2em 0; }
table { width: 100%; border-collapse: collapse; }
td { padding: 2pt 0; vertical-align: top; }
td.pg { text-align: right; padding-left: 12pt; }
"""


def build_pdf(title, chapters, cover, path, paper="a5"):
    import pymupdf
    page = pymupdf.paper_rect(paper)
    mx, my = page.width * 0.11, page.height * 0.08
    area = page + (mx, my, -mx, -my)

    def write(writer, markup, on_place=None):
        story, pages, more = pymupdf.Story(markup, user_css=PDF_CSS), 0, True
        while more:
            device = writer.begin_page(page)
            more, _ = story.place(area)
            if on_place:
                story.element_positions(on_place, {"page_no": pages})
            story.draw(device)
            writer.end_page()
            pages += 1
        return pages

    # Chapters, each on a new page; remember where each starts.
    body = io.BytesIO()
    writer = pymupdf.DocumentWriter(body)
    starts, total = [], 0
    for c in chapters:
        starts.append(total)
        total += write(writer, f"<h1>{esc(c['toc'])}</h1>\n{c['html']}")
    writer.close()

    # Contents pages (page numbers depend on how many pages the contents take: repeat until stable).
    first = 1 if cover else 0          # page index where the contents start
    toc_pages = 1
    for _ in range(5):
        rows = "\n".join(f'<tr id="t{i}"><td>{esc(c["toc"])}</td><td class="pg">{first + toc_pages + s + 1}</td></tr>'
                         for i, (c, s) in enumerate(zip(chapters, starts)))
        links = {}

        def found(pos):
            if pos.id and pos.id.startswith("t") and pos.open_close & 1:
                links[int(pos.id[1:])] = (pos.page_no, pymupdf.Rect(pos.rect))

        toc = io.BytesIO()
        w = pymupdf.DocumentWriter(toc)
        n = write(w, f"<h1>Contents</h1><table>{rows}</table>", found)
        w.close()
        if n == toc_pages:
            break
        toc_pages = n

    doc = pymupdf.open()
    if cover:   # full-page cover: page width, height following the image's shape
        cp = doc.new_page(width=page.width, height=page.width * cover["height"] / cover["width"])
        cp.insert_image(cp.rect, stream=cover["data"])
    doc.insert_pdf(pymupdf.open("pdf", toc.getvalue()))
    doc.insert_pdf(pymupdf.open("pdf", body.getvalue()))
    offset = first + toc_pages
    for i, (pno, rect) in links.items():
        doc[first + pno].insert_link({"kind": pymupdf.LINK_GOTO, "from": rect,
                                      "page": offset + starts[i], "to": pymupdf.Point(0, 0)})
    outline = ([[1, "Cover", 1]] if cover else []) + [[1, "Contents", first + 1]]
    outline += [[1, c["toc"], offset + s + 1] for c, s in zip(chapters, starts)]
    doc.set_toc(outline)
    for pno in range(first, doc.page_count):
        label = str(pno + 1)
        x = (page.width - pymupdf.get_text_length(label, fontname="helv", fontsize=9)) / 2
        doc[pno].insert_text((x, page.height - my / 2), label, fontname="helv", fontsize=9, color=(0.4, 0.4, 0.4))
    doc.set_metadata({"title": title, "creator": "md2book.py"})
    doc.subset_fonts()
    doc.save(path, garbage=3, deflate=True)
    return doc.page_count


# ------------------------------------------------------------------ main
def main():
    here = os.path.dirname(os.path.abspath(__file__))
    p = argparse.ArgumentParser(description="Merge chapter .md files into an EPUB and a PDF with cover and contents.")
    p.add_argument("folder", nargs="?", default=os.path.join(here, "raw"),
                   help="folder with the chapter .md files (default: raw/ next to this script)")
    p.add_argument("-c", "--cover", help="cover image (default: cover.jpg/.png in the folder or next to the script)")
    p.add_argument("-t", "--title", help="book title (default: the start all chapter titles share, or the folder name)")
    p.add_argument("-o", "--output", default=here, help="where to save the books (default: next to this script)")
    p.add_argument("--paper", default="a5", help="PDF page size: a5 (default), a4, letter ...")
    args = p.parse_args()

    try:
        import pymupdf  # noqa: F401
    except ImportError:
        raise BookError("Missing package 'pymupdf'. Run ./setup.sh (or: pip install pymupdf)")
    folder = os.path.abspath(os.path.expanduser(args.folder))
    if not os.path.isdir(folder):
        raise BookError(f"Folder not found: {folder}")

    chapters = read_chapters(folder)
    prefix = shared_prefix([c["title"] for c in chapters])
    for c in chapters:
        c["toc"] = c["title"][len(prefix):].strip() or c["title"]
    title = args.title or prefix.rstrip(" -–—:|") or os.path.basename(folder)

    cover_path = os.path.expanduser(args.cover) if args.cover else find_cover(folder, here)
    if args.cover and not os.path.isfile(cover_path):
        raise BookError(f"Cover image not found: {cover_path}")
    cover = load_cover(cover_path) if cover_path else None

    print(f"{title}: {len(chapters)} chapters ({chapters[0]['toc']} … {chapters[-1]['toc']})")
    print(f"Cover: {cover_path or 'none (use -c image.jpg, or put cover.jpg in the folder)'}")
    os.makedirs(args.output, exist_ok=True)
    base = os.path.join(os.path.abspath(args.output), safe_filename(title))
    build_epub(title, chapters, cover, base + ".epub")
    print(f"  ✔ {base}.epub")
    pages = build_pdf(title, chapters, cover, base + ".pdf", args.paper)
    print(f"  ✔ {base}.pdf ({pages} pages)")


if __name__ == "__main__":
    try:
        main()
    except BookError as e:
        sys.exit(str(e))
