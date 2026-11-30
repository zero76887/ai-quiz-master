"""Launch the optional desktop GUI."""

from __future__ import annotations

import tkinter as tk
import sqlite3
from tkinter import messagebox

try:  # Support both direct scripts and package imports.
    from .database import Database
    from .ui import QuizApp
except ImportError:  # pragma: no cover - used when run directly from this folder.
    from database import Database
    from ui import QuizApp


def main() -> None:
    root = tk.Tk()
    root.withdraw()
    try:
        database = Database()
    except (OSError, ValueError, sqlite3.Error) as exc:
        messagebox.showerror(
            "تعذر تشغيل AI Quiz Master",
            f"تعذر تحميل بنك الأسئلة أو قاعدة البيانات. راجع data/questions.json.\n\n{exc}",
            parent=root,
        )
        root.destroy()
        return
    root.deiconify()
    app = QuizApp(root, database)
    root.protocol("WM_DELETE_WINDOW", app.close_application)
    root.mainloop()


if __name__ == "__main__":
    main()
