#!/usr/bin/env python3
"""Simple UI to save a title + content as a Markdown file.

- Save: writes "<title>.md" (# Title, then content) and clears the fields.
- Cancel: closes the window.
"""
import os
import re
import tkinter as tk
from tkinter import filedialog, messagebox

# Characters not allowed in file names on Windows/macOS/Linux, plus control chars
INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_filename(title: str) -> str:
    name = INVALID_CHARS.sub("", title)
    name = re.sub(r"\s+", " ", name).strip().rstrip(".")  # no trailing dots/spaces
    if name.upper() in RESERVED_NAMES:
        name = f"_{name}"
    return name[:200]  # stay well under file system name limits


class NoteSaver(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Markdown Note Saver")
        self.geometry("600x450")
        self.minsize(400, 300)

        pad = {"padx": 8, "pady": 4}
        self.columnconfigure(1, weight=1)
        self.rowconfigure(2, weight=1)

        # Save location
        tk.Label(self, text="Save to:").grid(row=0, column=0, sticky="w", **pad)
        self.location_var = tk.StringVar(value=os.getcwd())
        tk.Entry(self, textvariable=self.location_var).grid(row=0, column=1, sticky="ew", **pad)
        tk.Button(self, text="Browse…", command=self.browse).grid(row=0, column=2, **pad)

        # Title
        tk.Label(self, text="Title:").grid(row=1, column=0, sticky="w", **pad)
        self.title_var = tk.StringVar()
        self.title_entry = tk.Entry(self, textvariable=self.title_var)
        self.title_entry.grid(row=1, column=1, columnspan=2, sticky="ew", **pad)

        # Content
        tk.Label(self, text="Content:").grid(row=2, column=0, sticky="nw", **pad)
        content_frame = tk.Frame(self)
        content_frame.grid(row=2, column=1, columnspan=2, sticky="nsew", **pad)
        content_frame.rowconfigure(0, weight=1)
        content_frame.columnconfigure(0, weight=1)
        self.content_text = tk.Text(content_frame, wrap="word", undo=True)
        self.content_text.grid(row=0, column=0, sticky="nsew")
        scroll = tk.Scrollbar(content_frame, command=self.content_text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.content_text.config(yscrollcommand=scroll.set)

        # Status + buttons
        self.status_var = tk.StringVar()
        tk.Label(self, textvariable=self.status_var, fg="gray30", anchor="w").grid(
            row=3, column=0, columnspan=3, sticky="ew", **pad)
        buttons = tk.Frame(self)
        buttons.grid(row=4, column=0, columnspan=3, sticky="e", **pad)
        tk.Button(buttons, text="Save", width=10, command=self.save).pack(side="left", padx=4)
        tk.Button(buttons, text="Cancel", width=10, command=self.destroy).pack(side="left", padx=4)

        self.title_entry.focus_set()

    def browse(self):
        folder = filedialog.askdirectory(initialdir=self.location_var.get() or os.getcwd())
        if folder:
            self.location_var.set(folder)

    def save(self):
        title = self.title_var.get().strip()
        content = self.content_text.get("1.0", "end-1c")
        folder = os.path.expanduser(self.location_var.get().strip())

        if not title:
            messagebox.showwarning("Missing title", "Please enter a title.")
            return
        if not os.path.isdir(folder):
            messagebox.showwarning("Invalid location", f"Folder does not exist:\n{folder}")
            return
        filename = sanitize_filename(title)
        if not filename:
            messagebox.showwarning("Invalid title", "The title has no usable characters for a file name.")
            return

        path = os.path.join(folder, filename + ".md")
        if os.path.exists(path) and not messagebox.askyesno(
                "File exists", f"{os.path.basename(path)} already exists.\nOverwrite it?"):
            return

        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"# {title}\n\n{content}")
                if content and not content.endswith("\n"):
                    f.write("\n")
        except OSError as e:
            messagebox.showerror("Save failed", str(e))
            return

        self.status_var.set(f"Saved: {path}")
        self.title_var.set("")
        self.content_text.delete("1.0", "end")
        self.title_entry.focus_set()


if __name__ == "__main__":
    NoteSaver().mainloop()
