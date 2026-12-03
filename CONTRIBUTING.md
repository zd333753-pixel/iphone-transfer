# Contributing

Start with an issue describing the observed problem or proposed change. Include Windows and app versions, reproducible steps, and synthetic sample files where needed. Do not include personal media or credentials.

Development requires Windows x64 and Python 3.12. Install `requirements.txt` into a virtual environment. Before submitting a pull request, run:

```powershell
python scripts/check_translations.py
python -m unittest discover -q
```

Keep file verification, original preservation, stable media identities, journal keys, and output-path checks intact. Tests should use temporary directories and synthetic data, and must not connect to a real phone or server.

For translations, retain all source keys, positional fields, intended line breaks, and the distinction between copying and deleting files. Check longer text and RTL layouts. Do not translate filenames, filesystem paths, format masks, or persistent status IDs. See `docs/LOCALIZATION.md`.

An open-source license has not yet been selected; discuss substantial external code contributions with the maintainer before submitting them.
