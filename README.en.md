# iPhone Transfer

**[Русский](README.md)** · **[Download Windows installer](https://github.com/zd333753-pixel/iphone-transfer/releases/download/v1.3.0/iPhoneTransfer-Setup.exe)** · **[Releases](https://github.com/zd333753-pixel/iphone-transfer/releases)**

A Windows desktop application for transferring iPhone photos and videos, verifying copies, merging archives, finding exact duplicates, and exporting JPEG/PNG derivatives.

**Version 1.3 is a multilingual preview.** Its 74 offline language variants use machine and language-model translations with selected editorial corrections; full native-speaker proofreading has not been performed.

![iPhone Transfer using an empty test profile](docs/screenshots/home-en.png)

## Features

- Copy original photos and videos over USB; Wi-Fi connection is available after device setup.
- Browse media and albums, select files, and resume interrupted jobs.
- Verify copies and retain originals during normal desktop copying.
- Merge archives into a collection containing one copy of each byte-identical media file.
- Find exact duplicates, move extra copies to a chosen folder, and restore them using the journal.
- Create JPEG/PNG photo derivatives and compatible MP4 video copies while preserving originals.
- Create local backups in a user-selected folder.
- Choose among 74 offline interface variants; Arabic, Persian, Hebrew, and Urdu use RTL layouts.

The 74-entry language list follows Telegram's translation platform, not the built-in set of every Telegram client. Native Windows dialogs may retain the Windows display language. The setup wizard currently supports Russian and English.

## Install

Download [iPhoneTransfer-Setup.exe](https://github.com/zd333753-pixel/iphone-transfer/releases/download/v1.3.0/iPhoneTransfer-Setup.exe), save it to a regular local folder, and open it in File Explorer. The single installer includes the application and Python libraries; a separate Python installation is not required. It installs for the current user, creates shortcuts, and includes an uninstaller.

Windows 10/11, 64-bit, and Apple device components are required. Unlock the iPhone and confirm trust in the computer. First-run media location: `Pictures\iPhone Transfer` for the current user. No developer photos, phone identifiers, settings, history, or keys are shipped.

Select the interface language at the top of the window. The choice is stored and applies after restarting the app; changing the preference does not interrupt ongoing work. Unsupported Windows locales fall back to English.

## Run from source

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

## Test and build

```powershell
.\.venv\Scripts\python.exe scripts/check_translations.py
.\.venv\Scripts\python.exe -m unittest discover -q
.\build-preview.ps1 -Name iPhoneTransferNext -PythonExecutable .\.venv\Scripts\python.exe
ISCC.exe installer.iss
```

The final command requires Inno Setup 6. Output: `release/iPhoneTransfer-Setup.exe`. Version 1.3 passed 139 local tests plus installation and compiled-interface smoke checks. The Windows test workflow runs repository tests separately on GitHub Actions.

JPEG compression is lossy. Preserve HEIC/HEIF and other originals for archival use; PNG preserves decoded pixels rather than every HDR/RAW property.

## Help and contribution

[Report a problem](https://github.com/zd333753-pixel/iphone-transfer/issues/new/choose) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

Use synthetic media in bug reports. See [localization notes](docs/LOCALIZATION.md) and [translation provenance](translations/PROVENANCE.md) for catalog details.

## License

The source is publicly visible. No open-source license has been selected.
