"""Пороги правдоподобия расписания для Rust-разбора."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    """Пороги проверки структуры, объёма и дат расписания."""

    min_groups: int = 100
    min_dates: int = 5
    min_lessons: int = 500
    # Порог допускает 16 дней зимних каникул (26.12 → 11.01), но позволяет
    # обнаружить ошибку на месяц, например 14.10 вместо 14.09.
    max_gap_days: int = 25
    # Пустые даты за горизонтом планирования пропускаются. Если там уже есть пары,
    # возможна опечатка в годе.
    max_days_ahead: int = 120
    settle_min_lessons: int = 40


FULL_SHEET = Limits()
# Для фикстур из нескольких групп: структура та же, объём другой.
FIXTURE = Limits(min_groups=3, min_dates=2, min_lessons=5)
