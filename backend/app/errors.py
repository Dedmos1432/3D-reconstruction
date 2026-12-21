import re


class JobError(Exception):
    def __init__(self, status: int, code: str, message: str, action: str, **details):
        super().__init__(message)
        self.status = status
        self.error = {"code": code, "message": message, "action": action}
        if details:
            self.error["details"] = details


def check_id(value: str):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value) or re.fullmatch(
        r"con|prn|aux|nul|com[0-9]|lpt[0-9]", value, re.IGNORECASE
    ):
        raise JobError(
            422,
            "invalid_id",
            "Недопустимый идентификатор.",
            "Используйте латинские буквы, цифры, дефис и подчёркивание.",
        )


def missing_run():
    return JobError(
        404, "not_found", "Запуск не найден.", "Проверьте проект и номер запуска."
    )


def conflict():
    return JobError(
        409,
        "run_conflict",
        "Этот запуск связан с другими данными.",
        "Создайте новый запуск.",
    )


def wrong_selection():
    return JobError(
        409,
        "selection_changed",
        "Набор фотографий на сервере отличается.",
        "Проверьте состав проекта и повторите запуск.",
    )


def invalid_set():
    return JobError(
        422,
        "invalid_set",
        "Неверный состав запуска.",
        "Передайте от 3 до 80 разных снимков с уникальными идентификаторами.",
    )
