# Этап 6. Текстура, автономный GLB и регистрация

Проверки 21–22 декабря 2026. Связанные требования — FU_003, REC_004–REC_006, DB_003 и SYNC_002–SYNC_003. [Матрица готовности](tkr-status.md).

## Реальная серия и контрольный вид

Использованы четыре локальных JPEG 779 × 520 из серии VGGT kitchen, кадры 16–19. Расчёт на CPU через pycolmap 4.2.1 и OpenMVS 2.4.0. Файлы в `backend/work/` не входят в Git. Два независимых расчёта одной серии дали близкие, но разные сетки.

| Наблюдение | CLI | Retrofit → Uvicorn |
| --- | ---: | ---: |
| Зарегистрированные камеры | 4 | 4 |
| Совпадения при сверке до TextureMesh | 1 781 / 1 854 | 1 785 / 1 854 |
| Треугольники с текстурой | 247 441 | 247 431 |
| Вершины GLB | 742 323 | 742 293 |
| Материалы и встроенные текстуры | 1 и 1 | 1 и 1 |
| Размер в байтах | 18 185 076 | 18 193 780 |

- CLI сохранил `stage6-real/91d7003892ca48e0b4b8f0b5bee559a4/model.glb`. SHA-256 — `13a0d0cbadbbc2c74c3cd179dc03bf823b9fcadd9ff156ab88ff9adee5e2d8ab`. Из 249 052 наблюдаемых граней оставлены грани с пригодной развёрткой. Геометрия переведена в базис первой камеры общим поворотом и переносом. Масштаб относительный. Встроен один JPEG 2048 × 2048.
- В пустой временный каталог скопирован только GLB. При загрузке через trimesh запрещены внешние ресурсы и сетевые соединения. Текстура доступна из BIN. Контрольный вид `stage6-render.png` получен на CPU из загруженных треугольников, с буфером глубины и перспективной интерполяцией UV. На изображении 780 × 520 видны жёлтая игрушечная машина и фактура поверхности под ней. На краях остались пробелы. Проверка показывает текстурирование фрагмента интерьера. Оценка пропорций по NF_004 требует отдельной контрольной съёмки.
- В финальном HTTP-прогоне `a3f1cf1c-12fb-4a4b-b77b-7303163ce5b6` скачивание вернуло HTTP 200. В SQLite каталога `stage6-final-http` одна модель и статус READY. Повторное чтение файла, счётчики сверки, размер и SHA-256 `a77bf3135d849d2cd625a6cbae43ea14df697861ef8c89933b8ae05fa07acdb1` согласуются с записью и отчётом. При проверке внешних ключей нарушений нет.

## Что проверяют тесты

- `test_glb` и `GlbLimitsTest` проверяют ограничения экспорта и приёма. В серверных тестах допустимы 67 108 864 байта и сторона атласа 4096 пикселей. На 67 108 865 байтах или 4097 пикселях возникает отказ с указанием размеров. Проверены неверные индексы, вершины, UV за пределами [0, 1], вырожденное покрытие, объединение двух материалов с сохранением цветов. Для нескольких карт добавлены защитные края и пересчёт UV.
- `test_sfm_api` загружает отдельно сохранённый результат реального конвейера с запретом внешних запросов и проверяет цвет текстуры. Сервер перед регистрацией перечитывает заголовок, JSON, BIN, геометрию, индексы и встроенное изображение, сверяет отчёт и SHA-256.
- `test_registration` использует отдельные временные копии двух реальных реконструкций. Проверены потеря подтверждения до и после фиксации, повторное чтение отчёта после недоступности SQLite, обратный порядок регистрации при равном времени создания, чужой проект, другой номер и проход, неверная сумма. Повтор не запускает вычисления. Повреждённый GLB даже с пересчитанной суммой и слишком большой файл не регистрируются. Изменение байтов после регистрации при той же длине блокирует скачивание.
- `test_jobs` и `RunApiExchangeTest` проверяют HTTP и совместимость. Сверка передаётся как `stageDetail=MESH_VERIFICATION` при прежнем `currentStage=MESH_GENERATION`. Обмен с Android-кодом выполнялся на JVM. После приёма заявки изменена подборка проекта, повторён запрос того же запуска, отклонён доступ из чужого проекта, проверена загрузка GLB.

## Воспроизведение

В PowerShell из `backend/` с [установленными инструментами](MVS.md) и указанной серией выполнены команды

```powershell
$env:PYTHONUTF8 = '1'
$env:SFM_TEST_IMAGES = 'work/test-input-kitchen-16-19'
$env:MVS_TEST = '1'
.\.venv\Scripts\python.exe -m pip check
.\.tools\ruff\bin\ruff.exe check app tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m app.sfm work/test-input-kitchen-16-19 --work-dir work/stage6-real --full
```

Полный прогон занял 430,109 с. Все 81 серверный тест прошли без пропусков, включая испытания с COLMAP и OpenMVS. Ruff и pip check ошибок не обнаружили.

Для обмена использован отдельный экземпляр Uvicorn в `backend/`. Для нового прогона выберите отдельную рабочую папку.

```powershell
.\.venv\Scripts\python.exe -c "from pathlib import Path; from app.main import app; import uvicorn; app.state.work_dir=Path('work/stage6-final-http').resolve(); uvicorn.run(app,host='127.0.0.1',port=8000)"
```

В другом терминале из `android/` с JBR 21 и локальным кэшем Gradle

```powershell
$env:JAVA_HOME = 'C:\Program Files\Android\Android Studio\jbr'
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
$env:TKR_EXCHANGE_IMAGES = (Resolve-Path '..\backend\work\test-input-kitchen-16-19').Path
.\gradlew.bat --offline --no-daemon --max-workers=3 '-Pkotlin.compiler.execution.strategy=in-process' '-PBASE_URL=http://127.0.0.1:8000/' :app:assembleDebug :app:assembleDebugAndroidTest :app:testDebugUnitTest --rerun :app:lintDebug
```

Обе сборки прошли, выполнены 13 JVM-тестов без пропусков. Lint показал 0 ошибок и 10 предупреждений. APK для [подключения по USB](DEMO.md) — `artifacts/RoomReconstruction-0.6.0-stage6-debug.apk`. SHA-256 совпадает с результатом Gradle и равен `2827f799bb2551ba4424b6dc3109654849d57b12e0e4cfd5d80512df85094680`. Подпись v1 и v2 проверена. Список устройств и список AVD пусты. Инструментальные тесты, запись в Room и показ этапов на телефоне в этом прогоне не проверялись.

## Изменённые файлы

- В `backend/app/reconstruction/` изменены `export.py`, `glb.py`, `openmvs.py`, `worker.py`, `workspace.py`. В `backend/app/` изменены `jobs.py` и `runs.py`.
- В `backend/tests/` добавлен `test_registration.py`, обновлены `test_glb.py`, `test_jobs.py`, `test_sfm_api.py`.
- В Android изменены `ReconstructionCoordinator.kt`, `RoomModelRepository.kt`, `RunStore.kt`, `GlbVerifier.kt`, `ReconstructionApi.kt`, `Project.kt`, `ProjectDetailsScreen.kt`, `strings.xml`. Добавлен `GlbLimitsTest.kt`. Схемы баз данных не менялись.
- Обновлены `README.md`, `docs/DEMO.md`, `docs/INTEGRATION.md`, `docs/MVS.md`, `docs/IMPLEMENTATION_STATUS.md`, `docs/tkr-status.md`. Добавлен этот протокол.
