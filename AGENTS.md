# Project rules

- Put temporary files in `tmp/` (ignored by git). This includes unpacked APKs,
  decompiled sources, and analysis virtualenvs. Use one new, empty directory per APK.
- Put generated test and analysis tools in `test-scripts/`. Pass input and output paths as arguments.
  Do not run an interpreter from inside an unpacked archive.
- Keep everything inside this project directory. Do not create sibling directories.
- APK files stay in the project root. They are ignored by git.
- Run `.venv/bin/pytest` before you finish a change to `src/`.
