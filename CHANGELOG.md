# Changelog

## 0.1.0 - 2026-05-09

Initial release. Migrated from `C:/Users/chris/OneDrive/Documents/Reading/tools/process_book.py` per `D:/ai-agents/docs/superpowers/specs/2026-05-09-kindle-pipeline-tool-migration-design.md`.

Subprocess calls updated from `[sys.executable, "tools/<script>.py", ...]` to `["<console-script-name>", ...]`. The harness now relies on the 7 sibling tool repos being installed (each provides one or more console-scripts on PATH).
