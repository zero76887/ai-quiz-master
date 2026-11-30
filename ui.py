"""Arabic Tkinter interface. Domain logic lives in separate modules."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

try:  # Support both direct scripts and package imports.
    from .quiz_engine import QuizEngine
    from .reports import build_session_report, build_user_report
except ImportError:  # pragma: no cover - used when files are run from this folder.
    from quiz_engine import QuizEngine
    from reports import build_session_report, build_user_report


class QuizApp:
    def __init__(self, root: tk.Tk, database: Any) -> None:
        self.root = root
        self.database = database
        self.engine = QuizEngine(database)
        self.current_user_id: int | None = None
        self.current_user_name = ""
        self.current_topic = ""
        self.topic_var = tk.StringVar()
        self.user_var = tk.StringVar()
        self.answer_var = tk.IntVar(value=-1)
        self._user_lookup: dict[str, int] = {}
        self._question_number = 0

        root.title("AI Quiz Master | الاختبار الذكي")
        root.geometry("980x700")
        root.minsize(760, 600)
        root.configure(bg="#f2f5f8")
        self._configure_style()
        self.show_home()

    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background="#f2f5f8")
        style.configure("Card.TFrame", background="#ffffff")
        style.configure("TLabel", background="#f2f5f8", foreground="#203040", font=("Segoe UI", 12))
        style.configure("Title.TLabel", font=("Segoe UI", 24, "bold"), foreground="#123c52")
        style.configure("Sub.TLabel", font=("Segoe UI", 11), foreground="#64748b")
        style.configure("Card.TLabel", background="#ffffff", font=("Segoe UI", 12), foreground="#203040")
        style.configure("Question.TLabel", background="#ffffff", font=("Segoe UI", 18, "bold"), foreground="#123c52")
        style.configure("TButton", font=("Segoe UI", 11), padding=(14, 8))
        style.configure("Primary.TButton", background="#087e8b", foreground="#ffffff", font=("Segoe UI", 12, "bold"))
        style.map("Primary.TButton", background=[("active", "#066b75")])
        style.configure("TRadiobutton", background="#ffffff", font=("Segoe UI", 13), padding=8)
        style.configure("TCombobox", padding=6, font=("Segoe UI", 11))

    def _clear(self) -> ttk.Frame:
        for child in self.root.winfo_children():
            child.destroy()
        outer = ttk.Frame(self.root, padding=(30, 24))
        outer.pack(fill="both", expand=True)
        return outer

    def _header(self, parent: ttk.Frame, title: str, subtitle: str = "") -> None:
        ttk.Label(parent, text=title, style="Title.TLabel", anchor="e", justify="right").pack(fill="x", pady=(0, 5))
        if subtitle:
            ttk.Label(parent, text=subtitle, style="Sub.TLabel", anchor="e", justify="right").pack(fill="x", pady=(0, 18))

    def _card(self, parent: ttk.Frame, padding: int = 22) -> ttk.Frame:
        card = ttk.Frame(parent, style="Card.TFrame", padding=padding)
        card.pack(fill="x", pady=10)
        return card

    def _selected_user(self, _event: object = None) -> None:
        self.current_user_id = self._user_lookup.get(self.user_var.get())
        if self.current_user_id is not None:
            self.current_user_name = self.user_var.get()
            self.show_home()

    def _refresh_users(self) -> list[dict[str, Any]]:
        users = self.database.list_users()
        self._user_lookup = {user["name"]: user["id"] for user in users}
        return users

    def show_home(self) -> None:
        page = self._clear()
        self._header(page, "AI Quiz Master", "اختبارات تتكيف مع مستواك وتساعدك تراجع بذكاء")

        profile_card = self._card(page)
        ttk.Label(profile_card, text="ملف المستخدم", style="Card.TLabel", anchor="e").pack(fill="x", pady=(0, 8))
        users = self._refresh_users()
        names = [user["name"] for user in users]
        current_name = self.current_user_name if self.current_user_name in names else (names[0] if names else "")
        self.user_var.set(current_name)
        if current_name:
            self.current_user_id = self._user_lookup[current_name]
            self.current_user_name = current_name
        else:
            self.current_user_id = None
        row = ttk.Frame(profile_card, style="Card.TFrame")
        row.pack(fill="x")
        user_box = ttk.Combobox(row, textvariable=self.user_var, values=names, state="readonly", justify="right", width=30)
        user_box.pack(side="right", padx=(0, 8))
        user_box.bind("<<ComboboxSelected>>", self._selected_user)
        self.name_entry = ttk.Entry(row, justify="right", width=24)
        self.name_entry.pack(side="right", padx=8)
        ttk.Label(row, text="اسم جديد", style="Card.TLabel").pack(side="right", padx=6)
        ttk.Button(row, text="إنشاء ملف", command=self.create_user).pack(side="right")
        if not names:
            ttk.Label(profile_card, text="أنشئ ملفًا للبدء. تُحفظ النتائج على هذا الجهاز.", style="Card.TLabel", anchor="e").pack(fill="x", pady=(12, 0))
        if self.current_user_id is not None:
            open_sessions = self.database.list_open_sessions(self.current_user_id)
            if open_sessions:
                interrupted = open_sessions[0]
                resume_card = self._card(page)
                ttk.Label(
                    resume_card,
                    text=f"لديك اختبار غير مكتمل في {interrupted['topic']} ({interrupted['answered_count']} إجابات محفوظة).",
                    style="Card.TLabel",
                    anchor="e",
                    justify="right",
                    wraplength=820,
                ).pack(fill="x", pady=(0, 8))
                ttk.Button(
                    resume_card,
                    text="استكمال الاختبار",
                    style="Primary.TButton",
                    command=lambda session_id=interrupted["id"]: self.resume_quiz(session_id),
                ).pack(anchor="e")

        topics = self.database.list_topics()
        quiz_card = self._card(page)
        ttk.Label(quiz_card, text="إعداد الاختبار", style="Card.TLabel", anchor="e").pack(fill="x", pady=(0, 10))
        row = ttk.Frame(quiz_card, style="Card.TFrame")
        row.pack(fill="x")
        topic_names = [item["topic"] for item in topics]
        if self.topic_var.get() not in topic_names:
            self.topic_var.set(topic_names[0] if topic_names else "")
        self.topic_box = ttk.Combobox(row, textvariable=self.topic_var, values=topic_names, state="readonly", justify="right", width=28)
        self.topic_box.pack(side="right", padx=(0, 10))
        self.topic_box.bind("<<ComboboxSelected>>", self._topic_changed)
        ttk.Label(row, text="الموضوع", style="Card.TLabel").pack(side="right", padx=8)
        self.count_var = tk.IntVar(value=20)
        self.count_box = ttk.Spinbox(row, from_=1, to=30, textvariable=self.count_var, width=5, justify="center")
        self.count_box.pack(side="right", padx=(20, 8))
        ttk.Label(row, text="عدد الأسئلة", style="Card.TLabel").pack(side="right")
        self.availability_label = ttk.Label(quiz_card, text="", style="Card.TLabel", anchor="e")
        self.availability_label.pack(fill="x", pady=(10, 0))
        self._topic_changed()

        actions = ttk.Frame(page)
        actions.pack(fill="x", pady=(12, 0))
        ttk.Button(actions, text="ابدأ الاختبار", style="Primary.TButton", command=self.start_quiz).pack(side="right")
        ttk.Button(actions, text="ملخص الأداء", command=self.show_history).pack(side="right", padx=10)
        ttk.Label(page, text="يعمل المحرك والواجهة كوحدتين منفصلتين؛ راجع README للتشغيل من محرر خارجي.", style="Sub.TLabel", anchor="e").pack(fill="x", side="bottom", pady=(20, 0))

    def create_user(self) -> None:
        try:
            user = self.database.create_user(self.name_entry.get())
        except ValueError as exc:
            messagebox.showerror("تعذر إنشاء الملف", str(exc), parent=self.root)
            return
        self.current_user_id = user["id"]
        self.current_user_name = user["name"]
        self.show_home()

    def _topic_changed(self, _event: object = None) -> None:
        topic = self.topic_var.get()
        inventory = self.database.get_topic_inventory(topic) if topic else {1: 0, 2: 0, 3: 0}
        count = sum(inventory.values())
        limit = max(1, count)  # a quiz never mixes topics, so its length is capped by the topic
        if hasattr(self, "count_box"):
            self.count_box.configure(to=limit)
            try:
                self.count_var.set(min(max(1, self.count_var.get()), limit))
            except (tk.TclError, ValueError):
                self.count_var.set(min(20, limit))
        self.availability_label.configure(
            text=(
                f"مخزون الموضوع: {count} سؤالًا (سهل {inventory[1]} • متوسط {inventory[2]} • صعب {inventory[3]}). "
                f"أقصى طول للاختبار {limit} سؤالًا. يبدأ التوزيع 50% سهل و25% متوسط و25% صعب، ثم يتغير بحسب دقتك."
            ),
            wraplength=840,
            justify="right",
        )

    def start_quiz(self) -> None:
        if self.current_user_id is None:
            messagebox.showinfo("ملف المستخدم", "أنشئ ملف مستخدم أو اختر ملفًا موجودًا أولًا.", parent=self.root)
            return
        try:
            requested = int(self.count_var.get())
            question = self.engine.start(self.current_user_id, self.topic_var.get(), requested)
        except (ValueError, tk.TclError) as exc:
            messagebox.showerror("تعذر بدء الاختبار", str(exc), parent=self.root)
            return
        self.current_topic = self.topic_var.get()
        self._question_number = 0
        self._render_question(question)

    def resume_quiz(self, session_id: int) -> None:
        try:
            question = self.engine.resume(session_id)
        except (ValueError, RuntimeError) as exc:
            messagebox.showerror("تعذر استكمال الاختبار", str(exc), parent=self.root)
            return
        self.current_topic = self.engine.topic
        self.current_user_id = self.engine.user_id
        user = next((item for item in self.database.list_users() if item["id"] == self.current_user_id), None)
        self.current_user_name = user["name"] if user else ""
        self._question_number = len(self.engine.used_ids)
        if question is None:
            self._show_results()
        else:
            self._render_question(question)

    def _render_question(self, question: dict[str, Any] | None = None) -> None:
        question = question or self.engine.current_question()
        if not question:
            self._show_results()
            return
        self._question_number += 1
        page = self._clear()
        self._header(page, f"اختبار {self.current_topic}", f"السؤال {self._question_number} من {self.engine.planned_count} • المستوى: {('سهل', 'متوسط', 'صعب')[question['difficulty'] - 1]}")
        card = self._card(page, padding=26)
        ttk.Label(card, text=question["text"], style="Question.TLabel", anchor="e", justify="right", wraplength=840).pack(fill="x", pady=(0, 18))
        self.answer_var = tk.IntVar(value=-1)
        for index, option in enumerate(question["options"]):
            ttk.Radiobutton(
                card,
                text=f"{chr(65 + index)}.  {option}",
                variable=self.answer_var,
                value=index,
                style="TRadiobutton",
            ).pack(fill="x", anchor="e", pady=3)
        actions = ttk.Frame(page)
        actions.pack(fill="x", pady=12)
        ttk.Button(actions, text="تأكيد الإجابة", style="Primary.TButton", command=self.submit_answer).pack(side="right")
        ttk.Button(actions, text="العودة للرئيسية", command=self.confirm_exit).pack(side="right", padx=10)

    def submit_answer(self) -> None:
        selected = self.answer_var.get()
        if selected not in range(4):
            messagebox.showinfo("اختر إجابة", "حدد اختيارًا واحدًا قبل التأكيد.", parent=self.root)
            return
        try:
            result = self.engine.submit(selected)
        except (ValueError, RuntimeError) as exc:
            messagebox.showerror("تعذر حفظ الإجابة", str(exc), parent=self.root)
            return
        if result["finished"]:
            self._show_results()
        else:
            self._show_feedback(result)

    def _show_feedback(self, result: dict[str, Any]) -> None:
        page = self._clear()
        heading = "إجابة صحيحة" if result["is_correct"] else "إجابة غير صحيحة"
        self._header(page, heading, f"{result['answered_count']} من {result['planned_count']} سؤالًا")
        card = self._card(page, padding=26)
        ttk.Label(card, text=result["question_text"], style="Question.TLabel", anchor="e", justify="right", wraplength=840).pack(fill="x", pady=(0, 16))
        correct_text = result["options"][result["correct_index"]]
        ttk.Label(card, text=f"الإجابة الصحيحة: {correct_text}", style="Card.TLabel", anchor="e", justify="right", wraplength=840).pack(fill="x", pady=6)
        ttk.Label(card, text=f"التوضيح: {result['explanation']}", style="Card.TLabel", anchor="e", justify="right", wraplength=840).pack(fill="x", pady=6)
        actions = ttk.Frame(page)
        actions.pack(fill="x", pady=12)
        ttk.Button(actions, text="السؤال التالي", style="Primary.TButton", command=self._render_question).pack(side="right")

    def _show_results(self) -> None:
        if self.engine.session_id is None or self.current_user_id is None:
            self.show_home()
            return
        report = build_session_report(self.database, self.engine.session_id, self.current_user_id, self.current_topic)
        page = self._clear()
        self._header(page, "نتيجة الاختبار", self.current_topic)
        card = self._card(page)
        percent = round(report["accuracy"] * 100)
        ttk.Label(card, text=f"النتيجة: {report['correct']} من {report['attempts']} ({percent}%)", style="Question.TLabel", anchor="e").pack(fill="x", pady=(0, 10))
        ttk.Label(card, text="الأداء حسب الصعوبة", style="Card.TLabel", anchor="e").pack(fill="x", pady=(4, 8))
        difficulty_names = {"1": "سهل", "2": "متوسط", "3": "صعب"}
        if report["by_difficulty"]:
            for level, stats in report["by_difficulty"].items():
                label = difficulty_names.get(level, level)
                ttk.Label(card, text=f"{label}: {stats['correct']} / {stats['attempts']} ({round(stats['accuracy'] * 100)}%)", style="Card.TLabel", anchor="e").pack(fill="x", pady=2)
        ttk.Label(card, text="توزيع الأسئلة الفعلي في هذا الاختبار", style="Card.TLabel", anchor="e").pack(fill="x", pady=(10, 4))
        for level, share in report["difficulty_distribution"].items():
            ttk.Label(
                card,
                text=f"{difficulty_names[level]}: {share['count']} سؤالًا ({round(share['percent'])}%)",
                style="Card.TLabel",
                anchor="e",
            ).pack(fill="x", pady=2)
        if len(report["by_topic"]) > 1:
            ttk.Label(card, text="الأداء حسب الموضوع", style="Card.TLabel", anchor="e").pack(fill="x", pady=(10, 4))
            for topic, stats in report["by_topic"].items():
                ttk.Label(card, text=f"{topic}: {stats['correct']} / {stats['attempts']} ({round(stats['accuracy'] * 100)}%)", style="Card.TLabel", anchor="e").pack(fill="x", pady=2)
        if report["historical_by_topic_difficulty"]:
            ttk.Label(card, text="حالة تقدير كل مستوى", style="Card.TLabel", anchor="e").pack(fill="x", pady=(10, 4))
            for topic, level_history in report["historical_by_topic_difficulty"].items():
                for level, prior in level_history.items():
                    if prior["low_data"]:
                        label = difficulty_names[level]
                        ttk.Label(card, text=f"بيانات {label} في {topic} أولية ({prior['attempts']} محاولات سابقة).", style="Card.TLabel", anchor="e").pack(fill="x", pady=1)
        history = report["historical_topic"]
        ttk.Label(card, text=f"سجلك في الموضوع: {history['correct']} / {history['attempts']} ({round(history['accuracy'] * 100)}%)", style="Card.TLabel", anchor="e").pack(fill="x", pady=(10, 3))
        if report["low_data"]:
            ttk.Label(card, text="تقدير مستوى أو أكثر ما زال مبدئيًا؛ نحتاج إلى خمس محاولات في الموضوع والصعوبة نفسيهما ليصبح أكثر ثباتًا.", style="Card.TLabel", anchor="e", wraplength=840).pack(fill="x", pady=(8, 0))
        actions = ttk.Frame(page)
        actions.pack(fill="x", pady=12)
        ttk.Button(actions, text="اختبار جديد", style="Primary.TButton", command=self.show_home).pack(side="right")
        ttk.Button(actions, text="ملخص الأداء", command=self.show_history).pack(side="right", padx=10)

    def show_history(self) -> None:
        if self.current_user_id is None:
            messagebox.showinfo("ملف المستخدم", "اختر ملف مستخدم أو أنشئ ملفًا لعرض الأداء.", parent=self.root)
            return
        report = build_user_report(self.database, self.current_user_id)
        page = self._clear()
        self._header(page, f"ملخص أداء {self.current_user_name}", "كل الجلسات المحفوظة على هذا الجهاز")
        card = self._card(page)
        ttk.Label(card, text=f"الإجابات الصحيحة: {report['correct']} من {report['attempts']} ({round(report['accuracy'] * 100)}%)", style="Question.TLabel", anchor="e").pack(fill="x", pady=(0, 12))
        ttk.Label(card, text="حسب الموضوع", style="Card.TLabel", anchor="e").pack(fill="x", pady=4)
        if not report["by_topic"]:
            ttk.Label(card, text="لا توجد محاولات محفوظة بعد.", style="Card.TLabel", anchor="e").pack(fill="x", pady=4)
        for topic, stats in report["by_topic"].items():
            ttk.Label(card, text=f"{topic}: {stats['correct']} / {stats['attempts']} ({round(stats['accuracy'] * 100)}%)", style="Card.TLabel", anchor="e").pack(fill="x", pady=2)
        if report["low_data"]:
            ttk.Label(card, text="التقدير مبدئي حتى تتوفر خمس محاولات على الأقل.", style="Card.TLabel", anchor="e").pack(fill="x", pady=(8, 0))
        ttk.Button(page, text="العودة للرئيسية", command=self.show_home).pack(anchor="e", pady=12)

    def confirm_exit(self) -> None:
        if messagebox.askyesno("إنهاء الاختبار", "هل تريد إنهاء الاختبار الحالي والعودة؟", parent=self.root):
            self.engine.finish()
            self.show_home()

    def close_application(self) -> None:
        """Leave unfinished sessions resumable; all answers are committed immediately."""
        self.database.close()
        self.root.destroy()

