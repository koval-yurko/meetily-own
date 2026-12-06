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

Preconditions:

- At least 1 meeting exists, from [recording.md](./recording.md) or Import Audio. No seed data exists.
- `$C db "select id,title from meetings"` returns the meeting you will use.

- **List.** Run `$C tree "<meeting title>"`. The title is a sidebar element. `$C shot meetings-list`.
- **Open.** Press the title element (`$C click <role from tree> "<title>"`). Then run `$C wait-for "Transcript"` and `$C shot meetings-open`.
- **Rename.** The rename button has `aria-label="Edit meeting title"` and appears on hover. Run `$C tree "Edit meeting title"`. If it is present, run `$C click AXButton "Edit meeting title"`, then `$C set AXTextField "Enter meeting title" "Verify rename"` and `$C click AXButton "Save"`. Run `$C wait-for "Meeting title updated successfully"`. Confirm with `$C db "select title from meetings where id='<id>'"`.
- **Delete.** Run `$C click AXButton "Delete meeting"`, then `$C wait-for "Confirm Delete"`, `$C click AXButton "Delete"` and `$C wait-for "Meeting deleted successfully"`. Confirm with `$C db "select count(*) from meetings where id='<id>'"`, which must be 0.

## Gotchas

- Not proven yet.
- The edit and delete buttons render only on hover. If AX does not show them, report the gap. Do not call the Tauri command instead.
- Delete removes the meeting for real. Use a meeting that this run created.
