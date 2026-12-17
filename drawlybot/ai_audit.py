"""Интерфейс дополнительного AI-контроля.

AI не выбирает победителя и не влияет на криптографический результат.
Реальный локальный inference backend будет подключён отдельным адаптером,
когда будет выбран и проверен совместимый с устройством формат модели.
"""

class AIAuditUnavailable(RuntimeError):
    pass

def get_audit_number(max_value: int):
    if max_value < 1:
        raise ValueError("max_value должен быть >= 1")
    raise AIAuditUnavailable(
        "Локальная AI-модель ещё не подключена. Криптографический выбор работает независимо."
    )
