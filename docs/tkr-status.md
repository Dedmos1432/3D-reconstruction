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

## Матрица этапа 0

Подтверждено — 8. Реализовано, не проверено — 2. Частично — 27. Нет — 1. Всего 38.

| Код | Статус | Этап | Файл и функция | Проверка | Фактический результат и пробелы |
| --- | --- | --- | --- | --- | --- |
| FU_001 | Частично | 1, 8 | CreateProjectUseCase.invoke, RoomProjectRepository.delete, projects.create | ProjectsScreenTest, test_projects | Имя, два источника, исключение, возврат и локальное удаление проверены. Удаление на сервере отсутствует. |
| FU_002 | Подтверждено | 1 | PhotoActions, RoomProjectRepository.savePhoto, api/projects.add_photos | PhotoImportTest, test_projects | Смешанная серия, нумерация, причины отказа, миниатюры и сохранение остальных файлов проверены. |
| FU_003 | Частично | 2–6 | ReconstructionCoordinator.start, worker.compute, full.finish_model | test_sfm_api, ServerExchangeTest | Получен GLB. Нет серверной фиксации серии, второго прохода и сверки сетки лучами. |
| FU_004 | Подтверждено | 7 | ModelViewerScreen, RoomModelRepository.open/export | ServerExchangeTest, архив SAF | Открытие из истории, управление видом и экспорт копии подтверждены на эмуляторе. Отдельные условия UI_003 ниже. |
| NF_001 | Реализовано, не проверено | 2, 7, 9 | ReconstructionWorker.doWork, JobQueue._serve | ServerExchangeTest | Выход из карточки пройден. Нет опыта закрытия клиента во время уже принятого расчёта в этом протоколе. |
| NF_002 | Частично | 2, 8, 9 | RunDao.finish, ProjectDao.observeDetails | ProjectStorageTest, RunStoreTest | Устройство сохраняет предыдущую модель. Нет серверной истории и проверки сбоя записи на сервере после успеха. |
| NF_003 | Частично | 2, 8, 9 | ProjectDao.photo, RunDao.registered, api/reconstructions.status/model | ProjectStorageTest, test_projects | Чужие фотографии отклоняются. Сервер ищет модель и статус только по runId. |
| NF_004 | Нет | 10 | §4.8, контроль пропорций | Два измерения одного проёма | Нет измеренной комнаты и соответствующей модели. Отклонение до 10 % не подтверждено. |
| NF_005 | Частично | 7, 9 | ReconstructionCoordinator.process, ProjectDetailsScreen | Инспекция catch IOException | При потере связи после четырёх попыток возникает локальный ERROR. Нет ручного обновления и проверки нехватки места. |
| SY_001 | Подтверждено | 1 | CameraScreen.captureSource, PhotoActions | Эмулятор, протокол импорта | Два снимка CameraX и системный импорт без датчика глубины. |
| SY_002 | Подтверждено | 1, 7 | PhotoActions, ModelViewerScreen | Эмулятор, архив SAF | После отказа камеры доступен Photo Picker. Сохранение через CreateDocument проверено. |
| SY_003 | Частично | 2, 9 | main.lifespan, ProjectStore.add, JobQueue.submit | test_jobs, test_projects | Сервер и файлы работают. Запуски в JSON. Нужна проверка хранилища перед публикацией задания и имитация отказов. |
| IN_001 | Подтверждено | 1 | JpegImages.validate, jpeg.copy_original/read_jpeg | PhotoImportTest, test_projects | Отказы на повреждении, 479, 12001, превышении площади, 25 МиБ + 1 и EXIF 0/9. 480, 12000 и 25 МиБ допустимы. |
| IN_002 | Подтверждено | 1 | ProjectStore.add/include, RoomProjectRepository.savePhoto, RunDao.create | test_projects, PhotoImportTest | Порядок, сравнение байтов, возврат с тем же ID, 2/3 и 80/81 проверены. Вопрос фиксации состава выделен в SYNC_001. |
| IN_003 | Реализовано, не проверено | 1, 10 | ProjectDetailsScreen, strings.xml capture_tips | Галерея, осмотр подсказок | Инструкции о перемещении и перекрытии есть. Соответствие контрольной серии целого помещения не проверено. |
| IMG_001 | Частично | 3 | preprocessing.prepare | test_images | Проверены EXIF, сохранность и уменьшение. Не записаны коэффициенты двух осей. |
| IMG_002 | Частично | 3 | feature_extraction.extract, matching.match, image_graph.build_graph | test_images, test_sfm_integration | SIFT, сдвиг 0,5, пары, L2 и строгий ratio проверены. По умолчанию 4096, нет гарантии отбора 8192 сильнейших и проверки повреждённого пакета. |
| IMG_003 | Частично | 3 | geometry_verification.verify/symmetric_errors | test_images, test_sfm_integration | USAC, F, две дистанции ≤ 2 и минимум 15 проверены. Нет отдельной проверки гомографии. |
| IMG_004 | Частично | 3 | geometry_verification.components/require_scene, worker.compute | test_images, test_pipeline | Изолированные и две группы различаются. Нет повтора с 2400 и показа групп в Android. |
| IMG_005 | Частично | 2, 3 | pipeline._prepare_inputs, image_graph.build_graph | test_sfm_integration | IMG и пары записаны в JSON и базу COLMAP. Нет номера прохода, полной связи с ошибками и коэффициентов. |
| DB_001 | Частично | 2, 5, 6 | ProjectStore.__init__, ProjectEntities.kt | Схема SQLite, ProjectStorageTest | В серверной SQLite только проекты и фото. Нет целочисленных номеров расчётов, двух конфигураций, ключей IMG/GEO и модели с m, k. |
| DB_002 | Частично | 2 | RunPhotoCrossRef, RunDao.create/finish | RunStoreTest, ProjectStorageTest | В Room состав и внешний ключ проекта защищены. На сервере нет таблицы состава и итогов участия. |
| DB_003 | Частично | 2, 6 | RunDao.finish, jobs.finish | RunStoreTest, test_jobs | Уникальность и связь с успехом в Room. Серверная регистрация отсутствует. |
| DATA_001 | Частично | 2, 7 | ProjectDao.observeDetails, RunDao.history | ProjectStorageTest | Room возвращает историю и прежнюю модель. Нет серверной выборки и сверки с ней при открытии. |
| DATA_002 | Подтверждено | 1, 8 | ProjectStore.add/include, RoomProjectRepository.savePhoto | test_projects, PhotoImportTest | Файлы до метаданных, откат вставки, сохранение исходников и старых связей при исключении проверены. |
| DATA_003 | Частично | 8, 9 | RoomProjectRepository.delete, ProjectFiles.recover | ProjectStorageTest | Локальный каскад и восстановление есть. Нет серверной отмены, отбрасывания опоздавших заданий и очереди очистки. |
| REC_001 | Частично | 4 | worker.compute, sfm.reconstruct, image_graph.build_graph | Инспекция входа SfM | Нет проверки целостности IMG перед SfM, происхождения и полного пересчёта калибровки. Нужны x = W, 127 байт, неверная ссылка и проверка масштаба. |
| REC_002 | Частично | 4 | sfm.reconstruct/require_model, quality.filter_model | test_pipeline, test_sfm_integration | Реальный COLMAP, Huber, одна сцена, ≥ 3, глубина, угол и ошибка проверены. Уникальность перебора отклонённых начальных пар не доказана. |
| REC_003 | Частично | 4 | depth.check_depths, surface.filter_dense, full.finish_model | test_mvs, test_sfm_api | Реальный OpenMVS и порог 1 % проверены. Не собраны все связи GEO с наблюдениями и преобразованиями оригиналов. |
| REC_004 | Частично | 5, 6 | surface.filter_mesh/observed_faces, export.pack_obj | test_mvs, test_glb | Есть контроль граней, глубины и UV. Нет пересечения лучей, видимости со второй позиции и критерия m ≥ 15, k/m ≥ 0,8. |
| REC_005 | Частично | 6 | glb.validate_glb, GlbVerifier.verify | test_glb, test_jobs | Контейнер и встроенные ресурсы проверены. Не гарантированы один атлас ≤ 4096 и GLB ≤ 64 МиБ с сообщением размера. |
| REC_006 | Частично | 3–6, 9 | pipeline.failure, worker.unregistered, jobs.finish | test_pipeline, test_jobs | Сохраняются ошибка и этап, выдача закрыта до READY. Нет полного списка причин и групп на клиенте, некоторых подсказок. |
| SYNC_001 | Частично | 2 | RunDao.create, JobQueue.submit | RunStoreTest, test_jobs | Локальная транзакция есть. Сервер принимает произвольный multipart независимо от состава проекта. |
| SYNC_002 | Частично | 2, 3, 6, 7 | JobQueue._compute, RunDao.advance/finish | test_jobs, RunStoreTest | Статусы и этапы разделены. Нет атомарной регистрации на сервере, отдельных сверки и текстурирования в UI и автоматического повтора. |
| SYNC_003 | Частично | 2, 6, 9 | JobQueue.submit, RunStore.save, ProjectDao.observeDetails | test_jobs, ProjectStorageTest | Повтор запроса распознаётся. Нет серверной записи модели, сверки после потери подтверждения и выбора по числовому номеру. |
| UI_001 | Подтверждено | 1, 7 | ProjectsScreen, ProjectDetailsScreen, RunHistoryCard | ProjectsScreenTest, PhotoImportStateTest, ServerExchangeTest | Карточка, возврат, счётчик, нехватка, история, подтверждение удаления и пороги запуска проверены. |
| UI_002 | Частично | 7 | ProjectDetailsScreen, RunHistoryCard, ReconstructionCoordinator.process | ServerExchangeTest | Видны ход и история. Нужны отдельный экран с номером, обновление при возврате, группы и исправление набора. |
| UI_003 | Частично | 7 | ModelViewerScreen, ModelViewerViewModel.export, OrbitCamera | OrbitCameraTest, ServerExchangeTest, архив SAF | Поворот, масштаб, сброс и экспорт есть. Повторное чтение при экспорте, нет прямой ссылки на историю при ошибке, отмена с сохранением ракурса не проверена. |
