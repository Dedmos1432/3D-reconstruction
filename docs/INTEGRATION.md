# Android и вычислительный сервер · прототип 0.6.0

Для [готовой USB-сборки](DEMO.md) запустите сервер на `127.0.0.1` и подключите порт через `adb reverse tcp:8000 tcp:8000`. Ниже описаны сборка для эмулятора с настройками по умолчанию и вариант для Wi-Fi.

## Запуск в локальной сети

1. Подготовьте [Python и Android](../README.md) и [OpenMVS 2.4.0](MVS.md#install). Для очереди нужен один процесс Uvicorn без `--reload` и дополнительных worker-процессов. Запускайте из `backend/`.
2. Для эмулятора выполните `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000`. Debug-приложение обращается к ПК через `http://10.0.2.2:8000/`.
3. Для физического телефона используйте доверенную локальную сеть. Узнайте адрес компьютера командой `ipconfig`. Для примера ниже замените `192.168.1.25` на адрес своего интерфейса. Разрешайте входящие подключения к порту только в доверенной сети. На сервере нет аутентификации, при HTTP изображения передаются без шифрования. Не публикуйте порт в интернете.

```powershell
# На компьютере из backend/
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 192.168.1.25 --port 8000
# В другом терминале из android/
.\gradlew.bat :app:installDebug "-PBASE_URL=http://192.168.1.25:8000/"
```

Проверьте в браузере устройства адрес сервера с путём `/health`. Ожидается `{"status":"ok"}`. В Android Studio адрес можно задать свойством Gradle `BASE_URL` в пользовательском `~/.gradle/gradle.properties` перед сборкой. Используйте завершающий слеш. Вариант debug разрешает HTTP через отдельный манифест. В основном манифесте HTTP запрещён. Для release задайте адрес HTTPS с доверенным сертификатом. В release схема HTTP в адресе сборки заменяется на HTTPS, порт сохраняется. Uvicorn из примера сам по себе TLS не предоставляет.

Для [Android 17 при targetSdk 37](https://developer.android.com/privacy-and-security/local-network-permission) приложение запрашивает разрешение `ACCESS_LOCAL_NETWORK` после выбора камеры или галереи, а также при построении, если разрешения всё ещё нет. Отказ оставляет доступными проекты, импорт, просмотр и управление снимками. Для повторного разрешения можно открыть настройки приложения.

## Проекты и импорт

В [API проектов](../backend/app/api/projects.py) передаются исходные байты JPEG. Локальный путь устройства не используется. Все идентификаторы в URL и теле относятся к клиентским ключам.

| Запрос | Данные и результат |
| --- | --- |
| `PUT /api/projects/{projectId}` | Поле формы `name`. Создаёт проект один раз. Возвращает `projectId`, внутренний целочисленный `id`, имя и список `includedIds`. Другое имя с тем же ключом даёт HTTP 409 |
| `POST /api/projects/{projectId}/photos` | Multipart с повторяющимся `photos` и необязательными `photoIds` по одному на файл. Ответ содержит `projectId` и массив `results` в исходном порядке. У каждого элемента есть `index` от 1 и `result`. Коды `added`, `restored`, `duplicate` содержат `photoId`. При отклонении есть `message` |
| `PUT /api/projects/{projectId}/photos/{photoId}?included=false` | Исключает фото. Значение `true` возвращает кадр при наличии места. Файлы и история сохраняются |

На сервере каталог хранится в `work/projects/projects.sqlite3`, рядом находятся неизменные оригиналы и ориентированные миниатюры. Файловая система должна поддерживать жёсткие ссылки внутри одного каталога. Метаданные фиксируются после сохранения обоих файлов. Перед декодированием ограничиваются число байтов, размеры кадра и EXIF. После декодирования сверяются размеры. Предел 80 действует и при возврате кадра.

Android обрабатывает файлы последовательно в порядке, выданном системным выбором. Запрашивает упорядоченный выбор, если его поддерживает система. Каждый новый допустимый файл отправляется отдельно. Перед отправкой приложение передаёт отложенные исключения известных снимков. При отсутствии связи сохраняется локальная копия с отдельным сообщением. При запуске M3 отправляет ссылки на уже сохранённые кадры. Если часть фото есть только на устройстве, M3 может дослать их при неизменном локальном наборе. Неизвестные устройству активные кадры на сервере не исключаются. Удаление на телефоне не очищает сервер.

## Обмен

[REST API](../backend/app/api/reconstructions.py) использует идентификаторы из 1–80 латинских букв, цифр, дефисов и подчёркиваний с исключением служебных имён Windows. Android генерирует UUID. Клиент не передаёт пути к своим файлам.

| Запрос | Ответ |
| --- | --- |
| `GET /health` | HTTP 200 для работающего HTTP-процесса |
| `POST /api/projects/{projectId}/runs` | Поля формы `runId`, повторяющиеся `photoIds`, необязательные `photoHashes` в том же порядке и `config` в JSON. HTTP 202 и поля `projectId`, `runId`, `runNumber` после фиксации |
| `GET /api/projects/{projectId}/runs` | История по убыванию времени создания и номера, `latestModelRunId` для последнего успеха |
| `GET /api/reconstructions/{runId}?projectId=…` | Состав, статус, этап, номер прохода, ошибка и итоги участия. Для нового API неверный или отсутствующий проект даёт 404 |
| `GET /api/reconstructions/{runId}/model?projectId=…` | GLB при READY с `X-Run-Id` и `X-Model-Scale: relative`. До готовности и при ошибке возвращается 409 |
| `POST /api/reconstructions` | Совместимость с 0.5. Multipart с `projectId`, `runId`, `photoIds`, `photos` и необязательным `config`. При пустом каталоге заполняет его проверенными JPEG. Для таких запусков клиент 0.5 может читать статус и GLB по одному runId |

Пример для четырёх [контрольных JPEG](../README.md#sample) в PowerShell из `backend/`

```powershell
$base = 'http://127.0.0.1:8000/api'
$project = [guid]::NewGuid().ToString()
$id = [guid]::NewGuid().ToString()
$url = "$base/projects/$project"
curl.exe -fsS -X PUT -F "name=Кухня" $url
curl.exe -fsS -F "photoIds=a" -F "photos=@work/sample/00000.jpg" `
    -F "photoIds=b" -F "photos=@work/sample/00001.jpg" `
    -F "photoIds=c" -F "photos=@work/sample/00002.jpg" `
    -F "photoIds=d" -F "photos=@work/sample/00003.jpg" "$url/photos"
$receipt = curl.exe -fsS -F "runId=$id" -F "photoIds=a" -F "photoIds=b" `
    -F "photoIds=c" -F "photoIds=d" "$url/runs" | ConvertFrom-Json
if ($receipt.runId -ne $id) { throw "Сервер не подтвердил запуск" }
do {
    Start-Sleep -Seconds 2
    $run = Invoke-RestMethod "$base/reconstructions/${id}?projectId=$project"
    $run | Select-Object runId, status, currentStage, error
} while ($run.status -in 'QUEUED','PROCESSING')
if ($run.status -eq 'READY') {
    Invoke-WebRequest "http://127.0.0.1:8000$($run.modelUrl)" -OutFile "work/$id.glb"
    (Get-FileHash "work/$id.glb" -Algorithm SHA256).Hash -eq $run.modelSha256
}
```

При импорте сервер проверяет JPEG и сравнивает дубликаты по содержимому. В транзакции запуска проверяются 3–80 уникальных ID, точное совпадение с активным набором, наличие и длина оригиналов, совпадение переданных хешей с каталогом. При чтении рабочий процесс пересчитывает SHA-256. Неверный запрос даёт 422, конфликт состава или повторное использование номера с другими данными даёт 409. Повтор исходного запроса возвращает 202 даже после правки проекта. В [очереди](../backend/app/jobs.py) четыре места ожидания и один выделенный процесс. При заполнении возвращается 429. Диагностические маршруты `/sfm` и `/reconstruct` работают отдельно. Во избежание конкуренции за память запускайте их при пустой очереди.

[Схема](../backend/app/runs.sql) дополняет `work/projects/projects.sqlite3` без пересоздания каталога. В `runs` хранятся номер, состояние, этап, параметры двух проходов, ключи IMG и GEO и ошибка. В `run_photos` сохранены позиции, участие и причины исключения. В `models` регистрируется один проверенный GLB вместе с переходом в READY. [Миграция версии 2](../backend/app/runs_v2.sql) добавляет ключ первого IMG и ограничивает переход на второй проход. Состав и настройки старых запусков сохраняются.

Если после удаления изолированных вершин нет единственной группы хотя бы из трёх кадров, а длинная сторона хотя бы одного исходника превышает 1600 пикселей, сервер один раз обрабатывает всю серию заново с пределом 2400. На протяжении повтора `runId`, `runNumber`, `photoIds` и статус PROCESSING сохраняются. В ответах состояния и истории меняется `passNumber`, этап возвращается к PREPARATION. Для каждого прохода есть свой каталог `work/jobs/<runId>/pass-1/` или `pass-2/`, включая собственные IMG и базу COLMAP. Успешный результат берётся из текущего прохода.

При окончательном отказе `insufficient_connectivity` в `error.details` возвращаются `passNumber`, группы `components`, изолированные ID `isolated` и исключения `excluded` с полями `photoId`, `code` и `reason`. Нумерация в сообщении начинается с 1 по порядку `photoIds`. В клиенте этот порядок соответствует миниатюрам в составе запуска. Поля `message`, `action` и `unusedPhotos` передают объяснения на русском и для предыдущей версии Android.

Ожидающие задачи продолжаются после перезапуска. Для прерванного расчёта сервер проверяет сохранённый отчёт, при его отсутствии фиксирует ошибку `interrupted`. У старых завершённых заданий 0.5 остаются исходные JSON и прямой доступ по ID, в новую SQL-историю они не переносятся. В ответе `error` содержит `code`, `message`, `action` и при наличии `details`. В конечном состоянии `usedPhotoIds` содержит ID зарегистрированных камер, `unusedPhotos` содержит остальные ID с причинами. При успехе доступны `modelUrl` и `modelSha256`. Сервер хранит данные локально без автоматической очистки.

## Координатор M3 и локальное хранение

- [UseCase](../android/app/src/main/java/ru/roomreconstruction/domain/StartReconstructionUseCase.kt) инициирует [транзакцию Room](../android/app/src/main/java/ru/roomreconstruction/data/local/RunDao.kt). При наличии минимум трёх принятых снимков фиксируются запуск, параметры, связи S(r) и статус QUEUED. Последующие включения и исключения фотографий влияют на следующий запуск.
- [Координатор](../android/app/src/main/java/ru/roomreconstruction/data/ReconstructionCoordinator.kt) ставит уникальную работу по ID. При старте приложения он проверяет незавершённые записи, включая промежуток между записью в Room и постановкой задания. [WorkManager](../android/app/src/main/java/ru/roomreconstruction/data/ReconstructionWorker.kt) сначала запрашивает состояние. Если запуск ещё не принят, отправляются ID и SHA-256. Для сервера 0.5 сохранена отправка JPEG. Опрос выполняется примерно каждые две секунды. После четырёх последовательных ошибок связи, 429 или 5xx WorkManager повторяет обмен позднее с тем же ID. В Room сохраняются последнее состояние и сообщение о проблеме.
- Допустимые переходы — QUEUED → PROCESSING → READY, QUEUED → ERROR, PROCESSING → ERROR. Реальные этапы — PREPARATION, MATCHING, SFM, MVS, MESH_GENERATION (локально MODEL), TEXTURING, SAVING. Короткие этапы могут пройти между запросами. Проценты не вычисляются.
- После серверного READY локальный статус остаётся PROCESSING на этапе SAVING. [M2](../android/app/src/main/java/ru/roomreconstruction/data/RunStore.kt) пишет временный файл в `filesDir/projects/<projectId>/models/`. [Проверка GLB](../android/app/src/main/java/ru/roomreconstruction/data/local/GlbVerifier.kt) повторно читает файл, проверяет SHA-256, контейнер, структуру, доступность сеток, границы буферов, индексы треугольников, координаты и встроенные текстуры профиля M6. Файл переименовывается в `<runId>.glb`. Регистрация модели, отчёт по кадрам и READY записываются одной транзакцией. При сбое незарегистрированный файл исключается из выдачи.
- Удаление и публикация результата используют общую блокировку проекта. Поздний результат проверяется повторно перед записью. При ошибке предыдущая модель остаётся в проекте. Повтор по кнопке создаёт другой UUID. Серверный расчёт может продолжаться после потери сети или удаления проекта на телефоне.

## Сквозная проверка на тестовом эмуляторе

Нужны запущенный Uvicorn на ПК, изолированный эмулятор API 37, `adb` в PATH и [контрольные JPEG](../README.md#sample) в `backend/work/sample`. Команды выполняются из корня репозитория в PowerShell на тестовом устройстве без личных данных. Если устройств несколько, задайте `$env:ANDROID_SERIAL` нужного эмулятора.

```powershell
Push-Location android
.\gradlew.bat :app:assembleDebug :app:assembleDebugAndroidTest
Pop-Location
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
adb install -r android/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb shell pm grant ru.roomreconstruction android.permission.ACCESS_LOCAL_NETWORK
adb shell mkdir -p /data/local/tmp/room-stage6
foreach ($file in Get-ChildItem .\backend\work\sample\*.jpg) {
    adb push $file.FullName /data/local/tmp/room-stage6/
}
adb shell am instrument -w -e exchange 1 ru.roomreconstruction.test/androidx.test.runner.AndroidJUnitRunner
adb logcat -d -s RoomExchange:I '*:S'
```

[ServerExchangeTest](../android/app/src/androidTest/java/ru/roomreconstruction/ui/ServerExchangeTest.kt) выполняется при явном параметре `exchange=1`. Тест создаёт проект, импортирует четыре JPEG через репозиторий, запускает построение из Compose, возвращается к списку, проверяет Room и вновь открывает карточку. Затем тест открывает локальную модель, возвращает исходный ракурс и проверяет переход к модели из истории. Проект остаётся на тестовом устройстве для ручной проверки [экспорта и автономного просмотра](DEMO.md#основной-показ). Сравните хеш из журнала с `modelSha256` на сервере. Для проверки отказа остановите Uvicorn, повторите построение в том же проекте и убедитесь, что при потере связи предыдущая модель доступна. Возобновите работу Uvicorn и проверьте продолжение опроса. При обычном прогоне без `exchange=1` этот тест пропускается.
