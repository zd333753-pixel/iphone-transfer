# iPhone Transfer — исходный код

Windows 10/11, Python 3.12, 64 бита. Все runtime-модули, тесты и ресурсы интерфейса включены в архив. Личные настройки, ключи SSH и медиафайлы в него не входят.

## Запуск из исходников

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

На компьютере должны быть установлены драйверы Apple для iPhone. Подключите телефон, разблокируйте его и подтвердите доверие компьютеру. Каталог по умолчанию: `Pictures\iPhone Transfer` текущего пользователя. Другой каталог можно указать через `--destination`.

## Сборка EXE

```powershell
.\build-preview.ps1 -Name iPhoneTransferNext -PythonExecutable .\.venv\Scripts\python.exe
```

Скрипт сначала запускает тесты, затем собирает один EXE в `release`.

## Установка

Запустите `iPhoneTransfer-Setup.exe`. Установщик содержит программу и Python-библиотеки в одном файле; отдельно устанавливать Python не нужно. Он устанавливает приложение для текущего пользователя, создаёт ярлыки и запись удаления. Настройки других компьютеров, идентификаторы телефонов и личные файлы не поставляются. Новый запуск использует папку `Pictures\iPhone Transfer` текущего пользователя. Компоненты Apple для USB-доступа к iPhone устанавливаются отдельно, если их нет в Windows.

Для сборки установщика после сборки EXE установите Inno Setup 6 и выполните:

```powershell
ISCC.exe installer.iss
```


## Основные модули

- `app.py`, `desktop.py`: CLI и интерфейс.
- `engine.py`, `phone_jobs.py`, `device_access.py`: iPhone, копирование и общий mutex доступа.
- `media_services.py`, `collection_service.py`: каталог, точные дубли и сборка коллекции.
- `photo_export.py`, `photo_parallel.py`: JPEG/PNG-копии с сохранением оригиналов.
- `test_*.py`: тесты на синтетических данных.

Оригиналы HEIC/HEIF сохраняются. JPEG-копия с высоким качеством удобна для просмотра, но JPEG использует сжатие с потерями. Поддерживаются многокадровые HEIF и JPEG/MPO. В ходе обычного копирования с телефона оригиналы не удаляются.
