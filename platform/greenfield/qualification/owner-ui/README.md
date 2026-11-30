# Organization history in T3 Desktop

Open **Settings → Maintenance → Local Sobol organization** on the local desktop. Choose the branch and scope to inspect the complete organization, one matryoshka, an organizational subtree or one work order. A scoped historical view uses the selected revision's hierarchy. **Replay** reconstructs the same committed facts without running inference or tools. Clearing the revision and refreshing returns to the live head.

Use **Pause scope**, **Resume scope** or **Create checkpoint** from the current head. A concurrent change rejects the stale request. Refresh to inspect the new head. Retrying an unconfirmed command with unchanged arguments preserves the request ID. Forking a saved checkpoint opens the independent branch. **Compare branches** reports whole-branch changes at the indicated revisions. Expand any record to inspect its origin, links, state and pinned references.

The trusted T3 desktop main frame exposes a finite set of organization commands. The main process obtains its existing local environment session and posts to the local T3 organization endpoint. The main process selects the origin, fixes the path and rejects redirects. The settings panel operates on the local backend. The owner credential stays in the main-side request.

## Qualification

The candidate workflow runs the actual React panel and T3 theme in headless Chromium against the compiled T3 owner endpoint. The fixture creates two temporary branches. A Playwright main-frame bridge substitutes for Electron preload in this browser run. The production main HTTP transport, command schema, SQLite command implementation and the authenticated owner endpoint are exercised. The desktop transport test also checks the loopback destination and redirect refusal. Electron's standard DesktopIpc trusted-sender checks apply to the production IPC handler.

To run the Chromium exercise separately, materialize the pinned T3 candidate and install its dependencies. Copy the two npm package files in this directory into a temporary dependency directory and run npm ci there. Launch the driver with Node 26:

```sh
node platform/greenfield/qualification/owner-ui/run.mjs \
  --t3 "$T3_CHECKOUT" --deps "$UI_DEPS" --chromium "$CHROME" --receipt "$OUTPUT"
```

The standalone command uses a fresh SQLite file and an isolated loopback HTTP fixture. To test a separately launched disposable T3 candidate, additionally pass `--origin http://127.0.0.1:PORT` and supply its temporary owner bearer on standard input. The runner records which transport was used. It checks four scopes, historical replay, stale revision rejection, pause/resume, a saved checkpoint, independent forking, branch differences and the absence of the credential from renderer storage, form fields and URLs.


For an additional check in the pinned Electron 44.10.1 runtime, pass `--electron /absolute/path/to/electron`. A complete T3 checkout supplies its production Clerk preload dependency. A separate installation can be selected using `--electron-deps /absolute/tool/prefix`. The fixture loads the actual T3 preload in a BrowserWindow with context isolation and the real IPC schema, method, T3 trusted main-frame guard and HTTP transport. A second BrowserWindow using the same preload is refused. The window, backend pool and session services are supplied by the isolated fixture. Its evidence is recorded under `nativeElectron`. On isolated Linux test hosts that cannot start Chromium's process sandbox, `SOBOL_ELECTRON_TEST_NO_SANDBOX=1` selects the test runtime's headless fallback.
