---
id: troubleshooting-sync
title: Troubleshooting File Sync
doc_type: troubleshooting
tiers: [all]
effective_date: 2026-04-01
version: "2.0"
---

# Troubleshooting File Sync

## Files Not Syncing

1. Check the Lumora desktop app status icon. A grey cloud means sync is paused — click it and choose "Resume sync".
2. Confirm the device is online and that a firewall or VPN is not blocking `*.sync.lumora.example` on port 443.
3. Check available storage. Sync stops when the plan's storage limit is reached (15 GB on Free).
4. Sign out of the desktop app and sign in again to refresh the session token.
5. If the problem continues, collect logs from Help > Export diagnostics and create a technical ticket.

## Sync Conflicts

When the same file is edited on two devices while offline, Lumora keeps both versions. The second copy is renamed `filename (conflicted copy, device-name, date)`. Compare the copies and delete the one you do not need. Conflicted copies count toward storage.

## Error Codes

| Code | Meaning | What to do |
|---|---|---|
| SYNC-401 | Session expired | Sign out and sign back in to the desktop app. |
| SYNC-413 | File larger than the 50 GB per-file limit | Split or compress the file. |
| SYNC-429 | Too many changes in a short time | Wait 15 minutes; sync resumes automatically. |
| SYNC-507 | Storage quota exceeded | Free up space or upgrade the plan / buy a storage pack. |
| SYNC-600 | Path too long or invalid characters | Rename the file to remove `< > : " \| ? *` and keep paths under 260 characters on Windows. |

## Restoring Deleted Files

Deleted files can be restored from the web app under Trash or the file's Version history, within the version-history period of the plan (7 days Free, 180 days Pro, 10 years Enterprise).
