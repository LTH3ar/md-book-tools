# md-book-tools

Two small Python tools for writing a web novel chapter by chapter in Markdown
and turning the chapters into an EPUB and a PDF.

| Script | What it does |
| --- | --- |
| `md_note_saver.py` | Small window for writing one chapter: a title and its text, saved as `<title>.md` |
| `md2book.py` | Merges the chapter files into one EPUB and one PDF, each with a table of contents |
| `setup.sh` | Checks Python and Tkinter, creates `.venv` and installs `requirements.txt` (macOS / Linux) |

## Setup

```sh
./setup.sh            # check and install anything that is missing
./setup.sh --check    # only report, install nothing
```

You need Python 3.6 or newer with Tkinter. The PDF and cover features use
[`markdown`](https://pypi.org/project/Markdown/) and [`pymupdf`](https://pypi.org/project/PyMuPDF/),
which `setup.sh` installs into `.venv`.

## Writing chapters: `md_note_saver.py`

```sh
.venv/bin/python md_note_saver.py
```

Enter a title and the content, then click **Save**. The file is saved as `<title>.md`,
with `# <title>` on the first line and the content below. Characters that aren't allowed
in file names are removed from the title. After a save, the title and content are cleared
and the window stays open. **Cancel** closes it.

## Building the book: `md2book.py`

Chapter files must be named like this:

```
<Novel name> - Chapter <number and/or words>.md

My Novel - Chapter 01.md
My Novel - Chapter 320.2 (Side story 1).md
My Novel - Chapter 343 (Epilogue).md
```

Chapters are sorted by number, so 320 is followed by 320.2 and then 321.
Chapters named with words, such as "Prologue", come first.

```sh
.venv/bin/python md2book.py                       # reads raw/ and asks for the details
.venv/bin/python md2book.py path/to/chapters \
    -t "Title" -a "Author One, Author Two" \
    -s "Series name" --status Completed -c cover.jpg
```

If you leave out the title, author(s), series, status or cover, the script asks for them.
The title defaults to the novel name taken from the file names.

| Option | Meaning |
| --- | --- |
| `input_dir` | Folder with the chapter files (default: `raw/` next to the script) |
| `-t, --title` | Book title |
| `-a, --author` | Author(s), separated by commas, or repeat the option |
| `-s, --series` / `--series-index` | Series name and this book's number in the series |
| `--status` | For example Completed, Ongoing or Hiatus |
| `-c, --cover` / `--no-cover` | Cover image (JPG or PNG; a `cover.jpg` or `cover.png` in the folder is offered as the default) |
| `-o, --output-dir` | Where to save the books (default: the script's folder) |
| `-f, --format` | `both` (default), `epub` or `pdf` |
| `--paper` | PDF page size: `a5` (default), `a4`, `letter`, … |
| `--lang` | Book language code (default: `en`) |
| `--novel` | Which novel to build, if the folder has chapters from more than one |

**EPUB:** a cover, a title page, a contents page and the chapter list shown in reader apps,
with the author(s), series and status saved as book details (the series is read by Calibre).

**PDF:** a full-page cover, a title page, contents pages with page numbers you can click,
a bookmark for every chapter, page numbers at the bottom and each chapter on a new page.
Japanese text and symbols use the built-in fallback fonts.
