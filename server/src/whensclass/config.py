"""Настройки службы из переменных окружения с префиксом WHENSCLASS_."""

from __future__ import annotations

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WHENSCLASS_", env_file=".env")

    spreadsheet_id: str = "1FiMov0r4UUDKT6A56NWMImpoUakDC2YDevgaOpJQ7Qc"

    # При сбое поиска можно задать gid вручную и перезапустить службу.
    sheet_gid: str | None = None

    # Для поиска gid нужен ключ Sheets API. Без него служба сообщает о сбое.
    sheets_api_key: str | None = None

    # Резервный доступ к Google через SSH в формате «пользователь@хост:порт».
    # Без адреса резерв отключён. Ключ разрешает только wc-fetch для таблицы колледжа.
    exit_ssh: str | None = None
    exit_key: str = "/etc/whensclass/exit_key"
    exit_known_hosts: str = "/etc/whensclass/exit_known_hosts"

    # Случайное имя темы ntfy служит паролем. Без темы оповещения отключены.
    ntfy_topic: str | None = None
    ntfy_url: str = "https://ntfy.sh/"

    # Закрытый ключ VAPID в base64url (32 байта, P-256). Без него Web Push отключён.
    vapid_key: str | None = None

    # Бот запускается только при наличии WHENSCLASS_VK_TOKEN. Токен не записывается на диск.
    vk_token: str | None = None

    # ID сообщества ВК, которому принадлежит токен (WHENSCLASS_VK_GROUP_ID).
    vk_group_id: int = 243323133

    state_dir: str = "var"
    # Домен для проверки срока действия сертификата.
    domain: str = "kogda-para-nsk.ru"
    timezone: str = "Asia/Novosibirsk"

    # Поиск отличает расписание от других листов по числу групп в заголовке.
    # Число дат и пар проверяется при обновлении. Неполный текущий лист отклоняется,
    # а следующий пропускается, пока колледж его заполняет.
    min_groups: int = 100
    min_dates: int = 5
    min_lessons: int = 500
    max_gap_days: int = 25
    max_days_ahead: int = 120
    # Заморозка сразу помечает прежний снимок как stale и приостанавливает загрузку.
    # Подмена SPREADSHEET_ID сбросила бы выбор листа и испортила ссылку на таблицу.
    freeze: bool = False
    # Минимальный номер сборки в X-App-Build. Более старые сборки получают 426.
    # Ноль отключает проверку. На запросы без заголовка ограничение не распространяется.
    min_build: int = 0

    # Колледж включает эти группы не во все шаблоны. Их непрочитанные дни
    # не поднимают тревогу и идут в примечание /healthz.
    quiet_groups: tuple[str, ...] = ("ld-1126", "ld-926-1", "pk-926", "s-926")

    refresh_minutes: int = 20
    # Дополнительная проверка перед звонком нужна на случай поздних изменений.
    refresh_before_lesson_minutes: int = 20
    active_hours: tuple[int, int] = (6, 23)
    http_timeout: float = 60.0
    # Только ASCII: HTTP-заголовки кириллицу не переносят.
    user_agent: str = "WhensClass/0.1 (NGOK schedule widget; student project)"

    # Сколько дней отдавать виджету по умолчанию.
    default_days: int = 3
    # Окно может пересекать границу листов. Тогда расписание собирается из двух листов.
    window_days: int = 8

    @field_validator("vk_token")
    @classmethod
    def _clean_vk_token(cls, value: str | None) -> str | None:
        """systemd сохраняет пробелы в кавычках. Токен из пробелов отключает бота."""
        if value is None:
            return None
        value = value.strip()
        return value or None


settings = Settings()
