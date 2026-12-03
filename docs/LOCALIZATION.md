# Localization

The interface ships with 74 offline language variants. The list is based on the public `langList` of the Telegram translation platform checked on 2026-12-03. It is not the number of built-in languages in each Telegram client. Telegram translations were not copied.

Russian source messages are keys in `translations/ru.json`; each catalog has the same 526 keys. Translation provenance and the limitations of machine/model-generated translations are documented in `translations/PROVENANCE.md`. Full native-speaker proofreading has not been performed.

`tr(source)` translates static messages. `tf(source, *values)` translates a positional template before inserting already-formatted values locally. User filenames, paths, byte content, credentials and runtime values are never sent for translation. The installed application does not contain the catalog-generation HTTP tooling.

Language defaults to Windows' system locale, with English fallback for unsupported locales. Regional Chinese and Portuguese variants are resolved explicitly. The selection is persisted in the existing desktop settings and applies at the next app start, without stopping active copy/export jobs. Workers inherit the active language through a process environment variable. The Arabic, Persian, Hebrew and Urdu layouts are RTL.

For compatibility with the current interface, navigation labels are also per-run dictionary keys. Catalog validation requires all six labels to be distinct. Changing the active locale in an existing Window is not supported; a restart is required. Persistent status IDs, journal keys, media identities, filename stems and stable folder names are not translated.

HTML markup, file masks and CSS remain literal. Only escaped text nodes are translated. Native dialogs may retain Windows' display language; Qt's available base catalogs and application standard-button translations are used when applicable.

To edit a translation, keep every positional field (`{0}`, `{1}`, etc.) and intended line break. Then run:

```powershell
python scripts/check_translations.py
python -m unittest discover -q
```

Tests cover completeness, nonempty meaningful values, all message placeholders, newline counts, runtime source-key coverage, locale fallback, navigation uniqueness, standard Qt fallback, stored language preferences, worker-independent operation and opening all main pages in all 74 languages. Technical validation does not replace linguistic review.
