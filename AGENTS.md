# Ice Agent Instructions

<!-- BEGIN:cross-agent-agent-rules -->
## Cross-Agent Compatibility

This repository is prepared for both Codex and Claude Code. `AGENTS.md` is the single instruction file for every agent; keep durable project instructions here.

### Key Paths
- `Ice/Main/` — entrypoint (`IceApp.swift`), `AppDelegate.swift`, central `AppState.swift`, `Updates.swift`.
- `Ice/MenuBar/MenuBarManager.swift` — high-level menu bar state.
- `Ice/MenuBar/Modern/` — macOS 27 backend (`ModernMenuBarManager.swift`, `ModernItemEnumerator.swift`).
- `Ice/MenuBar/MenuBarItems/` — item discovery and image cache before macOS 27.
- `Ice/MenuBar/ControlItem/`, `IceBar/`, `LayoutBar/`, `Search/` — control items, Ice Bar, layout and search UI.
- `Ice/Utilities/Defaults.swift`, `Migration.swift` — stored settings and migrations.
- `MenuBarItemService/` — XPC helper for macOS 26 discovery.
- `IceTests/` — XCTest suite; `scripts/` — build cleanup and script tests.

### Reference Docs
Read only when the task needs it:
- [ARCHITECTURE.md](ARCHITECTURE.md) — structural or multi-module changes, startup, system boundaries, manual QA.
- [docs/MACOS_27.md](docs/MACOS_27.md) — changes to `Ice/MenuBar/Modern/` or macOS 27 behavior.
- [docs/TESTING.md](docs/TESTING.md) — running or changing XCTest and its CI.
- [docs/INSTALLER_TESTING.md](docs/INSTALLER_TESTING.md) — changes to `build-and-install.sh` or its tests.
- [FREQUENT_ISSUES.md](FREQUENT_ISSUES.md) — known user problems; [README.md](README.md) — features and install.
- `docs-internal/` — dated fix reviews; search by topic for menu bar regressions.

### Common Commands
- Xcode project: inspect schemes with `xcodebuild -list -project Ice.xcodeproj` before building.
- Debug build after confirming the scheme: `xcodebuild -project Ice.xcodeproj -scheme Ice -configuration Debug build`.
- The shared `Ice` scheme runs `scripts/unregister-build-products.sh` after build and test so `build.noindex` copies of Ice.app do not stay registered in Launch Services. Only the `Ice` scheme has this post-action; launching the Debug app via Run registers it again (launching always does). To clean up by hand: `scripts/unregister-build-products.sh build.noindex/Build/Products`.
- Use a full Xcode installation; Command Line Tools alone are not enough for normal project builds.
- macOS tests: `xcodebuild -project Ice.xcodeproj -scheme Ice -destination 'platform=macOS' CODE_SIGNING_ALLOWED=NO test`.

### Working Rules
- Keep changes small, reviewable, and tied to the requested behavior.
- Prefer existing architecture, naming, and helper patterns over new abstractions.
- Validate data at system boundaries instead of relying on guessed shapes.
- Update docs when behavior, commands, architecture, or setup changes.
- Run the narrowest relevant verification first, then broader checks when risk warrants it.
- If a command cannot run, record the blocker and the residual risk in the handoff.
<!-- END:cross-agent-agent-rules -->

## Notes

- This app touches menu bar internals, Accessibility, Screen Recording, CoreGraphics windows, event monitoring, and private bridging APIs. Keep changes narrow and verify manually when touching those paths.
- `AppState` owns the long-lived managers; avoid creating parallel global state.
- Persist settings through `Defaults.Key` and add migrations when stored values change.
- Test both missing-permission and granted-permission launch paths when changing startup or permissions code.
