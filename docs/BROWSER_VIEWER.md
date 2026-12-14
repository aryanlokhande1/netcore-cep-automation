# Container browser viewer and exploratory browser (Phase 2C)

This lets you watch, and when explicitly enabled use, the browser that runs **inside the container**,
from a laptop over SSH. The host's own Chrome and its noVNC setup are not used or changed.

```
container  Xvnc :99  (instead of Xvfb)  ──RFB, Unix socket──►  ~/browser-runtime/netcore-display/vnc.sock
host       websockify + existing noVNC  ──HTTP/WebSocket, Unix socket──►  ~/browser-runtime/netcore-viewer/novnc.sock
laptop     ssh -L 127.0.0.1:6080:<novnc.sock>  ──►  http://127.0.0.1:6080/vnc.html
```

## Guarantees

| Property | How |
|---|---|
| The exact display the browser uses | The browser draws on Xvnc, which is the X server for that run; created per run and removed at the end |
| Unattended runs are unchanged | Only `compose.viewer.yaml` / `compose.explore.yaml` set `NETCORE_VIEWER`. Without it `netcore-xvfb` runs `xvfb-run` exactly as before. A viewer run does not need anyone watching or the gateway running. |
| View-only enforced by the server | Xvnc `-AcceptPointerEvents=0 -AcceptKeyEvents=0` in `view` mode (default for engine runs). `interact` (default for the exploratory browser) accepts keyboard and mouse. |
| No resizing, no clipboard | Both modes: `-AcceptSetDesktopSize=0 -AcceptCutText=0 -SendCutText=0 -SetPrimary=0 -SendPrimary=0` |
| No TCP listener | X11: `-nolisten tcp`. VNC: `-rfbunixpath` with `-rfbport -1` (the Unix path alone does not disable the default TCP port 5900+display). `netcore-display` checks TCP listeners before Xvnc starts and again once it is ready, refuses on any listener and names each one (address, port, owning process). The one exception is Docker's embedded DNS listener on a user-defined network (`127.0.0.11:<random port>`, used by the exploratory browser's `netcore-explore` network). It is accepted only if it exists before Xvnc starts, `127.0.0.11` is the container's resolver, it is the only listener on that address and no process in the container holds it. websockify listens on a Unix socket. No ports are published. |
| Access | `vnc.sock` is 0660, owned by the container user (10001); this host user reaches it through a default ACL on its folder. `novnc.sock` is 0600 in a folder that is not mounted into any container. Both are under the private home folder; reaching them from the laptop needs an SSH login as programmer1. |
| One session at a time | Exclusive `flock` on `session.lock`, held by the wrapper, Xvnc and the command; the kernel releases it on any exit, including SIGKILL. A socket left by a crashed session is replaced only under the lock. |
| Cleanup | The wrapper forwards SIGTERM/SIGINT/SIGHUP/SIGQUIT to the command, waits, stops Xvnc and removes the socket. The `--result-file` SIGTERM handling of the script engine keeps working. |
| Browser security | Unchanged: same user, `cap_drop: ALL` + `SYS_CHROOT`, `no-new-privileges`, seccomp profile, tmpfs profiles. The agent's Debian Chromium keeps its sandbox; the exploratory browser is launched exactly as the script engine launches Playwright Chromium (fresh temporary profile). |
| SELinux | Mounts use `selinux: z`. It has no effect while the Docker daemon runs without `--selinux-enabled` (the current setting) and labels the folders correctly if it is enabled. The host stays as it is; check for AVC denials after the first runs (below). |

## Files

- `docker/bin/netcore-xvfb`: picks Xvfb (default) or `netcore-display` (`NETCORE_VIEWER=view|interact`).
- `docker/bin/netcore-display`, `viewer/netcore_display.py`: the Xvnc session wrapper.
- `docker/bin/netcore-explore`, `viewer/explore.py`: exploratory browser with sanitized capture.
- `docker/bin/netcore-netcheck`: outbound HTTPS reachability check (no credentials).
- `viewer/authenticated.py`, `compose.explore-login.yaml`: authenticated exploration (`--login`).
- `compose.viewer.yaml`: viewer overlay for `engines` / `offline`. `compose.explore.yaml`: standalone `explore` service.
- `docker/history/viewer.Dockerfile`: candidate image (`phase2b-candidate` + TigerVNC + viewer files). The full `Dockerfile` installs the same package.
- `tools/netcore-viewer`: host gateway (`setup`, `start`, `status`, `check`, `stop`).
- `compose.service-viewer.yaml`: the API's worker, view-only; also used by the fallback's live test (`docs/FALLBACK.md`).
  The script and the agent each open a display of their own, one after the other; the noVNC page reconnects between them.
- `viewer/tests`: container tests (real Xvnc and Chromium; temporary folders only).

Never run `docker compose build` with `compose.viewer.yaml`: it would build the full Dockerfile under the candidate tag.

## Dependency

`tigervnc-standalone-server` **1.12.0+dfsg-8** from Debian bookworm (confirmed on EC2, 2026-12-09). It is
the default of `ARG TIGERVNC_VERSION` in both Dockerfiles, so full builds reproduce the viewer.

Both Dockerfiles switch the Debian APT sources (`/etc/apt/sources.list.d/debian.sources`, including
`debian-security`) from HTTP to HTTPS before `apt-get update`: outbound HTTP to `deb.debian.org` on port 80
times out on the EC2 host, while HTTPS works (verified from the Phase 2B container). Both run
`docker/apt-https.sh`, which stops the build if any active repository URI still uses plain HTTP (deb822
`URIs:` fields and `deb`/`deb-src` lines; comments such as the image's `snapshot.debian.org` notes and
`Enabled: no` entries are ignored), and runs `apt-get -o APT::Update::Error-Mode=any update`, failing on
any package index that cannot be downloaded. Package names and versions are
unchanged; only the transport differs.

## Exploratory browser

Start it with the `explore` service (commands in the Phase 2C report or `compose.explore.yaml`). In the terminal:

- type a short label and press Enter to capture the current page; `q` + Enter (or Ctrl+D) ends the session;
- files for upload tests go in `~/netcore-explore/inputs` (read-only in the container at
  `/run/netcore-explore/inputs`). Use synthetic data only.

Output: `~/netcore-explore/captures/<session>/`

| File | Content |
|---|---|
| `session.json` | start time, start URL (sanitized), viewer mode, options |
| `navigation.jsonl` | pages opened/closed, main-frame navigations, dismissed dialogs (type only), captures |
| `network.jsonl` | document/XHR/fetch: method, URL, query **keys**, status, content types, request size |
| `NNN-<label>/dom.json` | per frame: interactive elements with tag, role, accessible name, id/name/formcontrolname, classes, `data-*`, ARIA state, visibility, position, field facts and suggested selectors (`get_by_role`, `get_by_label`, `get_by_placeholder`, `get_by_text`, CSS with its match count) |
| `NNN-<label>/screenshot.png` | the viewport with masks (unless `--no-screenshots`) |

Sanitizing rules:

- Field values, cookies, headers, request and response bodies and dialog messages are never read.
  Fields record only `has_value`, checked state, file `accept`, option labels and placeholders.
- Text is kept only for controls and headings (buttons, links, labels, headings, table headers,
  options, tabs, menu items and similar), at most 80 characters, never for table cells or rows.
- Other visible text is recorded in `outline` only as a position (CSS path, row and cell index) and a shape
  such as `digits(8)`; the fixed interface words in `OUTLINE_WORDING` (for example `List ID`) are kept.
- Email addresses, numbers with 6 or more digits and long mixed tokens become `<email>`, `<digits>`, `<token>`,
  in text, attribute values, URL paths and titles. URLs keep scheme, host, path and fragment route; query values are dropped.
- Screenshots mask inputs, text areas, selects, editable areas, table cells, iframes and any element whose
  own text looks like an email address or phone number.
- Downloads are refused unless `--allow-downloads` (for example to keep a sample CSV template).
- Limits: text inside closed shadow roots, canvas and images is not inspected and is masked only when it
  is a field, cell or iframe. Treat captures as private evidence and review them before sharing.

The person using the exploratory browser is responsible for the Preview-only rule: never publish,
activate or send.

### Authenticated exploration (`--login`)

Signs in with the script engine's own `run.load_settings` and `netcore.login` (both unchanged), verifies
the approved tenant, opens the lists page and hands the same browser over:

```bash
sudo env NETCORE_PRIVATE_DIR=/srv/netcore-private NETCORE_DISPLAY_DIR=/home/programmer1/browser-runtime/netcore-display \
  NETCORE_EXPLORE_DIR=/home/programmer1/netcore-explore docker compose -f compose.explore.yaml -f compose.explore-login.yaml \
  run --rm explore --login
```

- `compose.explore-login.yaml` mounts the private settings read-only and the working copy of `viewer/`.
- Credentials are submitted once, never retried. A failure prints one `LOGIN FAILED` line (step, error code,
  sanitized page address, any visible error message) and ends with exit code 1.
- Recording starts only after the tenant is verified. The credential values are removed from all records, and
  the username is masked in screenshots. A page showing a password field is not captured.
- The lists page is opened by its captured route; if it does not appear, the person opens it.
- `--read-only` blocks known Netcore writes (the four segment writes, and any Netcore call named as one) and every
  file choice. It recognises calls by name, so it is a safety net and not permission to click anything.
- With `--read-only`, typing `open wa`, `open rcs` or `open sms` closes the other tabs, opens that campaign's Setup form,
  waits 10 seconds, then **locks** the session: every request except GET and HEAD is refused, to any host, so an autosave
  cannot get out. The lock lifts only while the next form loads. It does not cover websockets, which are announced.
- `+8 <label>` captures 8 seconds later, for a hover. `--known <value>` keeps an ID that is not contact data readable.
- `--segment-csv` (live segment session, approval needed): docs/SEGMENT_MODULE.md, Session B.
- The viewer accepts input during the sign-in, so leave the browser alone until the terminal says it is ready.

## SELinux check (operator)

```bash
getenforce
sudo docker info --format '{{json .SecurityOptions}}'
ls -Zd ~/browser-runtime/netcore-display ~/browser-runtime/netcore-viewer ~/netcore-explore/*
sudo ausearch -m AVC,USER_AVC -ts recent -i 2>/dev/null | grep -E 'Xvnc|websockify|chrom|netcore' || echo "no AVC records"
```
