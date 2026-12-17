# 3D-реконструкция помещений по фотографиям

**Этап 7. Демонстрационный прототип 0.4.0.** Android фиксирует набор фотографий в Room и через WorkManager передаёт JPEG на FastAPI. Сервер выполняет SfM через COLMAP, плотную реконструкцию и текстурирование через OpenMVS. Приложение скачивает GLB, проверяет файл и регистрирует модель на устройстве.

Из карточки можно открыть последнюю успешную модель или выбрать результат в истории. Просмотр текстур и экспорт в самостоятельный GLB работают без повторного обращения к серверу. Масштаб относительный.

**[Запуск сервера, установка debug APK на смартфон и сценарий демонстрации](docs/DEMO.md)**. Для подготовленной USB-сборки используйте `adb reverse tcp:8000 tcp:8000`. Для просмотра нужен OpenGL ES 3.0.

[Настройка соединения и API](docs/INTEGRATION.md) · [Полная реконструкция без Android](#full) · [Отдельный запуск SfM](#sfm).

| Где искать | Содержание |
| --- | --- |
| [android/](android/) | Kotlin, Compose, Material 3, MVVM, Hilt, Navigation Compose, Room, Flow, OpenGL ES 3.0 и Storage Access Framework |
| [backend/](backend/) | FastAPI, Uvicorn, Pillow, OpenCV, pycolmap, OpenMVS, plyfile, trimesh и тесты |
| [ТКР.docx](ТКР.docx) | Исходные требования и архитектура в разделах 4 и 5 |
| [AGENTS.md](AGENTS.md) | Границы модулей и правила изменений |
| [Состояние реализации](docs/IMPLEMENTATION_STATUS.md) | Все идентификаторы требований, проверки и ограничения |
| [Устройство SfM](docs/SFM.md) | Параметры, различия с ТКР, структура результата и ограничения |
| [Плотная реконструкция и GLB](docs/MVS.md) | Установка OpenMVS, параметры, промежуточные файлы, диагностика и проверка результата |
| [COLMAP и OpenMVS](docs/NATIVE_TOOLS.md) | Установка для Windows x64, выбор CPU/GPU и фактические результаты |

## Android

Для воспроизведения сборки установите Android Studio с поддержкой [Android Gradle Plugin 9.2](https://developer.android.com/build/releases/agp-9-2-0-release-notes). В SDK Manager установите Android SDK Platform 37, Build-Tools 36.0.0 и Platform-Tools. Проверенная среда использует JBR 21 из Android Studio. Целевая версия байткода Java — 17, `minSdk` — 23, `compileSdk` и `targetSdk` — 37. Это параметры прототипа, выбранные при настройке.

1. В Android Studio откройте каталог `android/`, где находится `settings.gradle.kts`.
2. Выберите встроенный JDK для Gradle, дождитесь синхронизации. Первый запуск требует доступа к репозиториям зависимостей.
3. Выберите конфигурацию `app` и эмулятор или устройство с Android 6.0 и выше. Нажмите **Run**. При первом запуске появится «Проектов пока нет». Нажмите **Создать проект**, введите название и подтвердите создание. После повторного запуска откройте сохранённый проект из списка.

### Как собрать фотографии комнаты

1. В карточке выберите **Добавить фото**. При выборе **Камера** разрешите доступ, нажимайте кнопку съёмки для каждого кадра и завершите серию кнопкой **Готово**. Снимки камеры сохраняются внутри проекта.
2. Для **Галереи** достаточно системного выбора фотографий. Если отказать в доступе к камере, галерея останется доступна. Выберите несколько JPEG. Приложение проверит каждый файл, покажет число принятых кадров и укажет номера и причины отказов.
3. Перемещайтесь по комнате, оставляя общие детали на соседних кадрах. Снимите углы и проёмы хотя бы с трёх разных точек. Избегайте смаза, смены освещения и перемещения предметов.
4. Нажмите миниатюру, затем **Исключить из набора**. Вернуть кадр можно из раздела **Исключённые** или повторным добавлением того же JPEG. Исключение сохраняет оригинал и историю. Удаление всего проекта после подтверждения убирает и исключённые кадры. Файлы в галерее сохраняются.
5. Запустите [сервер](#вычислительный-сервер) с [OpenMVS](docs/MVS.md#install). Добавьте не менее трёх разных снимков и нажмите **Построить модель**. На Android 17 разрешите доступ к локальной сети. Можно вернуться к списку проектов и вновь открыть карточку. Статус «Готово» означает, что проверенная модель уже зарегистрирована на устройстве.
6. Если построение завершилось ошибкой, прочитайте причину и нажмите **Повторить построение**. Приложение создаст новый запуск из текущего набора. Фотографии и ранее сохранённая модель останутся в проекте.
7. Проверьте участие снимков в истории запусков. Нажмите **Открыть модель**. Поверните вид одним пальцем, двумя измените масштаб или сдвиньте камеру. Верните **Исходный ракурс**. Выберите **Экспорт GLB** и укажите папку и имя в системном диалоге. Экспортированная копия сохранится при удалении проекта.

Оригиналы хранятся в `filesDir/projects/<id>/photos`, ориентированные миниатюры — в соседней папке `thumbnails`. В Room записываются относительные пути, размеры до поворота, исходное значение ориентации EXIF при наличии, SHA-256 и включение в набор. Повторы определяются побайтно внутри проекта после сравнения SHA-256. Имена и расширения файлов на решение не влияют.

### Из PowerShell

Код ниже предполагает стандартные пути Windows. Если SDK или Android Studio установлены в другом месте, измените значения переменных. Начинайте из корня проекта.

```powershell
$env:JAVA_HOME = "C:\Program Files\Android\Android Studio\jbr"
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
Set-Location .\android
.\gradlew.bat --no-daemon :app:assembleDebug :app:testDebugUnitTest :app:lintDebug
```

APK появится в `android/app/build/outputs/apk/debug/app-debug.apk`. Для установки и запуска из того же терминала подключите одно тестовое устройство с разрешённой отладкой или запустите эмулятор.

```powershell
& "$env:ANDROID_HOME\platform-tools\adb.exe" devices
.\gradlew.bat :app:installDebug
& "$env:ANDROID_HOME\platform-tools\adb.exe" shell am start -n ru.roomreconstruction/.MainActivity
```

Для проверки импорта, схемы, миграции и интерфейса запустите на тестовом эмуляторе `.\gradlew.bat --no-daemon :app:connectedDebugAndroidTest` из `android/`. Этот тестовый сценарий устанавливает и удаляет приложение. Используйте отдельный эмулятор без личных данных.

Используйте включённый в проект [Gradle Wrapper](android/gradle/wrapper/gradle-wrapper.properties) 9.4.1. Для macOS и Linux из `android/` можно вызвать `sh ./gradlew :app:assembleDebug`. Версии плагинов и библиотек собраны в [Version Catalog](android/gradle/libs.versions.toml). AGP использует встроенный Kotlin, компилятор Compose согласован с ним. Для Hilt и Room применяется KSP. Камера использует CameraX, галерея — системный Photo Picker с резервным системным выбором документов. Разрешения на чтение всей галереи не запрашиваются. Retrofit и OkHttp передают файлы, WorkManager продолжает запуск независимо от экрана.

### Адрес сервера

Для эмулятора в debug используется `http://10.0.2.2:8000/`. Сервер на ПК запускается командой ниже на `127.0.0.1`. Для телефона в доверенной локальной сети привяжите Uvicorn к локальному IP компьютера и задайте этот же адрес при сборке из `android/`. Например, для ПК с адресом `192.168.1.25`

```powershell
.\gradlew.bat :app:installDebug "-PBASE_URL=http://192.168.1.25:8000/"
```

В конце URL нужен `/`. В release используется HTTPS, незашифрованное соединение запрещено. Подробности и проверка обмена приведены в [инструкции по интеграции](docs/INTEGRATION.md).

## Вычислительный сервер

Проверенная версия — CPython 3.13 x64. Откройте новый PowerShell в корне проекта. При первом запуске создайте окружение. Если `backend\.venv` уже создано в этой копии проекта, пропустите команду `py -3.13 -m venv .venv`.

```powershell
Set-Location .\backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

[requirements-dev.txt](backend/requirements-dev.txt) включает [requirements.txt](backend/requirements.txt) и HTTP-клиент для тестов. Если нужен только сервер, установите `requirements.txt` и пропустите тесты. Путь к интерпретатору указан явно, активация окружения не требуется. На Linux и macOS используйте `python3.13 -m venv .venv` и `.venv/bin/python`.

В другом терминале проверьте [локальный адрес сервера](http://127.0.0.1:8000/health).

```powershell
$response = Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/health
$response.StatusCode
$response.Content
```

Ожидаются код `200` и JSON `{"status":"ok"}`. Ответ подтверждает доступность HTTP-процесса. Состояние GPU и внешних программ он не проверяет. Для остановки нажмите **Ctrl+C** в терминале Uvicorn.

<a id="full"></a>
## Полная реконструкция

В дополнение к Python-зависимостям требуется [OpenMVS 2.4.0, установка для CPU](docs/MVS.md#install). Отдельный исполняемый файл COLMAP и CUDA не требуются. Для локального запуска из `backend/` укажите каталог с перекрывающимися JPEG одного помещения, снятыми с разных позиций. Три разных кадра — минимальное условие. Для стен, проёма и предметов нужны дополнительные ракурсы.

```powershell
$python = '.\.venv\Scripts\python.exe'
& $python -m app.sfm ..\photos --full
```

Дождитесь `status=success` и кода выхода 0. Откройте `work/<runId>/model.glb` в просмотрщике glTF 2.0. Сводка `result.json` содержит статистику, список снимков, пути к модели, плотному облаку и сетке. Камеры и разреженные точки сохраняются в `sfm.json`. При ошибке смотрите `stage`, `error.message` и `error.action`. Повтор создаёт новый каталог, предыдущие вычисления сохраняются. [Состав каталога и ограничения](docs/MVS.md).

Для проверки через запущенный Uvicorn в другом терминале из `backend/` используйте, например, четыре кадра из [контрольной серии](#sample). Следующий пример в PowerShell 7 записывает файл с идентификатором запуска только при успешном ответе.

```powershell
$files = Get-ChildItem -File .\work\sample\*.jpg
$response = Invoke-WebRequest -Method Post -Uri http://127.0.0.1:8000/reconstruct `
    -Form @{photos = $files} -SkipHttpErrorCheck
if ($response.StatusCode -eq 200 -and $response.Headers['Content-Type'] -match 'model/gltf-binary') {
    $id = [string]$response.Headers['X-Run-Id']
    [IO.File]::WriteAllBytes((Join-Path $PWD "work/$id.glb"), $response.Content)
} else {
    $response.Content
}
```

`POST /reconstruct` принимает повторяющиеся поля `photos` и необязательное поле `config` с JSON, как `POST /sfm`. Запрос ожидает окончания расчёта. Успех возвращает HTTP 200, `model/gltf-binary`, `X-Run-Id` и `X-Model-Scale: relative`. При ошибке сервер возвращает JSON с HTTP 422 или 500. По результату нельзя определять размеры в метрах.

<a id="sfm"></a>
## SfM

Установите зависимости в `backend/.venv` по инструкции выше. Команды ниже выполняются из `backend/`. Чтобы сверить интерфейс установленной версии, выполните в PowerShell

```powershell
$python = '.\.venv\Scripts\python.exe'
& $python -c "import pycolmap as c; print(c.__version__, c.has_cuda); print(c.incremental_mapping.__doc__); print(c.IncrementalPipelineOptions().summary())"
```

### CLI без запуска HTTP-сервера

Укажите папку хотя бы с тремя разными JPEG. Файлы с расширениями `.jpg` и `.jpeg` читаются без обхода подкаталогов. Каждый файл проверяется по содержимому. Пример для серии в папке `photos` рядом с `backend`

```powershell
& $python -m app.sfm ..\photos
& $python -m app.sfm ..\photos --config .\sfm.example.json --work-dir .\work
```

Обе команды создают независимые запуски. Для своего опыта скопируйте [образец JSON](backend/sfm.example.json) и измените нужные поля. Без файла действуют те же значения. Код выхода 0 означает успешную разреженную реконструкцию, 1 — ошибку запуска, 2 — неверные параметры CLI или недоступную входную папку. В терминале выводятся сводка и путь к полному результату.

В `work/<runId>/result.json` находятся параметры камер, ID принятых снимков, причины исключения остальных, пространственные координаты точек и статистика. Файл `cloud.ply` можно открыть в программе просмотра облаков точек. Папка `sparse` содержит бинарную модель COLMAP. Масштаб относительный. [Подробности проверки и форматов](docs/SFM.md).

### HTTP

Запустите Uvicorn по инструкции выше. В другой консоли PowerShell из `backend/` отправьте снимки полями `photos` в одном запросе `multipart/form-data`. Необязательное поле `config` содержит текст JSON. Пример с файлами из открытой контрольной серии ниже

```powershell
curl.exe --silent --show-error http://127.0.0.1:8000/sfm `
    -F "photos=@work/sample/00000.jpg" -F "photos=@work/sample/00001.jpg" `
    -F "photos=@work/sample/00002.jpg" -F "photos=@work/sample/00003.jpg" `
    -F "config=<sfm.example.json" -o work/http-result.json
Get-Content -Raw -Encoding UTF8 work/http-result.json | ConvertFrom-Json | Select-Object runId, status, stats, error
```

`POST /sfm` ожидает завершения расчёта. HTTP 200 возвращает JSON с камерами и точками. Пути к PLY и бинарной модели относятся к серверной папке запуска. HTTP 422 обозначает ошибку набора, параметров или невозможность реконструкции. При системном сбое возвращается HTTP 500. В поле `error` передаются код, причина и рекомендация. Расчёт запускается в отдельном процессе, `GET /health` остаётся доступным. Режим предназначен для локальной проверки небольших наборов.

<a id="sample"></a>
### Воспроизводимая проверка

Интеграционные тесты требуют реальной серии. Без `SFM_TEST_IMAGES` они пропускаются. Для воспроизведения проверки на [четырёх фотографиях здания из OpenMVS v2.4.0](https://github.com/cdcseacave/openMVS/tree/v2.4.0/apps/Tests/data/images) нужны только JPEG. Следующий пример создаёт новую папку `work/sample`. Для повторной проверки с уже загруженными файлами достаточно последних двух команд.

```powershell
$sample = New-Item -ItemType Directory -Path .\work\sample -ErrorAction Stop
foreach ($number in 0..3) {
    $name = "{0:d5}.jpg" -f $number
    $source = "https://raw.githubusercontent.com/cdcseacave/openMVS/v2.4.0/apps/Tests/data/images/$name"
    Invoke-WebRequest -Uri $source -OutFile (Join-Path $sample.FullName $name)
}
$env:SFM_TEST_IMAGES = '.\work\sample'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Для полного прогона с OpenMVS выполните в том же терминале из `backend/`

```powershell
$env:MVS_TEST = '1'
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v
& .\.venv\Scripts\python.exe -m app.sfm .\work\sample --full
```

Для испытания на комнате сделайте серию с перемещением камеры и перекрытием ракурсов. Включите в кадры угол стен, проём и неподвижный предмет. Проверьте одну компоненту, минимум три регистрации, ненулевое число точек и согласованность поз с облаком. Откройте копию GLB отдельно от снимков, осмотрите текстуры и пропуски при вращении. Сравните пропорции проёма по разделу 4.8 ТКР. Затем проверьте отказ на раздельных группах без общих деталей. Результаты этапа и границы приёмки приведены в [журнале](docs/IMPLEMENTATION_STATUS.md).
