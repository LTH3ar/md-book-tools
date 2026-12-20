#!/usr/bin/env python3
"""Window for md2book: mark the parts of one chapter file name, check the preview, build EPUB/PDF.

1. Pick the folder with the chapter .md files.
2. In the example file name, mark the Novel title, Chapter word, Numbering and Chapter title
   (select the text and click "← Selection", or type it into the box). A guess is pre-filled.
3. The pattern and the chapter list update as you go; check the order and titles.
4. Fill in the book details and click Build.
"""
import os
import queue
import subprocess
import sys
import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import md2book as mb
except SystemExit as e:          # a required package is missing
    _root = tk.Tk()
    _root.withdraw()
    messagebox.showerror("md2book", str(e))
    raise

PARTS = [  # key, label, hint
    ("novel", "Novel title", "optional"),
    ("word", "Chapter word", "optional · e.g. Chapter, Ch, Chap"),
    ("number", "Numbering", "required · 1, 01, 001 all work"),
    ("title", "Chapter title", "optional"),
]
STATUSES = ["", "Ongoing", "Completed", "Hiatus", "Dropped"]
PAPERS = ["a5", "a4", "letter", "b5"]
MONO = ("Menlo", 12) if sys.platform == "darwin" else "TkFixedFont"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("md2book – chapters to EPUB / PDF")
        self.geometry("1240x800")
        self.minsize(1000, 640)

        self.spans = {}            # part -> (start, end) in the example, when picked by selection
        self.last_sel = None       # last selected range in the example box
        self.collection = None     # result of the last successful preview
        self.previewed = None      # (folder, pattern, include) of that preview
        self.title_edited = False
        self._suspend = False
        self._preview_job = None
        self.jobs = queue.Queue()
        self.building = False

        self._build_ui()
        raw = os.path.join(HERE, "raw")
        if os.path.isdir(raw):
            self.folder_var.set(raw)
            self.load_folder()
        self.protocol("WM_DELETE_WINDOW", self.close)

    # ------------------------------------------------------------------ layout
    def _build_ui(self):
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=3)
        outer.columnconfigure(1, weight=2)
        outer.rowconfigure(2, weight=1)
        pad = {"padx": 6, "pady": 3}

        # 1. Folder
        f1 = ttk.LabelFrame(outer, text="1. Chapter files", padding=6)
        f1.grid(row=0, column=0, columnspan=2, sticky="ew")
        f1.columnconfigure(1, weight=1)
        ttk.Label(f1, text="Folder:").grid(row=0, column=0, sticky="w", **pad)
        self.folder_var = tk.StringVar()
        e = ttk.Entry(f1, textvariable=self.folder_var)
        e.grid(row=0, column=1, sticky="ew", **pad)
        e.bind("<Return>", lambda _e: self.load_folder())
        ttk.Button(f1, text="Browse…", command=self.browse_folder).grid(row=0, column=2, **pad)
        self.folder_info = tk.StringVar()
        ttk.Label(f1, textvariable=self.folder_info, foreground="gray40").grid(
            row=1, column=1, columnspan=2, sticky="w", padx=6)

        # 2. Pattern
        f2 = ttk.LabelFrame(outer, text="2. File name pattern", padding=6)
        f2.grid(row=1, column=0, sticky="new", pady=(8, 0))
        f2.columnconfigure(1, weight=1)
        ttk.Label(f2, text="Example file:").grid(row=0, column=0, sticky="w", **pad)
        self.example_var = tk.StringVar()
        self.example_cb = ttk.Combobox(f2, textvariable=self.example_var, font=MONO)
        self.example_cb.grid(row=0, column=1, columnspan=3, sticky="ew", **pad)
        for ev in ("<ButtonRelease-1>", "<KeyRelease>"):
            self.example_cb.bind(ev, self._track_selection, add="+")
        self.example_cb.bind("<<ComboboxSelected>>", lambda _e: self.example_changed())
        self.example_var.trace_add("write", lambda *_: self.example_changed())
        ttk.Label(f2, text="Select part of the example and click “← Selection”, or type the text "
                           "into a box. Leave a box empty if the names don't have that part.",
                  foreground="gray40", wraplength=600).grid(row=1, column=1, columnspan=3, sticky="w", padx=6)

        self.part_vars = {}
        for i, (key, label, hint) in enumerate(PARTS, start=2):
            ttk.Label(f2, text=label + ":").grid(row=i, column=0, sticky="w", **pad)
            var = tk.StringVar()
            var.trace_add("write", lambda *_: self.marks_changed())
            self.part_vars[key] = var
            ttk.Entry(f2, textvariable=var, width=40).grid(row=i, column=1, sticky="ew", **pad)
            ttk.Button(f2, text="← Selection", width=11,
                       command=lambda k=key: self.use_selection(k)).grid(row=i, column=2, **pad)
            ttk.Label(f2, text=hint, foreground="gray40").grid(row=i, column=3, sticky="w", padx=6)

        row = len(PARTS) + 2
        ttk.Label(f2, text="Pattern:").grid(row=row, column=0, sticky="w", **pad)
        self.pattern_var = tk.StringVar()
        self.pattern_var.trace_add("write", lambda *_: self.pattern_changed())
        ttk.Entry(f2, textvariable=self.pattern_var, font=MONO).grid(
            row=row, column=1, columnspan=2, sticky="ew", **pad)
        ttk.Button(f2, text="Guess again", command=self.guess).grid(row=row, column=3, sticky="w", **pad)
        self.pattern_msg = tk.StringVar()
        self.pattern_msg_lbl = ttk.Label(f2, textvariable=self.pattern_msg, foreground="gray40", wraplength=600)
        self.pattern_msg_lbl.grid(row=row + 1, column=1, columnspan=3, sticky="w", padx=6)
        self.include_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(f2, text="Also include files that don't match (e.g. Prologue, Afterword)",
                        variable=self.include_var, command=self.schedule_preview).grid(
            row=row + 2, column=1, columnspan=3, sticky="w", padx=6, pady=(2, 0))

        # 3. Preview
        f3 = ttk.LabelFrame(outer, text="3. Check the chapters", padding=6)
        f3.grid(row=1, column=1, rowspan=2, sticky="nsew", padx=(8, 0), pady=(8, 0))
        f3.columnconfigure(0, weight=1)
        f3.rowconfigure(1, weight=1)
        self.summary_var = tk.StringVar(value="Pick a folder to start.")
        self.summary_lbl = ttk.Label(f3, textvariable=self.summary_var, wraplength=460)
        self.summary_lbl.grid(row=0, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 4))
        self.tree = ttk.Treeview(f3, columns=("n", "title", "file"), show="headings", height=20)
        for col, text, width, stretch in (("n", "#", 44, False), ("title", "Chapter title in the book", 200, True),
                                          ("file", "File", 240, True)):
            self.tree.heading(col, text=text, anchor="w")
            self.tree.column(col, width=width, stretch=stretch, anchor="e" if col == "n" else "w")
        self.tree.tag_configure("skipped", foreground="gray55")
        self.tree.tag_configure("extra", foreground="darkorange3")
        self.tree.grid(row=1, column=0, sticky="nsew")
        sb = ttk.Scrollbar(f3, orient="vertical", command=self.tree.yview)
        sb.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)

        # 4. Book details
        f4 = ttk.LabelFrame(outer, text="4. Book details", padding=6)
        f4.grid(row=2, column=0, sticky="new", pady=(8, 0))
        for c in (1, 4):
            f4.columnconfigure(c, weight=1)
        self.vars = {k: tk.StringVar() for k in
                     ("title", "authors", "series", "series_index", "status", "cover", "output", "lang", "paper", "format")}
        self.vars["lang"].set("en")
        self.vars["paper"].set("a5")
        self.vars["format"].set("both")
        self.vars["output"].set(HERE)
        title_entry = ttk.Entry(f4, textvariable=self.vars["title"])
        title_entry.bind("<Key>", lambda _e: setattr(self, "title_edited", True))

        def lbl(text, r, c):
            ttk.Label(f4, text=text).grid(row=r, column=c, sticky="w", **pad)

        lbl("Title:", 0, 0)
        title_entry.grid(row=0, column=1, columnspan=5, sticky="ew", **pad)
        lbl("Author(s):", 1, 0)
        ttk.Entry(f4, textvariable=self.vars["authors"]).grid(row=1, column=1, sticky="ew", **pad)
        lbl("Status:", 1, 3)
        ttk.Combobox(f4, textvariable=self.vars["status"], values=STATUSES, width=14).grid(
            row=1, column=4, columnspan=2, sticky="w", **pad)
        lbl("Series:", 2, 0)
        ttk.Entry(f4, textvariable=self.vars["series"]).grid(row=2, column=1, sticky="ew", **pad)
        lbl("Book # in series:", 2, 3)
        ttk.Entry(f4, textvariable=self.vars["series_index"], width=6).grid(row=2, column=4, sticky="w", **pad)
        lbl("Cover image:", 3, 0)
        ttk.Entry(f4, textvariable=self.vars["cover"]).grid(row=3, column=1, columnspan=3, sticky="ew", **pad)
        ttk.Button(f4, text="Browse…", command=self.browse_cover).grid(row=3, column=4, sticky="w", **pad)
        ttk.Button(f4, text="Clear", command=lambda: self.vars["cover"].set("")).grid(row=3, column=5, sticky="w", **pad)
        lbl("Save to:", 4, 0)
        ttk.Entry(f4, textvariable=self.vars["output"]).grid(row=4, column=1, columnspan=3, sticky="ew", **pad)
        ttk.Button(f4, text="Browse…", command=self.browse_output).grid(row=4, column=4, sticky="w", **pad)
        opts = ttk.Frame(f4)
        opts.grid(row=5, column=1, columnspan=5, sticky="w", padx=6, pady=3)
        for text, value in (("EPUB + PDF", "both"), ("EPUB", "epub"), ("PDF", "pdf")):
            ttk.Radiobutton(opts, text=text, value=value, variable=self.vars["format"]).pack(side="left", padx=(0, 10))
        ttk.Label(opts, text="   PDF page size:").pack(side="left")
        ttk.Combobox(opts, textvariable=self.vars["paper"], values=PAPERS, width=7).pack(side="left", padx=4)
        ttk.Label(opts, text="   Language:").pack(side="left")
        ttk.Entry(opts, textvariable=self.vars["lang"], width=5).pack(side="left", padx=4)
        lbl("Output:", 5, 0)

        # Bottom bar
        bar = ttk.Frame(outer)
        bar.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        bar.columnconfigure(1, weight=1)
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=120)
        self.progress.grid(row=0, column=0, padx=(0, 8))
        self.progress.grid_remove()          # shown only while building
        self.status_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.status_var, foreground="gray30").grid(row=0, column=1, sticky="w")
        self.build_btn = ttk.Button(bar, text="Build book", command=self.build, state="disabled")
        self.build_btn.grid(row=0, column=2, padx=4)
        ttk.Button(bar, text="Close", command=self.close).grid(row=0, column=3)

    # ------------------------------------------------------------------ folder / example
    def browse_folder(self):
        folder = filedialog.askdirectory(initialdir=self.folder_var.get() or HERE,
                                         title="Folder with the chapter .md files")
        if folder:
            self.folder_var.set(folder)
            self.load_folder()

    def load_folder(self):
        folder = os.path.expanduser(self.folder_var.get().strip())
        self.collection = None
        if not os.path.isdir(folder):
            self.folder_info.set("Folder not found.")
            self.example_cb["values"] = []
            self.update_build_state()
            return
        stems = [n[:-3] for n in mb.list_chapter_files(folder)]
        self.stems = sorted(stems, key=mb.natural_key)
        self.folder_info.set(f"{len(stems)} .md file(s)")
        self.example_cb["values"] = self.stems
        if not self.vars["cover"].get():
            self.vars["cover"].set(mb.find_default_cover(folder, HERE))
        if self.stems:
            # Prefer a numbered file that also has a chapter title, so every part can be marked
            numbered = [s for s in self.stems if any(ch.isdigit() for ch in s)] or self.stems
            with_title = [s for s in numbered if mb.guess_marks(s, self.stems)[0]["title"]]
            self._suspend = True
            self.example_var.set((with_title or numbered)[0])
            self._suspend = False
            self.guess()
        else:
            self.summary_var.set("No .md files in this folder.")

    def example_changed(self):
        if self._suspend:
            return
        self.spans = {}            # old selections don't apply to a different example
        self.last_sel = None
        self.marks_changed()

    def _track_selection(self, _event=None):
        w = self.example_cb
        try:
            if w.selection_present():
                self.last_sel = (w.index("sel.first"), w.index("sel.last"))
        except tk.TclError:
            pass

    def use_selection(self, key):
        self._track_selection()
        if not self.last_sel:
            messagebox.showinfo("Select text first",
                                "Select the part of the example file name first, then click “← Selection”.")
            return
        start, end = self.last_sel
        text = self.example_var.get()[start:end]
        lead = len(text) - len(text.lstrip())
        text = text.strip()
        if not text:
            return
        self.spans[key] = (start + lead, start + lead + len(text))
        self.part_vars[key].set(text)

    def guess(self):
        example = self.example_var.get()
        if not example:
            return
        marks, spans = mb.guess_marks(example, getattr(self, "stems", [example]))
        self._suspend = True
        for key, var in self.part_vars.items():
            var.set(marks.get(key, ""))
        self.spans = spans
        self._suspend = False
        self.marks_changed()

    # ------------------------------------------------------------------ pattern / preview
    def marks_changed(self):
        if self._suspend:
            return
        marks = {k: v.get() for k, v in self.part_vars.items()}
        try:
            pattern = mb.build_format(self.example_var.get(), marks, self.spans)
            self._set_pattern_msg("Edit the pattern directly if you like: {chapter} number, {title}, "
                                  "{novel}, {*} anything, {Chapter|Ch} alternatives.")
            self._suspend = True
            self.pattern_var.set(pattern)
            self._suspend = False
        except mb.BookError as e:
            self._set_pattern_msg(str(e), error=True)
            self._suspend = True
            self.pattern_var.set("")
            self._suspend = False
        if not self.title_edited:
            novel = marks["novel"].strip()
            self.vars["title"].set(novel or os.path.basename(self.folder_var.get().rstrip("/")))
        self.schedule_preview()

    def pattern_changed(self):
        if not self._suspend:
            self.schedule_preview()

    def _set_pattern_msg(self, text, error=False):
        self.pattern_msg.set(text)
        self.pattern_msg_lbl.configure(foreground="firebrick" if error else "gray40")

    def schedule_preview(self):
        self.update_build_state()
        if self._preview_job:
            self.after_cancel(self._preview_job)
        self._preview_job = self.after(350, self.preview)

    def current_key(self):
        return (os.path.expanduser(self.folder_var.get().strip()), self.pattern_var.get().strip(),
                self.include_var.get())

    def preview(self):
        self._preview_job = None
        folder, pattern, include = self.current_key()
        self.tree.delete(*self.tree.get_children())
        self.collection = None
        if not pattern or not os.path.isdir(folder):
            self.summary_var.set("Mark at least the Numbering in the example to see the chapters."
                                 if os.path.isdir(folder) else "Pick a folder to start.")
            self.summary_lbl.configure(foreground="")
            self.update_build_state()
            return
        novel = self.part_vars["novel"].get().strip() or None
        try:
            found = mb.collect_chapters(folder, novel, pattern, include)
        except mb.BookError as e:
            self.summary_var.set(str(e).splitlines()[0])
            self.summary_lbl.configure(foreground="firebrick")
            self.update_build_state()
            return
        extras = set(found.extras)
        for i, ch in enumerate(found.chapters, start=1):
            name = os.path.basename(ch.path)
            self.tree.insert("", "end", values=(i, ch.title, name), tags=("extra",) if name in extras else ())
        for name in found.skipped:
            self.tree.insert("", "end", values=("–", "(not included: doesn't match)", name), tags=("skipped",))
        text = f"{len(found.chapters)} chapters: {found.chapters[0].title} … {found.chapters[-1].title}"
        if found.extras:
            text += (f"   ·   {len(found.extras)} of them don't match the pattern and were added "
                     "by file name (orange)")
        if found.skipped:
            text += f"   ·   {len(found.skipped)} file(s) don't match (grey, at the end)"
        if found.warnings:
            text += "   ·   " + "; ".join(found.warnings)
        self.summary_var.set(text)
        self.summary_lbl.configure(foreground="darkorange3" if (found.skipped or found.warnings or found.extras)
                                   else "")
        self.collection, self.previewed = found, (folder, pattern, include)
        self.update_build_state()

    def update_build_state(self):
        ready = (not self.building and self.collection is not None
                 and self.previewed == self.current_key() and self._preview_job is None)
        self.build_btn.configure(state="normal" if ready else "disabled")
        if not self.building:
            self.status_var.set("Check the chapter list, then click Build." if ready else "")

    # ------------------------------------------------------------------ details
    def browse_cover(self):
        path = filedialog.askopenfilename(
            title="Cover image", initialdir=os.path.dirname(self.vars["cover"].get()) or self.folder_var.get() or HERE,
            filetypes=[("Images", "*.jpg *.jpeg *.png *.webp *.gif *.bmp *.tif *.tiff *.heic"), ("All files", "*")])
        if path:
            self.vars["cover"].set(path)

    def browse_output(self):
        folder = filedialog.askdirectory(initialdir=self.vars["output"].get() or HERE, title="Save the books to")
        if folder:
            self.vars["output"].set(folder)

    # ------------------------------------------------------------------ build
    def build(self):
        if self.collection is None or self.previewed != self.current_key():
            return
        v = {k: var.get().strip() for k, var in self.vars.items()}
        chapters = self.collection.chapters
        title = v["title"] or self.collection.novel
        out_dir = os.path.expanduser(v["output"] or HERE)
        base = os.path.join(out_dir, mb.sanitize_filename(title))
        fmt = v["format"]
        targets = [base + ext for ext, on in ((".epub", fmt in ("both", "epub")), (".pdf", fmt in ("both", "pdf"))) if on]
        cover = mb.clean_path(v["cover"]) if v["cover"] else ""
        if cover and not os.path.isfile(cover):
            messagebox.showerror("Cover image", f"Cover image not found:\n{cover}")
            return
        existing = [t for t in targets if os.path.exists(t)]
        msg = (f"Build “{title}” with {len(chapters)} chapters\n"
               f"({chapters[0].title} … {chapters[-1].title})?\n\n"
               + "\n".join(os.path.basename(t) for t in targets) + f"\nin {out_dir}")
        if existing:
            msg += "\n\nThis replaces the existing file(s) with the same name."
        if not messagebox.askyesno("Build book", msg):
            return
        book = {"title": title, "authors": mb.split_authors([v["authors"]]) or ["Unknown"],
                "series": v["series"], "series_index": v["series_index"] or None,
                "status": v["status"], "lang": v["lang"] or "en"}
        self.building = True
        self.update_build_state()
        self.progress.grid()
        self.progress.start(12)
        self.status_var.set("Building…")
        args = (book, chapters, targets, cover, v["paper"] or "a5")
        threading.Thread(target=self._build_worker, args=args, daemon=True).start()
        self.after(150, self._poll_jobs)

    def _build_worker(self, book, chapters, targets, cover_path, paper):
        try:
            os.makedirs(os.path.dirname(targets[0]), exist_ok=True)
            cover = mb.load_cover(cover_path) if cover_path else None
            notes = []
            for target in targets:
                if target.endswith(".epub"):
                    self.jobs.put(("status", "Writing EPUB…"))
                    mb.build_epub(book, chapters, target, cover)
                    notes.append(os.path.basename(target))
                else:
                    self.jobs.put(("status", "Writing PDF…"))
                    pages = mb.build_pdf(book, chapters, target, paper, cover)
                    notes.append(f"{os.path.basename(target)} ({pages} pages)")
            self.jobs.put(("done", (targets, notes)))
        except mb.BookError as e:
            self.jobs.put(("error", str(e)))
        except Exception:
            self.jobs.put(("error", traceback.format_exc()))

    def _poll_jobs(self):
        try:
            while True:
                kind, payload = self.jobs.get_nowait()
                if kind == "status":
                    self.status_var.set(payload)
                    continue
                self.building = False
                self.progress.stop()
                self.progress.grid_remove()
                if kind == "done":
                    targets, notes = payload
                    self.status_var.set("Done: " + ", ".join(notes))
                    if messagebox.askyesno("Done", "Created:\n" + "\n".join(notes) + "\n\nShow the file(s)?"):
                        self.reveal(targets[0])
                else:
                    self.status_var.set("Build failed.")
                    messagebox.showerror("Build failed", payload)
                self.update_build_state()
                return
        except queue.Empty:
            pass
        self.after(150, self._poll_jobs)

    @staticmethod
    def reveal(path):
        try:
            if sys.platform == "darwin":
                subprocess.run(["open", "-R", path])
            elif sys.platform.startswith("win"):
                subprocess.run(["explorer", "/select,", path])
            else:
                subprocess.run(["xdg-open", os.path.dirname(path)])
        except OSError:
            pass

    def close(self):
        if self.building and not messagebox.askyesno("Still building", "A book is still being built. Close anyway?"):
            return
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
