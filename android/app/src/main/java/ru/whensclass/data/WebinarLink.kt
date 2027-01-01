package ru.whensclass.data

/**
 * Ссылки из таблицы могут вести на сторонние сайты. Для неизвестных доменов показываем предупреждение,
 * но оставляем возможность открыть новую площадку. webinar.ru — прежний домен МТС Линка.
 */
private val WEBINAR_DOMAINS = listOf("mts-link.ru", "webinar.ru", "zoom.us")

/** Ведёт ли ссылка на известную площадку вебинаров (домен или его поддомен, https). */
fun isKnownWebinar(url: String): Boolean {
    val uri = runCatching { java.net.URI(url.trim()) }.getOrNull() ?: return false
    if (!uri.scheme.equals("https", ignoreCase = true)) return false
    val host = uri.host?.lowercase()?.removeSuffix(".") ?: return false
    return WEBINAR_DOMAINS.any { host == it || host.endsWith(".$it") }
}
