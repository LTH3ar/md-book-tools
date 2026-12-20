# md-book-tools

Two small Python tools for writing a web novel chapter by chapter in Markdown
and turning the chapters into an EPUB and a PDF.

| Script | What it does |
| --- | --- |
| `md_note_saver.py` | Small window for writing one chapter: a title and its text, saved as `<title>.md` |
| `md2book.py` | Merges the chapter files into one EPUB and one PDF, each with a table of contents |
| `md2book_ui.py` | The same as a window: mark the parts of a file name, check the chapter list, build |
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

## Building the book with a window: `md2book_ui.py`

```sh
.venv/bin/python md2book_ui.py
```

1. **Chapter files**: pick the folder with the `.md` files (`raw/` next to the script opens by default).
2. **File name pattern**: one file name is shown as an example, with a guess of its parts already
   filled in. Fix any part by selecting it in the example and clicking **← Selection**, or by typing
   it into the box. Leave a box empty if the names don't have that part.
   - **Novel title**: optional.
   - **Chapter word**: optional. List several if the files differ, e.g. `Chapter, Ch, Chap`.
   - **Numbering**: required. `1`, `01` and `001` all sort as the number 1.
   - **Chapter title**: optional. Files without a title still match.

   The pattern below the boxes is built from these parts. You can also edit it directly.
3. **Check the chapters**: the list on the right shows every chapter in book order, with its title.
   Files that don't match the pattern are grey and left out. Files added only by name (Prologue,
   Afterword ...) because of **Also include files that don't match** are orange.
4. **Book details**: title, author(s), series, status, cover, where to save, EPUB and/or PDF.
   **Build book** unlocks once the chapter list is up to date, and asks you to confirm first.

## Building the book: `md2book.py`

Chapter file names are detected automatically. The text that every file name shares
(for example `My Novel - Chapter `) is removed, and what's left is the chapter. Chapters are
sorted by number, so `9` comes before `10` and `320.2` comes after `320`. Files named
Prologue or Preface go first; Epilogue or Afterword go last. These all work without options:

```
My Novel - Chapter 01.md     My Novel - Chapter 320.2 (Side story 1).md
001 - The Beginning.md       002 - The Road.md
Ch1.md ... Ch10.md           my_novel_c001.md
```

If a chapter file starts with a `# heading` that holds a real title
(`# The Beginning` or `# Chapter 1: The Beginning`), that title is used in the book.

Check what was detected before building:

```sh
.venv/bin/python md2book.py path/to/chapters --list
```

If the order or titles are wrong, describe the names with `--name-format` (`-n`):

| Placeholder | Meaning |
| --- | --- |
| `{chapter}` | Chapter number and/or words (required) |
| `{title}` | Chapter title, shown as "Chapter 3: Title" |
| `{novel}` | Novel name; lets one folder hold several novels (pick one with `--novel`) |
| `{*}` | Anything, ignored |
| `{Chapter\|Ch\|Chap}` | Any of these words |

```sh
-n "{novel} - Chapter {chapter}"        # My Novel - Chapter 12.md
-n "{chapter} - {title}"                # 012 - The Return.md
-n "Vol 2 Ch {chapter} {title}"         # Vol 2 Ch 3 The Duel.md
-n "{*} c{chapter}"                     # anything c012.md
-n "re:^(?P<chapter>\d+)_(?P<title>.+)$"  # regular expression with named groups
```

Spaces in the format also match no space, letters match either case, and `.md` is
optional. The separator right before `{title}` (such as ` - `) is optional, so files without
a title still match. Files that don't match are listed and skipped; add `-u`
(`--include-unmatched`) to keep them, titled by their file name (handy for Prologue or Afterword).

Building:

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
| `-n, --name-format` | How chapter files are named (default: auto-detect); see above |
| `-l, --list` | Only show the detected chapter order and titles, then stop |
| `-u, --include-unmatched` | With `--name-format`: keep files that don't match, titled by file name |
| `--novel` | Which novel to build, if the folder has chapters from more than one |

**EPUB:** a cover, a title page, a contents page and the chapter list shown in reader apps,
with the author(s), series and status saved as book details (the series is read by Calibre).

**PDF:** a full-page cover, a title page, contents pages with page numbers you can click,
a bookmark for every chapter, page numbers at the bottom and each chapter on a new page.
Japanese text and symbols use the built-in fallback fonts.
