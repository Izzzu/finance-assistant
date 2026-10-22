# Future improvements

Shortcuts in the hosted app, kept simple on purpose for a two-person household. Each one is fine at
this size; the last column says what to do if that stops being true. Running the app is in
[OPERATIONS.md](OPERATIONS.md), the design in [ARCHITECTURE.md](ARCHITECTURE.md).

| Shortcut | What it means | Future improvement |
|---|---|---|
| **No write lock on the user databases.** The app works on local copies and saves each file to Blob Storage, assuming it's the only replica. | A deploy, or a setting change that creates a new revision (such as switching the model), runs the old and the new revision side by side for about a minute. A change made on the old one in that minute can be overwritten without a warning. Azure may do the same when it moves the replica during maintenance. **Don't use the app while deploying.** Blob versioning keeps every save, so a lost change is still in an older version. | Only one replica may write: a Blob lease (built in Phase 1, `e68fcb9`, removed in Phase 2), or save only if the blob hasn't changed since it was loaded (an ETag check). |
| **One app replica; scan jobs live in memory.** | A restart or deploy during a scan stops it. Scan again. | A job queue with its status in storage. |
| **The home IP is assumed static.** | If it changes, the app answers 403 until `home_ip_cidrs` is updated and applied. | A script that updates it (Phase 3). |
| **No network of its own (VNet).** | Outbound traffic from the containers isn't limited by the network. The app itself only calls Ollama and Blob Storage. | A VNet with NSG/UDR and private endpoints: about $20/month more, and a new environment. |
| **Models are uploaded by hand.** | See [How to update the model](OPERATIONS.md#how-to-update-the-model-in-the-application). | |
| **The PDF reader is AGPL-3.0** (PyMuPDF4LLM), so the app is AGPL-3.0 too. | Anyone who gets the app, or uses it over the network, can get its source under the same license. | To relicense the app's own code (MIT, Apache-2.0, commercial): replace the library in `app/pdf_pages.py` with a permissively licensed one, or buy Artifex's commercial license. |
| **No tracing yet.** | Timings come from the console logs in Log Analytics. | OpenTelemetry spans for each scan step, such as starting the AI (Phase 3). |
