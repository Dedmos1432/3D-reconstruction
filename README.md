# 3D-реконструкция помещений по фотографиям

**Этап 2. Локальные проекты.** Приложение позволяет создать проект помещения, открыть карточку и подтвердить удаление из списка или карточки. Room хранит данные после перезапуска. Для каждого проекта приложение выделяет собственную папку во внутреннем хранилище.

Съёмка, импорт, реконструкция и открытие модели пока отключены. Приложение работает без сервера. FastAPI по-прежнему предоставляет только `GET /health`. COLMAP, OpenMVS и видеокарта NVIDIA для этого этапа не требуются.

| Где искать | Содержание |
| --- | --- |
| [android/](android/) | Kotlin, Compose, Material 3, MVVM, Hilt, Navigation Compose, Room и Flow |
| [backend/](backend/) | FastAPI, Uvicorn, зависимости Pillow и OpenCV, HTTP-тесты |
| [ТКР.docx](ТКР.docx) | Исходные требования и архитектура в разделах 4 и 5 |
| [AGENTS.md](AGENTS.md) | Границы модулей и правила изменений |
| [Состояние реализации](docs/IMPLEMENTATION_STATUS.md) | Все идентификаторы требований, проверки и ограничения |
| [COLMAP и OpenMVS](docs/NATIVE_TOOLS.md) | Установка для Windows x64, выбор CPU/GPU и фактические результаты |

## Android

Для воспроизведения сборки установите Android Studio с поддержкой [Android Gradle Plugin 9.2](https://developer.android.com/build/releases/agp-9-2-0-release-notes). В SDK Manager установите Android SDK Platform 37, Build-Tools 36.0.0 и Platform-Tools. Проверенная среда использует JBR 21 из Android Studio. Целевая версия байткода Java — 17, `minSdk` — 23, `compileSdk` и `targetSdk` — 37. Это параметры прототипа, выбранные при настройке.

1. В Android Studio откройте каталог `android/`, где находится `settings.gradle.kts`.
2. Выберите встроенный JDK для Gradle, дождитесь синхронизации. Первый запуск требует доступа к репозиториям зависимостей.
3. Выберите конфигурацию `app` и эмулятор или устройство с Android 6.0 и выше. Нажмите **Run**. При первом запуске появится «Проектов пока нет». Нажмите **Создать проект**, введите название и подтвердите создание. После повторного запуска откройте сохранённый проект из списка.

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

Для проверки схемы, миграции и интерфейса запустите на тестовом эмуляторе `.\gradlew.bat --no-daemon :app:connectedDebugAndroidTest` из `android/`. Этот тестовый сценарий устанавливает и удаляет приложение. Используйте отдельный эмулятор без личных данных.

Используйте включённый в проект [Gradle Wrapper](android/gradle/wrapper/gradle-wrapper.properties) 9.4.1. Для macOS и Linux из `android/` можно вызвать `sh ./gradlew :app:assembleDebug`. Версии плагинов и библиотек собраны в [Version Catalog](android/gradle/libs.versions.toml). AGP использует встроенный Kotlin, компилятор Compose согласован с ним. Для Hilt и Room применяется KSP. Retrofit, OkHttp, WorkManager и CameraX подключены как зависимости. Сетевых вызовов, фоновых заданий реконструкции и запросов доступа к камере пока нет.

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
