# Installer backup isolation

The standard Ice app now stores backups in Application Support to keep them out of app launchers. Custom destinations default to their own adjacent backup folder so testing a build cannot prune the standard app's rollback copies. An explicit ICE_BACKUP_DIR takes priority and should be unique per destination.

The scratch regression failed before the fix with five simulated production backups. All 63 isolated installer tests passed afterward. Bash syntax and four path-selection checks passed, including both defaults and both overrides. No live install was run.
