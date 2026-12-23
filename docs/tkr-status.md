# Состояние требований ТКР

План — «Codex_3D_FINAL.md», приложение §4 и «ТКР_3D_реконструкция.docx» §5. Цель — выполнить все требования. Состояние проверяется по результатам испытаний. Строки не являются равноценными единицами трудоёмкости.

## Аудит до изменений · 20 декабря 2026

Исходный коммит `cc1d36c`, рабочая копия чистая. В репозитории обе части. В Android остались Room v3 и миграции 1 → 2 → 3. Проверенные условия импорта из этапа 1 повторять в коде не требуется. Удаление на сервере отнесено к этапу 8, контрольная съёмка к этапу 10. Первый пробел в последовательности работ — этап 2. Снимок серии в Room и приём файлов в FastAPI не связаны серверной транзакцией. При переходе к карточке статус берётся из Room. Выход с экрана не останавливает WorkManager или уже принятый сервером расчёт. Потеря связи может привести к расхождению статусов.

- Android SDK 37 и образы API 37 установлены. При аудите `adb devices` и список AVD пусты. Для эмулятора по умолчанию задан `http://10.0.2.2:8000/`, для USB — `adb reverse tcp:8000 tcp:8000` и параметр ниже. В release нужен HTTPS.
- В `android/` с JBR 21 выполнено `.\gradlew.bat --offline --no-daemon --max-workers=3 "-Pkotlin.compiler.execution.strategy=in-process" "-PBASE_URL=http://127.0.0.1:8000/" :app:assembleDebug :app:assembleDebugAndroidTest :app:testDebugUnitTest :app:lintDebug`. Успех, 94 из 95 задач актуальны, использованы предыдущие результаты JVM. Lint без ошибок с 10 предупреждениями.
- В `backend/` выполнены `.\.venv\Scripts\python.exe -m pip check` и `.\.venv\Scripts\python.exe -m unittest discover -s tests -v` с `SFM_TEST_IMAGES=work/test-input-kitchen-16-19` и `MVS_TEST=1`. Пройдено 46 тестов за 142,992 с, включая реальный расчёт и выдачу GLB. CPython 3.13.5, SQLite 3.49.1, pycolmap 4.2.1 без CUDA, отдельный colmap в PATH не найден. Доступны InterfaceCOLMAP, DensifyPointCloud, ReconstructMesh и TextureMesh из OpenMVS 2.4.0. Фрагмент кухни не подтверждает §4.8.
- Базовые устройства и SAF указаны по [протоколу импорта](IMPORT_CHECKS.md) и [архиву испытаний](IMPLEMENTATION_STATUS.md). Имена серверных тестов относятся к `backend/tests/test_*.py`, Android — к `src/test` и `src/androidTest`. Производственные вызовы проверены по коду. Подмены геометрии или статусов не обнаружены.

## Роли и путь данных на момент аудита

| Роль | Реализация |
| --- | --- |
| M1 | Android `ui/ReconstructionNavHost.kt`, ProjectsScreen → ProjectDetailsScreen → ModelViewerScreen. Нет отдельного экрана состояния. |
| M2 | CameraScreen и PhotoActions → ImportPhotosUseCase → RoomProjectRepository → ProjectRemote → FastAPI `api/projects.py` и `projects.py`. |
| M3 | RunStore и RunDao фиксируют серию → WorkManager → Retrofit → `api/reconstructions.py` → поток JobQueue → подпроцесс worker.compute. |
| M4 | `reconstruction/preprocessing.py` → image_graph.build_graph → geometry_verification.require_scene. IMG и database.db. |
| M5 | `sfm.py`, `quality.py` и первая часть `full.py`. pycolmap, исправление дисторсии, OpenMVS, фильтрация плотного облака. |
| M6 | `surface.py`, OpenMVS ReconstructMesh и TextureMesh → export.pack_obj → glb.validate_glb. |
| M7 | RunStore.save → RoomModelRepository.open → ModelRenderer и OrbitCamera → системный экспорт. |
| M8 | Android Room, ProjectFiles. Сервер ProjectStore на SQLite, отдельные каталоги jobs, метаданные JSON. Общего хранилища запусков и ключей пока нет. |

## Состояние после этапа 2

На этапе 0 в коммите `04fa58d` подтверждено 8 требований, реализованы без полной проверки 2, частично 27, отсутствует 1. В таблице ниже отражено состояние после доработки. Подтверждение относится к указанным проверкам. Процент завершения по строкам не рассчитывается.

[Результаты испытаний и команды](run-checks.md) · [Новый протокол](INTEGRATION.md) · [Архив проверок](IMPLEMENTATION_STATUS.md)

- M1 показывает отдельное текстурирование и сообщение о потере связи. M2 передаёт недостающие снимки, если локальный набор не изменился. Данные Room v3 сохранены.
- M3 передаёт ID и SHA-256 через Retrofit. На сервере `api/reconstructions.create_run` и `jobs.JobQueue.start_run` публикуют задачу в SQLite. Отдельный процесс `jobs.serve` получает задание, вызывает конвейер и регистрирует результат.
- M8 реализован в `projects.py`, `runs.sql`, `runs.py` и `reconstruction/workspace.py`. M4 публикует IMG до SfM, M5 публикует GEO до построения сетки. M6 получает сцену по ключу. M7 по-прежнему открывает проверенный локальный файл. Полная сверка промежуточных пакетов и качества модели остаётся в следующих этапах.

## Состояние после этапа 3 · 21 декабря 2026

Перед этапом 3 были подтверждены 12 требований. Добавлены проверки IMG_001–IMG_005. [Протокол и ограничения](connectivity-checks.md) · [формат IMG](SFM.md) · [обмен с приложением](INTEGRATION.md).

M3 выполняет повтор только после отказа связности на первом проходе. M4 заново готовит исходные кадры, извлекает SIFT и проверяет все пары. M8 хранит оба IMG в разных каталогах, сохраняет их ключи и номер прохода в SQLite v2. M5 получает только прошедшую проверку серию. Код Android не изменялся. Карточка и история читают сообщения M3 через действующий формат ответа.

## Состояние после этапа 4 · 21 декабря 2026

Было подтверждено 17 требований. На этапе 4 подтверждены REC_001, REC_002 и REC_003. [Команды, результаты и ограничения проверки геометрии](geometry-checks.md).

M3 и M8 сверяют IMG с составом запуска и параметрами прохода. M5 проверяет данные M4 до запуска SfM, сохраняет попытки инициализации, наблюдения и преобразования. После проверки глубин M8 публикует GEO с ключами оригиналов для M6. Контракты Android и схема SQLite сохранены.

## Состояние после этапа 5 · 21 декабря 2026

M6 проверяет файл сетки до TextureMesh и сравнивает первые пересечения лучей с наблюдениями M5. На четырёх JPEG совпала 1 781 точка из 1 854. M3 передаёт решение в M8. Счётчики сверки сохраняются вместе с новой моделью, а при отказе остаются в ошибке запуска. [Команды и протокол этапа 5](mesh-checks.md).

Ранее были подтверждены 20 требований. Добавлено DB_001. Для REC_004 завершена сверка поверхности. Диапазон UV и проверка текстурного покрытия относятся к этапу 6 вместе с ограничениями GLB и регистрацией результата.

## Состояние после этапа 6 · 22 декабря 2026

[Протокол текстурирования и регистрации](model-checks.md) описывает два полных прогона, независимую загрузку GLB, отказы и проверки Android. Добавлены FU_003, REC_004, REC_005 и SYNC_003. Проверка интерфейса на устройстве, устойчивость к сбоям и контрольные измерения остаются отдельными задачами.

## Состояние после этапа 7 · 23 декабря 2026

[Протокол Android](android-navigation-checks.md). Проверены миграция Room, отдельный экран запуска, связь с сервером, получение реальной модели, возвраты, исправление набора и экспорт. Добавлены NF_001, DATA_001, SYNC_002, UI_002 и UI_003. Остались удаление и изоляция на сервере, системные сбои и контрольная съёмка.

## Состояние после этапа 8 · 23 декабря 2026

[Протокол удаления и изоляции](deletion-checks.md). Подтверждены FU_001, NF_003 и DATA_003. Проверены два проекта с одинаковыми фотографиями и названием, удаление при построении карт глубины, восстановление очереди и повторный запрос после успешной регистрации GLB. Следующий этап — 9, сбои и повторные операции.

## Состояние после этапа 9 · 23 декабря 2026

[Протокол сбоев и повторных операций](recovery-checks.md). Подтверждены NF_005, SY_003 и REC_006. До приёмки остались IN_003 и NF_004. Следующий этап — 10, испытания на контрольных сериях и проверка пропорций.

Подтверждено — 36. Реализовано, не проверено — 1. Частично — 0. Нет — 1. Всего 38.

| Код | Статус | Этап | Файл и функция | Проверка | Фактический результат и пробелы |
| --- | --- | --- | --- | --- | --- |
| FU_001 | Подтверждено | 1, 8 | CreateProjectUseCase.invoke, RoomProjectRepository.delete, api/projects.delete | ProjectsScreenTest, test_projects, test_snapshots | Имя, оба источника, исключение, возврат, отмена и подтверждение удаления. Проверено удаление на устройстве и сервере. |
| FU_002 | Подтверждено | 1 | PhotoActions, RoomProjectRepository.savePhoto, api/projects.add_photos | PhotoImportTest, test_projects | Смешанная серия, нумерация, причины отказа, миниатюры и сохранение остальных файлов проверены. |
| FU_003 | Подтверждено | 2–6 | ReconstructionCoordinator.start, runs.enqueue, pipeline.process_run, worker.compute | test_jobs, test_snapshots, RunApiExchangeTest, CLI | Пройден путь от фиксации серии до сверки, текстурирования и скачивания проверенного GLB. На четырёх реальных JPEG зарегистрированы четыре камеры. Обмен проверен через Retrofit на JVM. |
| FU_004 | Подтверждено | 7 | ModelViewerScreen, RoomModelRepository.open/export | ServerExchangeTest, ModelViewerViewModelTest | На Android 37 открыты успешные модели, изменён и сброшен ракурс, отменён экспорт, затем сохранена копия через SAF. SHA-256 совпал с сервером. |
| NF_001 | Подтверждено | 2, 7 | ReconstructionWorker.doWork, ReconstructionCoordinator.refresh, jobs.serve | ServerExchangeTest, test_snapshots, Uvicorn | Проверены возврат к списку после запуска и получение GLB, уход на главный экран Android после принятия исправленной серии, дальнейший расчёт и локальная готовность того же запуска. |
| NF_002 | Подтверждено | 2, 8, 9 | RunDao.finish, runs.complete/history | test_jobs, test_snapshots, ProjectStorageTest, RunApiExchangeTest | После успешной модели и реального отказа следующей попытки сохранены исходники, составы и история. Повторно скачан тот же GLB. Аварии записи проверяются отдельно в SY_003. |
| NF_003 | Подтверждено | 2, 8, 9 | RunDao.registered, runs._run/enqueue/model_path, jobs.status, deletion.retire | test_snapshots, test_jobs, ProjectStorageTest, RunApiExchangeTest | Чужие ID отклонены. Чтение статуса и GLB требует projectId также для multipart. Удаление во время MVS не изменило файлы второго одноимённого проекта. |
| NF_004 | Нет | 10 | §4.8, контроль пропорций | Два измерения одного проёма | Нет измеренной комнаты и соответствующей модели. Отклонение до 10 % не подтверждено. |
| NF_005 | Подтверждено | 7, 9 | ReconstructionCoordinator.poll, RunDao.connectionNotice, ReconstructionApi.checked | RecoveryExchangeTest, RunStoreTest, test_glb, test_projects | При потере ответа после HTTP 202 и повторном открытии Room принят результат того же запуска. Проверено различение временного сбоя и недоступного GLB. Ошибка записи не затрагивает предыдущую модель и остальные снимки. |
| SY_001 | Подтверждено | 1 | CameraScreen.captureSource, PhotoActions | Эмулятор, протокол импорта | Два снимка CameraX и системный импорт без датчика глубины. |
| SY_002 | Подтверждено | 1, 7 | PhotoActions, ModelViewerScreen | Эмулятор, архив SAF | После отказа камеры доступен Photo Picker. Сохранение через CreateDocument проверено. |
| SY_003 | Подтверждено | 2, 9 | ProjectStore.add, RunStore.enqueue, export.pack_obj, jobs.finish | test_projects, test_snapshots, test_glb, test_registration | Проверены пробная запись, отказ миниатюры, нехватка места при подготовке и упаковке GLB, прерывание публикации. Незавершённые файлы не зарегистрированы и недоступны через API. |
| IN_001 | Подтверждено | 1 | JpegImages.validate, jpeg.copy_original/read_jpeg | PhotoImportTest, test_projects | Отказы на повреждении, 479, 12001, превышении площади, 25 МиБ + 1 и EXIF 0/9. 480, 12000 и 25 МиБ допустимы. |
| IN_002 | Подтверждено | 1 | ProjectStore.add/include, RoomProjectRepository.savePhoto, RunDao.create | test_projects, PhotoImportTest | Порядок, сравнение байтов, возврат с тем же ID, 2/3 и 80/81 проверены. Вопрос фиксации состава выделен в SYNC_001. |
| IN_003 | Реализовано, не проверено | 1, 10 | ProjectDetailsScreen, strings.xml capture_tips | Галерея, осмотр подсказок | Инструкции о перемещении и перекрытии есть. Соответствие контрольной серии целого помещения не проверено. |
| IMG_001 | Подтверждено | 3 | preprocessing.prepare, ProjectStore.add | test_images, test_pipeline, test_snapshots | Поворот, отражение, оригинальные байты и миниатюра проверены. В IMG есть размеры до EXIF, после ориентации и после масштабирования, точные коэффициенты X и Y. Увеличения нет. |
| IMG_002 | Подтверждено | 3 | feature_extraction.extract/select_features, matching.match, image_graph.build_graph | test_images, test_sfm_integration, чтение database.db | Проверены сортировка и отсечка 8192 с равными откликами, центр 0,5, границы и конечность координат, 128 байт на точку, пустой кадр, все пары, L2, два соседа и строгий порог 0,8. |
| IMG_003 | Подтверждено | 3 | geometry_verification.verify/symmetric_errors/homography | test_images, test_sfm_integration, чтение двухракурсной геометрии | Проверены RANSAC для F и H, обе дистанции до 2 пикселей, минимум 15. В штатном запуске подтверждены 6 пар. H используется для диагностики плоскости, параллакс проверяется отдельно. |
| IMG_004 | Подтверждено | 3 | geometry_verification.require_scene, pipeline.process_run, runs.begin_second_pass, jobs.connectivity_error | test_images, test_pipeline, test_snapshots, Uvicorn | Тройка и изоляция, две группы, порог 1600/1601, один повтор от оригиналов, остановка до SfM и восстановление связности проверены. API выдаёт группы, причины и совет по досъёмке. Визуальная проверка Android остаётся в UI_002. |
| IMG_005 | Подтверждено | 2, 3 | image_graph.build_graph, worker.compute, workspace.publish, runs.checkpoint | test_sfm_integration, test_snapshots, чтение IMG и database.db | Сверены ID запуска, прохода, кадра и камеры, связь с JPEG, преобразования, строки точек и дескрипторов, пары с индексами, исключения с причинами и независимые базы двух проходов. |
| DB_001 | Подтверждено | 2, 5, 6 | projects.py, runs.sql, jobs.finish, runs.parameters/complete | test_projects, test_snapshots, test_jobs, SQLite после Retrofit | Проверены номера, ключи файлов, параметры обоих проходов, ошибки и метаданные GLB. В новых моделях checked_points и matched_points совпадают с отчётом. Старые записи сохранены без вымышленных чисел. |
| DB_002 | Подтверждено | 2 | runs.sql, RunStore.enqueue/complete, RunDao.create/finish | test_snapshots, test_jobs, ProjectStorageTest (архив) | Составы ABC и ABD независимы. Уникальные пары, составные ключи проекта, запрет подмены и итоги участия при успехе и отказе проверены. |
| DB_003 | Подтверждено | 2, 6 | runs.sql, RunStore.complete, RunDao.finish | test_jobs, test_snapshots, test_registration | Запись модели и READY атомарны. На запуск приходится одна модель даже после потери подтверждения. При отказе модель не выдаётся. Проверены запреты на замену и повторную регистрацию. |
| DATA_001 | Подтверждено | 2, 7, 9 | ProjectDao.observeDetails, RunDao.history, ReconstructionCoordinator.refreshProject | RunApiExchangeTest, RunStoreTest, ServerExchangeTest, RecoveryExchangeTest | При открытии доступны данные Room и запрос серверной истории. Проверены серверный номер и порядок создания, две успешные модели и неудача между ними. Прежний успех открыт после ошибки. |
| DATA_002 | Подтверждено | 1, 8 | ProjectStore.add/include, RoomProjectRepository.savePhoto | test_projects, PhotoImportTest, test_snapshots | Файлы до метаданных, откат вставки, сохранение исходников и старых связей при исключении проверены. |
| DATA_003 | Подтверждено | 8, 9 | ProjectDao.retire, DeletionWorker, jobs.supervise, deletion.retire/clean | ProjectStorageTest, RunStoreTest, test_snapshots, test_jobs, Uvicorn | Проверены каскад, остановка OpenMVS, отмена ожидающего задания, поздний результат и повтор очистки после сбоя. Внешние копии не входят в область удаления. |
| REC_001 | Подтверждено | 4 | runs.matches_inputs, img_validation.validate_img, calibration.working_intrinsics | test_geometry, test_snapshots, test_sfm_api | IMG сверен с запуском, проходом, S(r), JPEG, PNG и БД COLMAP. Проверены 8 ориентаций и 1000 → 400 → 400. Координата x = W, 127 байт, отсутствующая точка и неизвестное преобразование остановили расчёт до SfM. |
| REC_002 | Подтверждено | 4 | sfm.map_scene/reconstruct, quality.filter_model | test_geometry, test_sfm_integration, test_snapshots, CLI | Реальные 4 камеры в одной сцене, третья уникальная пара принята. 1 854 точки, у каждой ≥ 2 наблюдений с положительной глубиной, угол ≥ 2,418°, ошибка ≤ 3,914 пикселя. Проверен отказ после всех трёх пар другой серии. |
| REC_003 | Подтверждено | 4 | openmvs.undistort, depth.check_depths, surface.filter_dense, full.geometry_packet | test_mvs, test_sfm_api, test_jobs, CLI | Сверены K, R, t, коррекция и имена. В GEO оба облака, преобразования, ключи JPEG и наблюдения. 374 289 плотных точек подтверждены минимум двумя камерами, расхождение до 0,999883 %. Пустое облако блокирует сетку. |
| REC_004 | Подтверждено | 5, 6 | surface.filter_mesh, mesh_check.check_surface, openmvs, export.pack_obj | test_mesh_check, test_mvs, test_glb, test_sfm_api, CLI | До TextureMesh совпала 1 781 точка из 1 854. Проверены видимость, пределы 4 пикселя, 15 точек и 80 %, отказ до текстурирования. В GLB 247 441 треугольник с невырожденными UV в [0, 1]. Проверен контрольный вид с текстурой. |
| REC_005 | Подтверждено | 6 | export.to_gltf/pack_obj, glb.validate_glb, GlbVerifier.verify | test_glb, test_registration, test_sfm_api, GlbLimitsTest, CLI | Проверены жёсткое преобразование, заголовок, JSON, BIN, геометрия, индексы, материал и единый встроенный атлас. Проверены пределы 4096 и 64 МиБ включительно и отказ с фактическими размерами. GLB открыт без внешних ресурсов. |
| REC_006 | Подтверждено | 3–6, 9 | pipeline.failure, worker.compute, jobs.with_frames/recover_job, RunStatusDto.parse | test_geometry, test_mvs, test_snapshots, test_registration, RecoveryExchangeTest | После аварии обработчика очередь продолжила работу. Сохранены этап и причина. При отказе записи известен кадр, после SfM восстанавливаются ID камер текущего прохода. Подтверждены отказы связности, параллакса, хранилища и повреждения отчёта. |
| SYNC_001 | Подтверждено | 2 | runs.enqueue, projects.transaction, RunDao.create | test_snapshots, test_jobs, Uvicorn, RunApiExchangeTest | BEGIN IMMEDIATE фиксирует S(r) = A(p) и параметры обоих проходов. Устаревший состав, чужое фото, конфликт хеша и отказ записи не оставляют запуска. Конкурентные повторы дают одну задачу. |
| SYNC_002 | Подтверждено | 2, 3, 6, 7, 9 | runs.status, RunStatusDto.parse, ReconstructionCoordinator.poll, RunStatusScreen, RunDao.finish | test_jobs, test_snapshots, RunApiExchangeTest, RunStoreTest, ServerExchangeTest, RecoveryExchangeTest | Проверены фактические этапы, уточнение сверки сетки, сохранение runId, переход Android в READY после локальной регистрации. После отказа исправленная серия создаёт новый запуск. |
| SYNC_003 | Подтверждено | 2, 6, 9 | jobs.finish/recover_job, RunStore.complete/discard_unregistered/history, ProjectDao.observeDetails | test_jobs, test_snapshots, test_registration | Проверены проект, запуск, состояние, проход и SHA-256. Потеря подтверждения до и после фиксации, восстановление с диска и очистка без удаления зарегистрированной модели. При обратном порядке завершения и равном времени выбран больший номер. |
| UI_001 | Подтверждено | 1, 7 | ProjectsScreen, ProjectDetailsScreen, RunHistoryCard | ProjectsScreenTest, PhotoImportTest, ServerExchangeTest | На эмуляторе пройдены создание, возвраты, счётчик, нехватка, исторические составы, исключение и восстановление фотографий, подтверждение удаления локального проекта. |
| UI_002 | Подтверждено | 7 | RunStatusScreen, RunStatusViewModel.refresh, ReconstructionCoordinator.poll | RunStoreTest, ServerExchangeTest, test_snapshots | Отдельный экран показывает номер, этап, статус и кадры. Работают запрос при возврате и ручное обновление через общий координатор. Реальная ошибка связности показала изолированные кадры, команда исправления вернула в тот же проект, новая попытка завершилась успешно. |
| UI_003 | Подтверждено | 7 | ModelViewerScreen, ModelViewerViewModel, GlbVerifier.open, RoomModelRepository.export | OrbitCameraTest, ModelViewerViewModelTest, RunStoreTest, ServerExchangeTest | Поворот, приближение, смещение, сброс, отмена SAF с сохранением ракурса. Копия из проверенного буфера совпала по SHA-256 и прочитана независимо. После перезапуска без сети проверены причина недоступности GLB, переход к истории, восстановление файла и открытие модели. |
