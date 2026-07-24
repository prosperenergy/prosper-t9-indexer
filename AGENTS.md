# Local guardrails

- Default to metadata-only. Add copy-and-verify staging only after Craig's separate exact staging GO; never add move, delete, unlink, process-control, credential, or scheduler-activation behavior without the matching exact approval.
- Keep raw paths, filenames, document content, secrets, and hashes out of Redis, Supabase, GitHub, logs, and chat artifacts. The full map remains in the local T9 SQLite catalog.
- Protected and runtime trees must remain excluded from traversal; do not weaken those filters for completeness.
- Any future migration phase must copy to T9, verify size plus checksum/xattrs, write a rollback manifest, and receive a fresh approval before source release.
- Scheduler and launchd files are templates only. Do not install, load, or activate them without Craig's separate exact approval.
