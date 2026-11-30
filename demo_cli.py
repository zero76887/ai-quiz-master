"""Run the adaptive quiz engine in a terminal without loading Tkinter."""

from __future__ import annotations

try:  # Support both direct scripts and package imports.
    from .database import Database
    from .quiz_engine import QuizEngine
except ImportError:  # pragma: no cover - used when this file is run directly.
    from database import Database
    from quiz_engine import QuizEngine


def main() -> None:
    database = Database(":memory:")
    user = database.create_user("متعلم تجريبي")
    topics = database.list_topics()
    print("AI Quiz Master - تجربة المحرك من الطرفية")
    for number, item in enumerate(topics, start=1):
        print(f"{number}. {item['topic']} ({item['question_count']} أسئلة)")
    try:
        topic_number = int(input("اختر رقم الموضوع: "))
        topic = topics[topic_number - 1]["topic"]
        requested = int(input("كم سؤالًا؟ (الافتراضي 20) ") or 20)
        engine = QuizEngine(database)
        question = engine.start(user["id"], topic, requested)
        while question:
            print(f"\n[{len(engine.used_ids) + 1}/{engine.planned_count}] المستوى {question['difficulty']}")
            print(question["text"])
            for index, option in enumerate(question["options"], start=1):
                print(f"  {index}. {option}")
            answer = int(input("إجابتك (1-4): ")) - 1
            result = engine.submit(answer)
            print("صحيح!" if result["is_correct"] else "غير صحيح.")
            print(f"التوضيح: {result['explanation']}")
            if result["finished"]:
                question = None
            else:
                question = engine.current_question()
        attempts = database.get_attempts(user["id"], session_id=engine.session_id)
        correct = sum(bool(attempt["is_correct"]) for attempt in attempts)
        print(f"\nالنتيجة النهائية: {correct} من {len(attempts)}")
        names = {1: "سهل", 2: "متوسط", 3: "صعب"}
        for level in (1, 2, 3):
            count = sum(1 for attempt in attempts if attempt["difficulty"] == level)
            print(f"  {names[level]}: {count} ({round(count / len(attempts) * 100) if attempts else 0}%)")
    except (ValueError, IndexError) as exc:
        print(f"إدخال غير صالح: {exc}")
    finally:
        database.close()


if __name__ == "__main__":
    main()
