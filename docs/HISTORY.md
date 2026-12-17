# Run history and selected undo (unreleased)

[Documentation index](README.md) · [Project overview](../README.md)

Choose **8) Run history and undo** in the interactive menu to inspect local
runs and select the one you want to reverse. This source feature is newer than
the published 1.2.0 package.

## Find the right history

Start `sortmedia` from the job/config directory that owns `.sortmedia/history`.
The menu prints the history location. It does not combine histories from other
jobs or search your library recursively. No configuration file is required.
Preview-only sorting does not create a run; an empty history is reported clearly.

The list shows five runs per page. Enter a run number to inspect it; use `n` and
`p` to change pages, or `q` to return. Each readable run shows:

- Run ID and recorded start time, retaining the timestamp's UTC offset.
- Task: copy, move, filename normalization, Live Photo cleanup or a newly
  labelled video export.
- Run status and counts of applied, pending and undone operations.

Runs are listed by descending run ID, whose generated timestamp identifies the
start second; IDs within the same second are not a strict chronological order.
Active and unreadable entries remain visible with an explanation, rather than
being silently omitted. Their operation counts are unavailable.

## Inspect what happened

The detail view lists recorded source and destination paths and each operation's
state, twenty records per page. Use `n` / `p` to browse and `b` to return to the
run list. Counts describe journal operations, not unique media files: filename
normalization normally records two moves per file, including its staging name.

| State | Meaning |
| --- | --- |
| `applied` | The operation was recorded as completed |
| `pending` | Intent was recorded; publication may not have completed |
| `undone` | This operation has already been reversed or rolled back |
| Unfinished/interrupted run | The run did not record completion and is not currently locked by a writer |
| Undo incomplete | An earlier undo failed; remaining entries can be checked and retried |

New video exports are labelled **Video export** and show the original photo,
with a reminder that it is kept. The actual temporary transfer source remains
recorded for recovery. Older exports can appear as **Copy files** with temporary
source paths because their original photo context was not recorded. The menu
does not guess missing information.

## Preview and confirm undo

1. Select the intended run and inspect its recorded files.
2. Choose `u` to check the reverse plan. Sortmedia verifies the relevant recorded
   hashes, ownership and path conflicts using the same planner as normal undo.
3. Review how many copies will be removed and how many moves will be restored.
   Already reversed entries are skipped; unexecuted pending intents can be no-ops.
4. Type **`UNDO <run-id>`**, substituting the exact displayed ID, to apply it.
   Any other response cancels without changing media.

For example, if the ID is `20261217T120000Z-abcd1234`, type
`UNDO 20261217T120000Z-abcd1234`. The menu always undoes that selected run,
not whichever run happens to be newest.

The confirmation is bound to the displayed journal snapshot. If history changes
while you inspect or confirm it, reopen and review the run. File contents and
paths are checked again during undo; a successful preview cannot authorize
removing a file that changes afterward. Large previews can take time because
they read and hash the relevant files.

## Errors and recovery

Active runs, an active undo or overlapping locked directories block reversal.
Changed or missing files, occupied original paths and uncertain ownership also
stop automatic undo. An unreadable or ambiguous journal remains visible but
cannot be selected for undo; a separate valid run can still be recovered.
Do not edit or delete journals to bypass these checks.

Failed or interrupted runs remain selectable when their locks are no longer
held. After resolving a reported conflict, select the same run again to resume
undo of its remaining operations. Completed undo is displayed in the list and
cannot be applied twice. Ordinary browsing never marks entries as undone or
changes media; reading SQLite history may recover an existing hot rollback
journal, as described in the recovery guide.

The CLI remains available:

```bash
sortmedia --history
sortmedia --undo RUN_ID
sortmedia --undo
```

`--undo` without an ID selects the latest eligible run; use an explicit ID or
the menu when you need a particular run. See [safety and recovery](SAFETY_AND_RECOVERY.md)
for journal backups, integrity failures, resumable recovery and filesystem limits.
