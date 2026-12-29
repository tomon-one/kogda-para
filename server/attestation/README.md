# Проверка ключа Android

Служба на Rust выдаёт одноразовое задание и передаёт ответ приложения
в JVM. Библиотека Android Key Attestation проверяет ключ и сертификаты.
При успехе nginx выдаёт приложению отдельную квоту на 30 минут. Если
проверка недоступна, расписание по-прежнему открывается с гостевой квотой.

[Запросы приложения и ответы API](../../docs/api.md#подтверждение-android)

## Сборка

Нужна Java 21. Команды выполняются из корня проекта.

```bash
git clone https://github.com/android/keyattestation.git .local/scratch/keyattestation
lib="$PWD/.local/scratch/keyattestation"
git -C "$lib" checkout --detach 32cdbd817c68e3a3d24066f679154633db088000
"$lib/gradlew" -p "$lib" --no-configuration-cache \
  -I "$PWD/server/attestation/build.init.gradle" \
  -PwhensclassAttestation="$PWD/server/attestation" installWhensClassVerifier
```

Gradle помещает скрипт `verify-android` и его зависимости в
`build/whensclass-verifier` внутри проекта библиотеки.
Для каждой цепочки верификатор запрашивает список отозванных сертификатов
по адресу `https://android.googleapis.com/attestation/status`.

## Настройка

| Переменная службы | Значение |
|---|---|
| `WHENSCLASS_ATTESTATION_VERIFIER` | Абсолютный путь к `verify-android` |
| `WHENSCLASS_ATTESTATION_SIGNER_SHA256` | SHA-256 сертификата подписи доверенного APK, 64 строчные шестнадцатеричные цифры |
| `WHENSCLASS_ATTESTATION_MAIN` | `1` разрешает проверять основной пакет наряду с tested |

Если не задан хотя бы один из первых двух параметров, оба маршрута возвращают
`404`. По умолчанию доступна только проверка tested. Оба пакета подписаны одним ключом.

## Обмен с API

nginx с модулем njs направляет оба запроса в один процесс Rust. Задание
хранится в памяти до 90 секунд и теряется при перезапуске. Служба запускает
одну JVM по первому запросу на проверку. Она обрабатывает запросы по одному.
Ещё один запрос может ждать до трёх секунд, остальные получают `429`.

В режиме `--worker` каждая строка stdin содержит пакет, `challenge`, `proof`,
подпись и сертификаты через пробел. В stdout процесс пишет тот же `challenge`
и через пробел открытый ключ (SPKI DER в Base64) или `deny`. Rust проверяет
`challenge` и передаёт ключ P-256 в nginx через внутренний заголовок
`X-WhensClass-Verified`.

Если JVM завершилась во время проверки, ответила с ошибкой протокола или
не уложилась в восемь секунд, API возвращает `503`. Следующая проверка
запустит новую JVM. Израсходованное задание повторить нельзя.
При смене протокола обновляйте верификатор, API и модуль njs вместе.
