# Проверка Key Attestation

Python API принимает одноразовый запрос, проверяющий процесс сверяет
аттестацию официальной библиотекой Android, nginx выдаёт временный пропуск
для квоты. В публичный журнал значения запросов и пропусков не пишутся.
Служба запускает максимум два процесса проверки одновременно.

На машине разработки используется Java 21. Из корня проекта:

```bash
git clone https://github.com/android/keyattestation.git .local/scratch/keyattestation
lib="$PWD/.local/scratch/keyattestation"
git -C "$lib" checkout --detach 32cdbd817c68e3a3d24066f679154633db088000
"$lib/gradlew" -p "$lib" --no-configuration-cache \
  -I "$PWD/server/attestation/build.init.gradle" \
  -PwhensclassAttestation="$PWD/server/attestation" installWhensClassVerifier
```

Собранный каталог `build/whensclass-verifier` содержит исполняемый скрипт и
его библиотеки. Для работы нужны Java 21 и доступ к публичному списку отзыва
`https://android.googleapis.com/attestation/status`. Служба читает
`WHENSCLASS_ATTESTATION_VERIFIER` (полный путь к скрипту) и
`WHENSCLASS_ATTESTATION_SIGNER_SHA256` (SHA-256 сертификата подписи APK в
нижнем регистре). Оба пакета проекта подписываются тем же ключом. Путь и
сертификат берутся при выкладке с доверенного APK. При отсутствии этих
параметров ручки возвращают 404.

При наличии этих параметров подтверждается пакет tested. Основную сборку
подключает `WHENSCLASS_ATTESTATION_MAIN=1` при её выпуске.

При включении используется профиль `server/deploy/whensclass.conf` и
модуль njs. Маршруты проверки направляются в существующий Python API,
проверка пропуска на маршрутах чтения выполняется в nginx.
