# Follow-up 2026-12-12: last installer interrupt gap + macOS 27 editor review

Status: done (branch `fix/audit-2026-12-12`). Follows
[2026-12-12-audit-Ice.md](2026-12-12-audit-Ice.md).

## 1. Installer: signal after `INSTALL_DONE=1`, before launch

### Evidence
`restore_backup_if_incomplete` returned straight away once `INSTALL_DONE=1`. So
a SIGTERM/Ctrl-C while old backups were pruned (or anywhere before the final
`open`) left the new, verified app installed but Ice closed, after the installer
had stopped it. New tests `test_signal_during_prune_launches_new_app_once` and
`test_ctrl_c_during_prune_launches_new_app_once` fail against `HEAD`'s
installer (no `open` at all) and pass now.

A plain recovery launch would add a second risk: a signal during the final
`open` runs recovery after `open` returns, which would open Ice again.
Mutation check: with the new recovery launch but without holding signals
around `open`, `test_signal_during_open_does_not_open_twice` fails with two
`open` calls.

### Fix (`build-and-install.sh`)
- New `LAUNCH_DONE` flag; `relaunch_if_stopped` opens only while it is 0 and
  sets it, so one run opens Ice at most once.
- Recovery after `INSTALL_DONE=1`: no rollback (the new app and the backup
  stay); calls `relaunch_if_stopped` if the app is at the destination. Same
  rules as before: only if this installer stopped Ice, never with
  `ICE_INSTALL_NO_LAUNCH=1`.
- The final launch holds signals (`DEFER_SIGNALS=1`), sets `LAUNCH_DONE=1`,
  runs `open`, then handles a held signal (recovery, cleanup, exit by that
  signal). A failing `open` still exits with its own status, as before.

### Tests (`scripts/test-build-and-install.py`, mocks only)
New mock modes: `interrupt_during_prune` (mock `rm` of an old backup signals
the installer), `interrupt_during_open`, `open_fail`. New tests:
- `test_success_launches_once`
- `test_signal_during_prune_launches_new_app_once` (SIGTERM), `test_ctrl_c_during_prune_launches_new_app_once` (SIGINT)
- `test_signal_during_prune_respects_no_launch`, `test_signal_during_prune_does_not_launch_app_it_did_not_stop`
- `test_signal_during_open_does_not_open_twice`
- `test_open_failure_keeps_status_and_install` (exit 23, one `open`)

All check the new app stays installed, the backup is kept, exit status/signal
is preserved, and lock + staging are cleaned. `docs/INSTALLER_TESTING.md` got
two table rows and the corrected test count (60 + harness self-test).

### Limitations
- Design choice: an interrupted run that did **not** stop Ice (Ice was not
  running, or `ICE_INSTALL_NO_STOP=1`) does not launch the new app, even though
  an uninterrupted run would. This keeps the existing rule "recovery never
  starts an app this installer did not stop".
- A signal in the instant between `INSTALL_DONE=1` and `prune_backups` is
  handled the same way (recovery launch); there is no command there to inject a
  mock signal, so only the prune window is tested.
- Mocks only; Bash 3.2.57 locally. Bash 5 runs in CI (`test-installer.yml`).

## 2. macOS 27 menu bar movement/UI review

Files: `Ice/MenuBar/Modern/ModernMenuBarManager.swift` (`move`, `ModernMenuBarMover`),
`Ice/Settings/SettingsPanes/ModernMenuBarLayoutPane.swift`.

### Fixed: editor tiles in VoiceOver
Evidence (code-level, not tested with VoiceOver): each tile is a `VStack` with
`.accessibilityLabel(name)` but no `.accessibilityElement(...)`. In SwiftUI the
label then applies to every child element, so the "Move to…" menu and the
"Managed by macOS" / "Hides with system extras" notes were all read as just the
app name. Also every tile's menu button was labelled "Move to…", so the
VoiceOver rotor showed dozens of identical buttons.

Change: tile is `.accessibilityElement(children: .contain)` labelled with the
item name; the icon is `accessibilityHidden` (the name is right below it); the
menu is labelled "Move <name> to…" with the current section as its value
(e.g. "Hidden section"). No visual change.

### Findings left as follow-ups (not changed, scope)
- **Accessibility / keyboard:** reordering within a section is drag-only; the
  menu/context menu only change the section. A "Move left/right" accessibility
  action calling `manager.move(_:before:)` would close this gap.
- **UX:** the "Move to…" menu does not mark the current section (picking it is
  a silent no-op). `move` takes over the real pointer (Command-drag on the HID
  tap, about 0.4 s + 25 ms per step) and warps it back; the user should not
  touch the mouse meanwhile. Only `isMoving`'s progress text signals this.
- **Performance:** the pane observes the whole manager, so any `@Published`
  change (e.g. `visibilityStatus`) rebuilds every tile; per tile per render it
  calls `NSRunningApplication(processIdentifier:)` and, for apps not running,
  `NSWorkspace.urlForApplication` + `icon(forFile:)`. Each section also runs
  `items(in:)` + search filter twice. Fine for ~30 items; an icon cache keyed by
  bundle ID would be the first fix if the editor stutters.
- **Architecture:** `move` is single-flight (`isMoving`), resolves fresh frames
  right before dragging and verifies order afterwards; cross-section drops only
  reassign. This is sound. The known weak spot stays the one documented in
  `docs/MACOS_27.md`: verification can accept a move if the order already held.

## Validation
- `bash -n build-and-install.sh`, `git diff --check`: OK.
- `python3 scripts/test-build-and-install.py`: 61 tests (60 + harness self-test), OK, macOS, system Bash 3.2.57.
- New prune tests fail on `HEAD`'s installer; the open test fails without the signal hold.
- `xcrun swiftc -parse ModernMenuBarLayoutPane.swift`: OK. Xcode 27.2 built the app and passed all 102 tests. SwiftLint runs in CI.
- No real install, app stop or launch; only temp folders.
