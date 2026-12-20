# Android и вычислительный сервер · прототип 0.5.0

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

Android обрабатывает файлы последовательно в порядке, выданном системным выбором. Запрашивает упорядоченный выбор, если его поддерживает система. Каждый новый допустимый файл отправляется отдельно. Перед отправкой приложение передаёт отложенные исключения известных снимков. При отсутствии связи сохраняется локальная копия с отдельным сообщением. При построении M3 по-прежнему передаёт все JPEG набора через прежний API и сервер проверяет его заново. Старые проекты не переносятся на сервер автоматически. Удаление на телефоне не очищает сервер.

## Обмен

[REST API](../backend/app/api/reconstructions.py) использует идентификаторы из 1–80 латинских букв, цифр, дефисов и подчёркиваний с исключением служебных имён Windows. Android генерирует UUID. Клиент не передаёт пути к своим файлам.

| Запрос | Ответ |
| --- | --- |
| `GET /health` | HTTP 200 для работающего HTTP-процесса |
| `POST /api/reconstructions` | multipart/form-data с полями `projectId`, `runId`, повторяющимися `photoIds` и `photos` в соответствующем порядке, необязательным `config` в JSON. HTTP 202 и `{"runId":"…"}` после сохранения данных |
| `GET /api/reconstructions/{runId}` | Проект, запуск, исходные ID, состояние, этап, ошибка и отчёт об участии. HTTP 404 для неизвестного запуска |
| `GET /api/reconstructions/{runId}/model` | Только при READY возвращается бинарный GLB с `X-Run-Id` и `X-Model-Scale: relative`. До готовности и при ошибке возвращается HTTP 409 |

Пример для четырёх [контрольных JPEG](../README.md#sample) в PowerShell из `backend/`

```powershell
$base = 'http://127.0.0.1:8000/api/reconstructions'
$id = [guid]::NewGuid().ToString()
curl.exe -sS -F "projectId=demo" -F "runId=$id" `
    -F "photoIds=a" -F "photos=@work/sample/00000.jpg" `
    -F "photoIds=b" -F "photos=@work/sample/00001.jpg" `
    -F "photoIds=c" -F "photos=@work/sample/00002.jpg" `
    -F "photoIds=d" -F "photos=@work/sample/00003.jpg" $base
do {
    Start-Sleep -Seconds 2
    $run = Invoke-RestMethod "$base/$id"
    $run | Select-Object runId, status, currentStage, error
} while ($run.status -in 'QUEUED','PROCESSING')
if ($run.status -eq 'READY') {
    Invoke-WebRequest "$base/$id/model" -OutFile "work/$id.glb"
    (Get-FileHash "work/$id.glb" -Algorithm SHA256).Hash -eq $run.modelSha256
}
```

До публикации задачи проверяются число файлов (3–80), уникальность идентификаторов и содержимого, декодирование JPEG и параметры. Неверный запрос получает HTTP 422. Повтор с тем же `runId`, проектом, параметрами и соответствием ID → SHA-256 получает 202 без повторного расчёта. Изменение этих данных даёт 409. В [очереди](../backend/app/jobs.py) четыре места ожидания и один вычислительный поток. При заполнении возвращается 429. Прежние диагностические `/sfm` и `/reconstruct` остаются отдельными синхронными маршрутами и разделяют ограничение на один нативный расчёт.

В `work/jobs/<runId>/` сохраняются `request.json`, входные JPEG в `inputs/`, `status.json`, метка этапа `stage.txt` и [артефакты конвейера](MVS.md). Запрос статуса читает этап с диска. После перезапуска ожидающие задачи возвращаются в очередь. Для прерванной обработки сервер использует записанный итоговый отчёт, а при его отсутствии фиксирует ошибку `interrupted`. Сведения об ошибке содержат `code`, `message`, `action` и при наличии `details`. В конечном состоянии `usedPhotoIds` содержит ID зарегистрированных камер, `unusedPhotos` содержит остальные ID с причинами. При успехе доступны `modelUrl` и `modelSha256`. Удаление проекта в приложении не удаляет серверную папку. Сервер хранит данные локально без автоматической очистки.

## Координатор M3 и локальное хранение

- [UseCase](../android/app/src/main/java/ru/roomreconstruction/domain/StartReconstructionUseCase.kt) инициирует [транзакцию Room](../android/app/src/main/java/ru/roomreconstruction/data/local/RunDao.kt). При наличии минимум трёх принятых снимков фиксируются запуск, параметры, связи S(r) и статус QUEUED. Последующие включения и исключения фотографий влияют на следующий запуск.
- [Координатор](../android/app/src/main/java/ru/roomreconstruction/data/ReconstructionCoordinator.kt) ставит уникальную работу по ID. При старте приложения он проверяет незавершённые записи, включая промежуток между записью в Room и постановкой задания. [WorkManager](../android/app/src/main/java/ru/roomreconstruction/data/ReconstructionWorker.kt) сначала запрашивает состояние. Передача JPEG через [Retrofit](../android/app/src/main/java/ru/roomreconstruction/data/remote/ReconstructionApi.kt) нужна для неизвестного серверу запуска. Во время обработки запрос повторяется примерно раз в две секунды. Долгая операция продолжает опрос в следующем окне WorkManager с прежним идентификатором. Ошибки сети, 429 и 5xx повторяются с задержкой. После четырёх последовательных сбоев локальный запуск завершается с ошибкой.
- Допустимые переходы — QUEUED → PROCESSING → READY, QUEUED → ERROR, PROCESSING → ERROR. Реальные этапы — PREPARATION, MATCHING, SFM, MVS, MESH_GENERATION (локально MODEL), SAVING. Короткие этапы могут пройти между запросами. Проценты не вычисляются.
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

[ServerExchangeTest](../android/app/src/androidTest/java/ru/roomreconstruction/ui/ServerExchangeTest.kt) выполняется при явном параметре `exchange=1`. Тест создаёт проект, импортирует четыре JPEG через репозиторий, запускает построение из Compose, возвращается к списку, проверяет Room и вновь открывает карточку. Затем тест открывает локальную модель, возвращает исходный ракурс и проверяет переход к модели из истории. Проект остаётся на тестовом устройстве для ручной проверки [экспорта и автономного просмотра](DEMO.md#основной-показ). Сравните хеш из журнала с `modelSha256` на сервере. Для проверки отказа остановите Uvicorn, повторите построение в том же проекте и убедитесь, что новая ошибка не заменила предыдущую модель. При обычном прогоне без `exchange=1` этот тест пропускается.
