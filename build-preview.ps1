param([ValidatePattern('^[A-Za-z0-9_-]+$')][string]$Name = 'iPhoneTransferPreview',[string]$OutputDirectory = 'release',[string]$PythonExecutable='python')
$ErrorActionPreference = 'Stop'
$python = $PythonExecutable
& $python -m unittest -q test_engine test_media_services test_desktop_workflow test_collection_service test_progress_ui test_collection_metadata test_photo_export test_photo_parallel test_purge_verified test_export_request test_i18n
if ($LASTEXITCODE -ne 0) { throw 'Draft checks failed' }
& $python -m PyInstaller --noconfirm --onefile --windowed --name $Name --icon assets/app.ico --add-data "assets;assets" --add-data "translations;translations" --distpath (Join-Path $PSScriptRoot $OutputDirectory) --workpath (Join-Path $PSScriptRoot 'build') --specpath $PSScriptRoot --hidden-import win32com.shell.shell --hidden-import win32timezone --collect-data pymobiledevice3 --collect-data imageio_ffmpeg --collect-all pillow_heif --exclude-module PySide6.QtWebEngine --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets --exclude-module PySide6.QtPdf --exclude-module tkinter (Join-Path $PSScriptRoot 'app.py')
if ($LASTEXITCODE -ne 0) { throw 'Draft build failed' }
