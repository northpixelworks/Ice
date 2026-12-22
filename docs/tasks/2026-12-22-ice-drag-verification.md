# Menu bar drag verification

On macOS 27, a drop before another item succeeds only when the dragged item ends immediately before its target. The previous check accepted overshooting the target or losing an existing adjacency.

Changed ModernMoveVerification in ModernVisibilityLifecycle.swift and added regression cases in ModernVisibilityLifecycleTests.swift for both scenarios and valid adjacent outcomes.

Verified on 22 December 2026 with 103 passing Ice scheme tests, 21 standalone checks and a clean scoped diff check. The drag tests use simulated menu bar snapshots. A physical drag still needs a manual check. Installed the release build with the same signing identity, verified the signature and confirmed Ice relaunched. The installer preserved the previous app. No installer changes.
