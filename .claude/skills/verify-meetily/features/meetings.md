# Meetings list and details

The sidebar lists saved meetings under "Meeting Notes". A user opens a meeting to read its transcript and summary, renames it, searches the transcripts or deletes it.

## Sub-features

- `meetings-list`: saved meetings appear under "Meeting Notes" in the sidebar.
- `meetings-open`: a click opens `/meeting-details?id=...` with the "Transcript" and "Summary" regions.
- `meetings-rename`: "Edit meeting title" opens the "Edit Meeting Title" dialog with "Cancel"/"Save". Success shows the toast "Meeting title updated successfully".
- `meetings-search`: the field "Search meeting content..." filters by transcript text.
- `meetings-delete`: "Delete meeting" opens the "Confirm Delete" dialog with "Delete"/"Cancel". Success shows the toast "Meeting deleted successfully".

## How to get to it (user POV)

- The sidebar, section "Meeting Notes".
- After a recording stops, the app opens the new meeting's details page by itself.

## Driving it with control-meetily

Proven 2026-12-11 on the dev build (Phase 2: the meetings API is in the Python sidecar). Positions are screen points for the window at 314,129 (1100x700); take them again from `tree` and `shot` in your run.

Preconditions:

- At least 1 meeting exists, from [recording.md](./recording.md) or Import Audio. No seed data exists. Create a meeting for rename and delete in the same run.
- `$C db "select id,title from meetings"` returns the meeting you will use.

- **Open the sidebar.** It starts collapsed. The toggle is an icon button with no name: `$C click-at 401 258` (left edge, top). `$C tree "Meeting 1"` then lists the titles.
- **List.** Each title is an `AXStaticText` in the sidebar. `$C shot meetings-list`.
- **Open.** After a recording stops, the app opens the new meeting by itself. Otherwise click the title row.
- **Export (copy transcript).** The first icon of the transcript toolbar (tooltip "Copy"): `$C click-at 690 192` on the details page. `$C wait-for "Transcript copied to clipboard"`, then `pbpaste` shows the Markdown that `GET /meetings/<id>/export` returned.
- **Search.** The field "Search meeting content..." has no AX name: `$C click-at 441 228`, then `$C type "<word>"`. The matching meeting shows a "Match:" box. The clear button is at `534,228`.
- **Rename.** Hover the row first (`$C click-at 440 395` for row 1). Its "Edit meeting title" button is then at the right end of the row (`513,397`). In the dialog run `$C set AXTextField "Meeting Title" "<new title>"` and `$C click AXButton "Save"`. Confirm with `$C db "select title from meetings where id='<id>'"`.
- **Delete.** Hover the row, then press "Delete meeting" (`541,397` for a long title, `533,397` for a short one: read the x from `tree`). `$C wait-for "Confirm Delete"`, `$C click AXButton "Delete"`, `$C wait-for "deleted successfully"`. Confirm with `$C db "select count(*) from meetings where id='<id>'"`, which must be 0.

## Gotchas

- `tree` lists the "Edit meeting title" and "Delete meeting" buttons of every row at the position of the hovered row. Hover the row you want, then click by position.
- The "Confirm Delete" dialog does not name the meeting. Check the hovered row before you press "Delete".
- `$C db` opens the file read-only. When no `-wal`/`-shm` file exists (no open connection), SQLite cannot open a WAL database read-only and says "unable to open database file (14)". Run `sqlite3 "<db path>" "<select>"` instead; use only SELECT.
- Delete removes the meeting for real. Use a meeting that this run created.
