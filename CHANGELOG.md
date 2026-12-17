# Changelog

## 0.1.1

Experimental patch for users running local UEFN tests. Back up the island and use a disposable edit session.

- Cleanup identifies each placed device by a unique actor tag and checks its recorded path when available. It preserves unrelated actors with the same label.
- An upload hold waits for work already in flight, prevents another batch from starting, and survives a restart. Wait for the hold and clean status together before uploading.
- A batch stops if a file it would rewrite has changed outside the bench. Cleanup preserves conflicting edits and the original files for reconciliation.
- A misheard selection triggers a save reset before retrying. Games with persistence still require a working `BenchResetSave`.
- Recovery records and Verse files are replaced atomically. The server and new `recover` command lock both project and state directories.
- Windows CI runs the simulated editor tests and builds the package on Python 3.11 and 3.14.

### Upgrade from 0.1.0

Finish cleanup on a healthy installation before upgrading. Version 0.1.1 refuses to delete actors based on an old label-only recovery record. If 0.1.0 was interrupted, keep the original state directory and restore the island from a known clean backup before starting with a new state directory.

### Live checks pending

On a disposable Windows island, compile the example and generated reset template, then run the example through the installed package. Verify device tags and cleanup in the Outliner, test an upload hold during preparation, interrupt and recover with the same config, and compare Content hashes against the backup. Check two stateful tests in both orders on an island that implements save reset.
