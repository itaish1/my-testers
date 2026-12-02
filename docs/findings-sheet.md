# Findings sheet: adding a new persona report

Sheet: https://docs.google.com/spreadsheets/d/1Q8v0_ExbOgVCKr4SJdMGw1fwrT4Ikf_EkQj4ch3RbwI/edit
(tabs **Findings**, **Runs**, **Notes**; header row frozen; Findings sorted by Priority then ID).
Screenshots: Drive folder "hmm persona test screenshots"
https://drive.google.com/drive/folders/1KDPS0LidAuNiP_A1DJ8rtAGzApUn7OFv (private to Itai's account; never set sharing to
"anyone with the link": `IMAGE()` cannot show a private Drive file and the Sheets API cannot insert images, so cells hold links).
Mac Studio paths below are relative to `~/Develop/my-testers`; the helper is `scripts/findings_sheet.py`
(run it with `.venv/bin/python`, stdlib only). The Drive/Sheets calls are the `user-Google-drive` MCP tools.

Per new complete persona report (`results/<p>/report.md` and `findings.json` exist):

1. **Read**: `results/<p>/report.md`, `findings.json`, `metrics.json`; read `results/findings-sheet.csv` for existing rows (F-IDs, wording, Personas).
2. **Merge or add** (judgement step): a finding that matches an existing row only extends that row (add the persona to *Personas*,
   *Device/locale*, *Severity as the tester stated it*, *Report path / turn refs*; raise Priority if a second persona hits a blocker).
   Otherwise take the next free `F##` and fill the 12 text columns (priority scale in the Notes tab).
3. **Check the evidence**: open the screenshots (`results/<p>/NN.png`; the report's "screenshot NN" is that file). Tester claims are sometimes
   contradicted by their own images (see F09, F11): say so in the Finding text. Only visual bugs get a screenshot.
4. **Pick screenshots** into `picks.json`: `{"F29": ["wei/12", "sven/10"]}` (use `archive/<run dir>/NN` for archived runs), then
   `.venv/bin/python scripts/findings_sheet.py stage picks.json /Users/ishani/Develop/mt-shots-work/out` (files named `F29-wei-turn12.png`).
5. **Move to the box and upload**: CopyToBox each staged file (or tar it, copy, extract under `/workspace/...`); for each file call
   `UploadFile` with connection `user-Google-drive`, `destination.folderId` = `1KDPS0LidAuNiP_A1DJ8rtAGzApUn7OFv`. The result's
   `id:` line is the Drive file id. Write `uploads.tsv` as `F29-wei-turn12<TAB><id>` per file.
6. **Build the Screenshot cell**: `.venv/bin/python scripts/findings_sheet.py links out/map.json uploads.tsv` -> one cell per F-ID, lines like
   `wei 12: https://drive.google.com/file/d/<id>/view`. (Merged rows: append the new lines to the row's existing cell.)
7. **Runs row**: `.venv/bin/python scripts/findings_sheet.py run-row <p>` -> JSON `{header,row}`. Fill the Notes cell (MAX_TURNS, finish time).
   If the persona already has a placeholder row (e.g. "in progress"), replace it.
8. **Sheet writes** (spreadsheetId above, `parseInput: true` on Findings so Priority stays a number):
   - new Findings row: `sheets_append_rows` on tab `Findings` (13 cells: ID, Priority, Area/screen, Finding, Steps, Expected, Personas,
     Device/locale, Severity, Type, Likely artifact?, Report path / turn refs, Screenshot(s));
   - merged Findings row: `sheets_read_range` Findings!A1:M80 to find its row, then `sheets_write_range` only that row (read first: last write wins);
   - Runs row: `sheets_write_range` / `sheets_append_rows` on tab `Runs` (18 cells);
   - re-sort: `sheets_sort_range` on Findings `A2:M80` by column B ascending, then A ascending (tab sheetId 1513086020);
   - widths/wrap/frozen header are already set on the tabs and persist.
9. **Local copy**: put the same rows in `rows.json` (`{"findings": [[13 cells]], "runs": [[18 cells]]}`; for a merged row give the whole updated row: a row with an existing ID replaces the old one) and run `.venv/bin/python scripts/findings_sheet.py local rows.json` (keeps `results/findings-sheet.csv` sorted).
10. Do not touch `results/<p>/` of a persona that is still running; wait for its `report.md` + `findings.json`.

Not measurable yet (no log line in the app): app first screen, recording start, LLM/summary model load. Metrics columns say so.
