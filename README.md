# md-book-tools

Two small Python tools for writing a web novel chapter by chapter in Markdown
and turning the chapters into an EPUB and a PDF.

| Script | What it does |
| --- | --- |
| `md_note_saver.py` | Small window for writing one chapter: a title and its text, saved as `<title>.md` |
| `md2book.py` | Merges the chapter files into one EPUB and one PDF, each with a cover and a table of contents |
| `setup.sh` | Checks Python and Tkinter, creates `.venv` and installs `requirements.txt` (macOS / Linux) |

## Setup

```sh
./setup.sh            # check and install anything that is missing
./setup.sh --check    # only report, install nothing
```

You need Python 3.6 or newer with Tkinter. `md2book.py` uses [`pymupdf`](https://pypi.org/project/PyMuPDF/), which `setup.sh` installs into `.venv`.

## Writing chapters: `md_note_saver.py`

```sh
.venv/bin/python md_note_saver.py
```

Enter a title and the content, then click **Save**. The file is saved as `<title>.md`,
with `# <title>` on the first line and the content below. Characters that aren't allowed
in file names are removed from the title. After a save, the title and content are cleared
and the window stays open. **Cancel** closes it.

## Building the book: `md2book.py`

```sh
.venv/bin/python md2book.py                          # chapters in raw/, cover.jpg if there is one
.venv/bin/python md2book.py path/to/chapters -c cover.jpg
```

- **Chapters:** every `.md` file in the folder is one chapter. The first line `# ...` is the
  chapter title; the rest is plain text (blank lines split paragraphs), so text copied from a
  web page comes through as written.
- **Order:** by file name, with numbers counted as numbers (2 before 10, 320.2 after 320).
  Names containing Prologue/Preface go first, Epilogue/Afterword last.
- **Table of contents:** the chapter titles, minus the text they all start with
  (`My Novel - Chapter 1` becomes `Chapter 1`). That shared text is also the book title.
- **Cover:** `-c image`, or a `cover.jpg` / `cover.png` in the chapters folder or next to the script.
- **Output:** `<title>.epub` and `<title>.pdf` next to the script. The PDF has a full-page cover,
  contents pages with page numbers you can click, a bookmark per chapter and page numbers.

| Option | Meaning |
| --- | --- |
| `folder` | Folder with the chapter files (default: `raw/` next to the script) |
| `-c, --cover` | Cover image (JPG or PNG; WebP/HEIC are converted on macOS) |
| `-t, --title` | Book title, if the automatic one isn't right |
| `-o, --output` | Where to save the books |
| `--paper` | PDF page size: `a5` (default), `a4`, `letter`, … |

Author, series and other details can be added afterwards in Calibre.
