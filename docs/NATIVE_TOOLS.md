# COLMAP и OpenMVS на Windows x64

В этапе 5 сервер использует pycolmap и четыре утилиты OpenMVS. [Установка только необходимых программ и проверка полного конвейера](MVS.md) описаны отдельно. Ниже приведены ранние испытания самостоятельных CLI.

Для этой машины рабочий вариант — COLMAP 4.2.1 на CPU либо извлечение и сопоставление SIFT на CUDA, затем OpenMVS 2.4.0 на CPU. Для `GET /health` установка этих программ не нужна.

## Что проверено 16.12.2026

До проверки `Get-Command` не находил `colmap`, `InterfaceCOLMAP`, `DensifyPointCloud`, `ReconstructMesh`, `RefineMesh`, `TextureMesh` и `nvcc`. В стандартных каталогах установки и перечне установленных программ COLMAP и OpenMVS также не обнаружены. Проверку выполнили на переносимых сборках из официальных релизов во временном каталоге. SHA-256 архивов совпали с данными GitHub. Системный `PATH` и установленные драйверы не менялись.

| Проверка | Результат |
| --- | --- |
| CPU | Intel Core i5-10300H, 8 логических процессоров. OpenMVS обнаружил SSE и AVX. |
| GPU | `nvidia-smi` показал NVIDIA GeForce GTX 1650, 4096 МиБ, compute capability 7.5, драйвер 621.24. CUDA Driver API успешно выполнил `cuInit` и обнаружил одно устройство. Версия интерфейса драйвера 13.5. Наличие CUDA Toolkit не подтверждено. |
| Pillow 13.0.0 и OpenCV 5.1.0 | Создание и чтение тестового JPEG, декодирование и изменение размера на CPU прошли с отключённым OpenCL. `cv2.cuda.getCudaEnabledDeviceCount()` в установленной сборке вернул 0. |
| COLMAP без CUDA | Пройдено 102 встроенных теста в шести наборах. При запуске всего `sift_test` завис первый GPU-тест. Его остановили, 17 тестов SIFT без GPU прошли и входят в 102. На четырёх тестовых JPEG успешно выполнены выделение и сопоставление на CPU и `mapper`. Зарегистрировано 4 из 4 изображений, получено 1 468 точек. |
| Связь утилит | После `image_undistorter` команда `InterfaceCOLMAP` прочитала 4 кадра и 1 468 точек без ошибки. |
| COLMAP с CUDA | На тех же изображениях `feature_extractor` и `exhaustive_matcher` завершились с кодом 0. Журнал подтвердил выбор GPU для SIFT. Оптимизацию камер на GPU не проверяли. |
| OpenMVS без CUDA | `Tests.exe 0` вернул 0. На готовой тестовой сцене `scene.mvs` из исходников OpenMVS получено 63 501 точка. После обработки сетки осталось 36 852 вершины и 73 610 граней. `TextureMesh` создал атлас 1024 × 1024 и GLB. |
| OpenMVS с CUDA | `DensifyPointCloud --cuda-device 0` инициализировал GTX 1650, затем завершился с кодом процесса 1 и ошибкой CUDA `named symbol not found (code 500)`. Причина не установлена. В этой же сборке с `--cuda-device -2` расчёт на CPU прошёл, получено 62 067 точек. |

Данные для диагностики взяты из [штатных тестов OpenMVS v2.4.0](https://github.com/cdcseacave/openMVS/tree/v2.4.0/apps/Tests/data). COLMAP получил четыре файла из `images/`. Для проверки плотной реконструкции использовалась поставляемая авторами сцена с готовыми камерами. Проверки проводились вне кода продукта и не покрывают приёмочные испытания из раздела 4.8 ТКР.

**Ограничение REC_004.** В файле `cpu_textured.glb` совпали сигнатура `glTF`, версия 2 и длина 1 691 052 байта. Поле `images[0].uri` указывало на отдельный `cpu_textured_0.png`. Одного флага `--export-type glb` в проверенной версии недостаточно. В этапе 5 [M6 встраивает текстуры](../backend/app/reconstruction/export.py) через промежуточный OBJ. M2 ещё предстоит заново открыть и проверить самодостаточность файла до регистрации. Успешный код возврата CLI не подтверждает выполнение REC_004.

## Установка переносимых версий для CPU

1. Скачайте [colmap-x64-windows-nocuda.zip](https://github.com/colmap/colmap/releases/download/4.2.1/colmap-x64-windows-nocuda.zip) из [COLMAP 4.2.1](https://github.com/colmap/colmap/releases/tag/4.2.1) и [OpenMVS_Windows_x64.zip](https://github.com/cdcseacave/openMVS/releases/download/v2.4.0/OpenMVS_Windows_x64.zip) из [OpenMVS v2.4.0](https://github.com/cdcseacave/openMVS/releases/tag/v2.4.0). Поместите оба файла в `$HOME\Downloads`, сохранив имена.
2. В PowerShell проверьте суммы и распакуйте весь состав архивов. Каталоги назначения для первой установки должны быть свободны. Если Windows сообщает об отсутствующей библиотеке MSVCP или VCRUNTIME, установите [Microsoft Visual C++ Redistributable v14 x64](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist?view=msvc-170) и повторите проверку.

```powershell
$tools = Join-Path $env:LOCALAPPDATA 'RoomReconstruction\tools'
$colmapZip = Join-Path $HOME 'Downloads\colmap-x64-windows-nocuda.zip'
$openMvsZip = Join-Path $HOME 'Downloads\OpenMVS_Windows_x64.zip'
if ((Get-FileHash -LiteralPath $colmapZip -Algorithm SHA256).Hash -ne 'c493d88cb4a43f21afba42cb55bf786e5434a0420e73db0ba1454c5d8b3686ae') {
    throw 'Не совпала контрольная сумма COLMAP'
}
if ((Get-FileHash -LiteralPath $openMvsZip -Algorithm SHA256).Hash -ne '0c31660c15c9ebc4c106873cf67564d9570d404aef7a6403451da1b6178b2167') {
    throw 'Не совпала контрольная сумма OpenMVS'
}
New-Item -ItemType Directory -Path $tools -Force | Out-Null
Expand-Archive -LiteralPath $colmapZip -DestinationPath "$tools\COLMAP-4.2.1"
Expand-Archive -LiteralPath $openMvsZip -DestinationPath "$tools\OpenMVS-2.4.0"
```

3. В каждом новом сеансе PowerShell задайте пути и проверьте команды. Для постоянного доступа можно добавить значения `$colmapBin` и `$openMvsBin` отдельными записями в пользовательскую переменную `Path` через параметры Windows. Затем откройте новый терминал. Сохраняйте DLL рядом с исполняемыми файлами.

```powershell
$tools = Join-Path $env:LOCALAPPDATA 'RoomReconstruction\tools'
$colmapBin = "$tools\COLMAP-4.2.1\bin"
$openMvsBin = "$tools\OpenMVS-2.4.0\vc17\x64\Release"
$env:Path = "$colmapBin;$openMvsBin;$env:Path"
Get-Command colmap, InterfaceCOLMAP, DensifyPointCloud, ReconstructMesh, RefineMesh, TextureMesh
& "$colmapBin\colmap.exe" -h
& "$colmapBin\sift_test.exe" '--gtest_filter=-*GPU*'
& "$openMvsBin\Tests.exe" 0
if ($LASTEXITCODE -ne 0) { throw 'Не прошли модульные тесты OpenMVS' }
```

В этой сборке OpenMVS вызов `--help` без сцены вернул 1 и записал справку в файл `*.log` в текущем каталоге. Для самостоятельной проверки служит [режим модульных тестов](https://github.com/cdcseacave/openMVS/blob/v2.4.0/apps/Tests/Tests.cpp) с аргументом `0`.

В [интерфейсе командной строки COLMAP](https://colmap.github.io/cli.html) для проверенной версии используйте `--FeatureExtraction.use_gpu 0` с `feature_extractor`, `--FeatureMatching.use_gpu 0` с `exhaustive_matcher` и `--Mapper.ba_use_gpu 0` с `mapper`. Для плотной геометрии выбран OpenMVS. В его CPU-архиве опция `--cuda-device` отсутствует.

## Вариант с CUDA

Сначала проверьте драйвер командой `nvidia-smi --query-gpu=name,driver_version,memory.total,compute_cap --format=csv`. На проверенной машине обе переносимые сборки запускались без доступной в `PATH` команды `nvcc`. Отдельная сборка из исходников не выполнялась.

- Для COLMAP скачайте [архив с CUDA](https://github.com/colmap/colmap/releases/download/4.2.1/colmap-x64-windows-cuda.zip). SHA-256 — `e9c5cbd84c2ea986d2e970a2473fc2d2e6b34a2cdcf5d3df2765c319a63af881`. Проверьте его через `Get-FileHash`, распакуйте в `$tools\COLMAP-4.2.1-CUDA` и используйте `bin\colmap.exe` из этого каталога. Для SIFT задайте `--FeatureExtraction.use_gpu 1` и `--FeatureMatching.use_gpu 1` в соответствующих командах. Выбор GPU проверяйте по журналу.
- Для отдельной диагностики OpenMVS скачайте [архив CUDA](https://github.com/cdcseacave/openMVS/releases/download/v2.4.0/OpenMVS_Windows_x64_CUDA.7z). SHA-256 — `6aac6b14ef478e501d2514cd1d74ed20e659b53b3bc2835d45a473ddfb921621`. После сверки распакуйте его с помощью 7-Zip в `$tools\OpenMVS-2.4.0-CUDA`. Исполняемые файлы находятся прямо в этом каталоге. Для данной GTX 1650 используйте CPU-архив либо [значение `--cuda-device -2`](https://github.com/cdcseacave/openMVS/blob/v2.4.0/apps/DensifyPointCloud/DensifyPointCloud.cpp) в CUDA-сборке `DensifyPointCloud`.

Не смешивайте файлы разных сборок в одном каталоге. При одновременной установке указывайте полные пути к нужным исполняемым файлам.
