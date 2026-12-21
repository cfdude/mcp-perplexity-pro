# 6.3 Verify against each task's commit, not the working tree (2026-12-20)

Method: for every commit in `git log --reverse 55e0e59..HEAD` (the list is regenerated, not
typed), `git show --name-only --format= <sha>` was read and each file the task claims to change
was asserted to be IN THAT COMMIT. "Claimed files" are the task's module, its tests, its fixtures
or deliverable documents, and `tasks.md` for the checkbox tick. A claimed file absent from its
commit is a FAIL even if the working tree holds it. Script: scratchpad `verify63.py`
(not committed; this table is the record). Oldest first; this file's own commit and the later
Gate 2 fixes are not listed because they cannot name their own sha, and are checked by the
coordinator in 6.7.

| Task | Commit | Files | Every claimed file in the commit | tasks.md |
|---|---|---|---|---|
| 1.1 | `8f710ee` | 7 | PASS | tick |
| 2.1 | `be9fbb0` | 4 | PASS | tick |
| 2.2 | `d86152d` | 4 | PASS | tick |
| 3.1 | `6320bb0` | 4 | PASS | tick |
| 3.2 | `0e11d75` | 5 | PASS | tick |
| 3.3 | `9192770` | 5 | PASS | tick |
| 3.4 | `c395126` | 2 | PASS | tick |
| 4.1 | `ab36250` | 3 | PASS | tick |
| 4.2 | `fc15755` | 3 | PASS | tick |
| 4.5 | `b605527` | 2 | PASS | tick |
| amend | `b4b08ac` | 1 | PASS | no tick |
| fix 3.1 | `cc44cb3` | 2 | PASS | no tick |
| 1.2 | `569fade` | 3 | PASS | tick |
| 1.3 | `a9fb480` | 3 | PASS | tick |
| 1.4 | `425e06d` | 3 | PASS | tick |
| 1.5 | `8b67ccd` | 2 | PASS | tick |
| 2.3 | `372d1bc` | 3 | PASS | tick |
| 4.3 | `27fcbc3` | 4 | PASS | tick |
| 4.4 | `3a5329d` | 7 | PASS | tick |
| 5.1 | `232ca76` | 4 | PASS | tick |
| 6.1 | `2bb0446` | 5 | PASS | tick |
| 6.2 | `cd6ac4d` | 3 | PASS | tick |
| 6.5 | `56d1ccb` | 4 | PASS | tick |
| 6.6 | `41c3aef` | 2 | PASS | tick |

Result: 0 failures across 24 commits (22 task commits, plus the spec amendment `b4b08ac`
and the `on_response` fix `cc44cb3`, which carry no checkbox tick by design: neither completes
a task). `git status --short` was clean after each commit.

Task to commit, one per task: 1.1 `8f710ee`, 1.2 `569fade`, 1.3 `a9fb480`, 1.4 `425e06d`,
1.5 `8b67ccd`, 2.1 `be9fbb0`, 2.2 `d86152d`, 2.3 `372d1bc`, 3.1 `6320bb0` (+ fix `cc44cb3`),
3.2 `0e11d75`, 3.3 `9192770`, 3.4 `c395126`, 4.1 `ab36250`, 4.2 `fc15755`, 4.3 `27fcbc3`,
4.4 `3a5329d`, 4.5 `b605527`, 5.1 `232ca76` (coordinator), 6.1 `2bb0446`, 6.2 `cd6ac4d`,
6.5 `56d1ccb`, 6.6 `41c3aef`. Tasks 6.4 and 6.7 are the coordinator's.
