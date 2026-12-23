# Этап 7. Android, состояние запуска и возвраты

Дата проверки — 23 декабря 2026. Связанные требования — FU_004, UI_001–UI_003, NF_001–NF_005, DATA_001, SYNC_002.

## Изменения

- Карточка проекта ведёт на экран состояния после создания запуска; история ведёт к любому его состоянию и успешной модели. Просмотрщик возвращается к состоянию, состояние — к карточке. При ошибке чтения предусмотрена ссылка на историю и повторное открытие.
- Экран состояния показывает номер сервера при его наличии, статус, этап, миниатюры и итог участия каждого кадра. Серверные группы и советы сохранены в тексте ошибки. Команда «Исправить набор» возвращает в текущий проект. Новая команда создаёт отдельный запуск.
- Координатор с общей блокировкой на операцию выполняет запросы для WorkManager и активного интерфейса. При возвращении и по кнопке обновление запускается сразу. Потеря соединения сохраняет статус и этап. При повторной связи сохраняется runId; фоновая работа продолжает действовать.
- Room v4 добавляет номер и точное время создания на сервере. При открытии карточки запрашивается серверная история и уточняются метаданные известных локальных запусков. Порядок выбора последней модели учитывает время создания и номер. Старые записи без номера используют прежнее время и идентификатор.
- Просмотрщик читает GLB в собственный проверенный буфер. При отмене системного диалога объект камеры остаётся в состоянии ViewModel. Экспорт записывает сохранённые байты и проверяет контрольную сумму копии.

## Команды и результаты

Из `backend/` выполнены `.\.venv\Scripts\python.exe -m pip check` и `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`. Зависимости согласованы. Серверный регрессионный прогон — 81 тест, 9 пропусков реальных длительных вычислений, 72 успешных. Код сервера на этапе 7 сохранён.

Для реального обмена отдельный сервер запущен из `backend/` с рабочим каталогом `work/stage7-exchange`.

```powershell
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -c "from pathlib import Path; from app.main import app; import uvicorn; app.state.work_dir=Path('work/stage7-exchange').resolve(); uvicorn.run(app,host='127.0.0.1',port=8000)"
```

Из `android/` с JBR 21 и SDK 37

```powershell
$env:JAVA_HOME = 'C:\Program Files\Android\Android Studio\jbr'
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
$env:TKR_EXCHANGE_IMAGES = (Resolve-Path '..\backend\work\test-input-kitchen-16-19').Path
.\gradlew.bat --offline --no-daemon --max-workers=3 '-Pkotlin.compiler.execution.strategy=in-process' '-PBASE_URL=http://127.0.0.1:8000/' :app:assembleDebug :app:assembleDebugAndroidTest :app:testDebugUnitTest --rerun :app:lintDebug
```

14 JVM-тестов прошли, в том числе `ModelViewerViewModelTest.cancelExportKeepsLoadedModelAndCamera` и `RunApiExchangeTest`. Реальный запрос загрузил четыре фотографии, повторил принятый запрос после изменения набора, получил 404 для чужого проекта, GLB с совпадающим SHA-256 и историю с номером и ссылкой на последнюю модель. Идентификатор запуска `67e7810e-d2d9-45d2-b851-a890cf984888`. После уточнения отображаемого времени на Android повторена сборка, 13 JVM-тестов пройдены, сетевой тест пропущен по отсутствию переменной окружения; Lint — 0 ошибок и 10 предупреждений.

## Изолированный эмулятор и миграция

Создан отдельный AVD TkrStage7 из установленного образа API 37 и запущен с WHPX, SwiftShader, OpenGL ES 3.0. Для запуска потребовалось сжатие сохранённых локальных артефактов испытаний через NTFS. Пользовательские файлы не удалялись. Сначала установлена APK этапа 6 и создан проект MigrationStage7. Затем установлена APK этапа 7 с `adb install -r`. Приложение открылось и показало ранее созданный проект. Схема Room 4 экспортирована в `android/app/schemas/`.

Инструментальные испытания на `emulator-5560` проведены с `adb reverse tcp:8000 tcp:8000`. Четыре кадра из локальной контрольной серии скопированы в `/data/local/tmp/room-stage6/` под именами 00000.jpg–00003.jpg.

```powershell
$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
& $adb -s emulator-5560 shell am instrument -w -r -e exchange 1 ru.roomreconstruction.test/androidx.test.runner.AndroidJUnitRunner
& $adb -s emulator-5560 shell am instrument -w -r -e class 'ru.roomreconstruction.data.PhotoImportTest,ru.roomreconstruction.data.ProjectStorageTest,ru.roomreconstruction.data.RunStoreTest,ru.roomreconstruction.ui.ProjectsScreenTest' ru.roomreconstruction.test/androidx.test.runner.AndroidJUnitRunner
& $adb -s emulator-5560 shell am instrument -w -r -e class 'ru.roomreconstruction.data.RunStoreTest,ru.roomreconstruction.ui.ServerExchangeTest#exportAndRepairFailedSelection' -e reuseProject 618a97ec-ed7b-490a-a7cf-52d82f5d265f ru.roomreconstruction.test/androidx.test.runner.AndroidJUnitRunner
```

- В первом прогоне 24 инструментальных тестов единственным отказом была прежняя проверка номера схемы 3 вместо 4. После её исправления все 23 локальных теста пройдены. Проверены миграция с версии 1, импорт, работа проекта, изоляция, ограничения и история. Повторные испытания RunStore прошли.
- `realServerContinuesAfterLeavingCard` прошёл на реальной серии. Android создал проект `618a97ec-ed7b-490a-a7cf-52d82f5d265f`, запустил `5219e9ea-b471-4a46-8c40-b94b31023273`, вернулся к списку, сохранил модель и открыл просмотрщик. В журнале RoomExchange отражены MATCHING, MVS, MODEL, TEXTURING, SAVING и READY. Проверены жесты, исходный вид, отмена экспорта с неизменным изображением и переходы из модели в состояние и историю. Во время вычисления на 12 секунд удалялся и восстанавливался ADB reverse. Отдельный тест координатора проверил сохранение последнего состояния при IOException и немедленное продолжение опроса.
- `exportAndRepairFailedSelection` прошёл. Системный диалог создал копию GLB. Приложение подтвердило сохранение. Из-за ранее прерванного инструментального прогона Android присвоил файлу суффикс (1). Копия извлечена в `backend/work/stage7-exported.glb`. Длина 18 619 736 байт, SHA-256 `83b5ebb36b116cecac455e75dc06ffa03500a5b6866877bec6725e078255c3c6`. Серверная запись имеет те же параметры. Независимое чтение `validate_glb` и `trimesh.load_scene(allow_remote=False)` подтвердило 760 656 вершин, 253 552 треугольника, один материал и одну встроенную текстуру.
- Для отрицательной серии использованы три одноцветных JPEG 640 × 480 с различным содержимым. Это входные тестовые файлы, модель для них не создаётся. Реальный серверный запуск `d5dcefbe-a0ca-4ae5-91cc-4812b2c130f1` завершился ERROR на MATCHING с причиной недостатка общих деталей и списком трёх изолированных кадров. На Android проверены сообщение, кнопка «Исправить набор», возврат и открытие прежней модели из того же проекта. После включения исходных четырёх JPEG новый запуск `e6b95f3b-ac77-4fdc-9c58-44104821bdd5` принят сервером. После ухода с экрана на главный экран Android расчёт продолжился, локальный READY зафиксирован, предыдущая модель сохранена. Размер нового GLB 18 671 020 байт. В SQLite сервера нет нарушений внешних ключей.
- Ошибки автоматизации системного диалога при первоначальных прогонах выявлены и исправлены. Нажатие кнопки SAVE и ожидание возврата Compose подтверждены фактическим результатом экспорта. Нулевой файл прерванного прогона отделён от проверенного артефакта.

- После обновления тестовой APK проверены ещё шесть тестов, в том числе `missingModelLinksToHistoryAndCanReopen`. Приложение остановлено и вновь запущено при отключённом ADB reverse. Модель последнего успеха временно переименована в тестовом хранилище. Интерфейс показал причину, предложил повторное открытие, вернул к истории. После восстановления файла модель открылась из истории без сервера. Файл и соединение восстановлены. Проверены также отказ при подмене серверного номера и разбор этапа MESH_VERIFICATION.
- Итого успешно выполнены 26 различных инструментальных тестов по нескольким прогонам. Финальная сборка `:app:assembleDebug :app:assembleDebugAndroidTest :app:testDebugUnitTest :app:lintDebug` успешна. APK — `artifacts/RoomReconstruction-0.6.0-stage7-debug.apk`, SHA-256 `fb20a535306b9fb52139bd921316a6e97f3e67b814e695a4167d5f969618a91f`.

Команда отдельного испытания без сети

```powershell
& $adb -s emulator-5560 shell am force-stop ru.roomreconstruction
& $adb -s emulator-5560 reverse --remove tcp:8000
try {
    & $adb -s emulator-5560 shell am instrument -w -r -e class 'ru.roomreconstruction.data.RunStoreTest,ru.roomreconstruction.ui.ServerExchangeTest#missingModelLinksToHistoryAndCanReopen' -e reuseProject 618a97ec-ed7b-490a-a7cf-52d82f5d265f ru.roomreconstruction.test/androidx.test.runner.AndroidJUnitRunner
} finally {
    & $adb -s emulator-5560 reverse tcp:8000 tcp:8000
}
```

## Изменённые файлы

- `data/` — ReconstructionCoordinator.kt, RoomModelRepository.kt, RoomProjectRepository.kt, RunStore.kt, local/GlbVerifier.kt, local/ProjectDao.kt, local/ProjectDatabase.kt, local/ProjectEntities.kt, local/RunDao.kt, remote/ReconstructionApi.kt.
- `domain/` — ModelRepository.kt, Project.kt, StartReconstructionUseCase.kt.
- `ui/` — ReconstructionNavHost.kt, projects/PhotoViewer.kt, projects/ProjectDetailsScreen.kt, projects/ProjectDetailsViewModel.kt, projects/RunHistoryCard.kt, новые projects/RunStatusScreen.kt и projects/RunStatusViewModel.kt, viewer/ModelViewerScreen.kt и viewer/ModelViewerViewModel.kt. Дополнены `strings.xml` и экспорт схемы Room 4.
- Тесты JVM — RunApiExchangeTest.kt, ModelViewerViewModelTest.kt. Инструментальные — ProjectStorageTest.kt, RunStoreTest.kt, ServerExchangeTest.kt.
- Документация — README.md, docs/DEMO.md, docs/INTEGRATION.md, docs/IMPLEMENTATION_STATUS.md, docs/tkr-status.md и данный протокол.

## Ограничения

Проверка выполнена на эмуляторе API 37, физическое устройство не использовалось. Контрольная серия охватывает фрагмент интерьера. Полное испытание пропорций и качества помещения относится к этапу 10. Системные отказы записи и нехватки места — к этапу 9. Удаление и изоляция проектов на сервере входят в этап 8. Тестовые проекты, файлы и AVD находятся в локальном игнорируемом каталоге.
