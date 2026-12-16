---
name: stitch
description: "Talk to Google Stitch from an agent session: create projects, generate screens, and fetch screenshot/HTML artifacts with provenance. Use when a task mentions Stitch, designing a screen or component upstream, or retrieving Stitch exports. Requires the stitch MCP server configured in the harness and a STITCH_API_KEY environment variable; if either is missing, report the gap with the exact setup instead of improvising."
---

# Stitch

Google Stitch is upstream visual exploration only: a screen designed there is a
brief and a picture, never runtime code. This skill covers talking to Stitch
from an agent session and bringing artifacts (screenshot PNG, generated HTML)
down to local files with their provenance intact. Auditing an export into
`templ` components and drift-checking it afterwards belong to the companion
`hypergo-pwa` skill (`design_audit.py`); building the component by hand
belongs to the application workflow.

## Prerequisite: the harness must be wired up

Check before promising anything:

1. The session exposes Stitch MCP tools (e.g. a `stitch` namespace with
   `list_projects`, `generate_screen_from_text`, `get_screen`,
   `download_file`). Make one read-only call (`list_projects`, small page
   size) to prove the connection actually works.
2. The `STITCH_API_KEY` environment variable is set. Check presence by name
   only; never print its value, and never write it into a repository file.

If either is missing, stop and report the exact gap. For OpenCode the global
setup is `~/.config/opencode/opencode.jsonc`:

```jsonc
{
  "mcp": {
    "servers": {
      "stitch": {
        "type": "remote",
        "url": "https://stitch.googleapis.com/mcp",
        "headers": { "X-Goog-Api-Key": "{env:STITCH_API_KEY}" }
      }
    }
  }
}
```

Verify in the TUI with `/mcps` if the server shows as unauthenticated.
Verify by tool call, not by `opencode mcp list`: on at least one machine that
listing reported no servers while live Stitch calls succeeded. In swarm-style
setups where workers cannot call MCP directly, the coordinator session makes
the calls and hands workers the downloaded files.

## Object model

`project → screen → files`. Every screen carries two file artifacts:

- a **screenshot** (`image/png`) — the visual evidence;
- **HTML code** (`text/html`) — the generated markup.

Resource names are the handles: `projects/{project}`,
`projects/{project}/screens/{screen}`, `projects/{project}/files/{file}`.
Record all three IDs wherever the artifact is used; they are the provenance.

## Generate a screen

1. `create_project` with a precise title (include the guide/app and purpose).
2. `generate_screen_from_text` with the project ID, device type, and a prompt
   that matches what the eventual implementation can actually produce —
   layout, exact copy, and restraint ("no buttons, no icons" when none are
   wanted). A prompt that asks for decoration the build cannot reproduce
   creates a misleading target.
3. `get_screen` with the returned screen resource name to learn its file
   names. Do not rely on `list_screens` immediately after generation; it can
   lag and return empty. The name returned by generation is authoritative.

Never edit a screen by pushing custom HTML and then editing it
(`update_screen` → `edit_screens` does not persist on pushed screens).
Regenerate, or generate variants, instead.

## Fetch artifacts (the easy route)

Download URLs returned by `get_screen` are **not public**: an unauthenticated
GET fails with HTTP 401, and a browser that is not signed in to Stitch shows
a sign-in/404 page. There are two authenticated routes; both return a JSON
envelope `{"dataString": ..., "imageMetadata": {"mimeType": ...}}` where an
image's `dataString` is base64 and HTML's `dataString` is the raw markup.

Preferred — the bundled script (stdlib core; Pillow only for cropping):

```sh
python3 scripts/stitch_download.py \
  --project <projectId> --file <screenshotFileId> \
  --out path/to/screen.png

python3 scripts/stitch_download.py \
  --project <id> --file <htmlFileId> --out path/to/screen.html

# guide images: crop the canvas to the component, keeping padding
python3 scripts/stitch_download.py \
  --project <id> --file <screenshotFileId> \
  --out path/to/component.png --crop-to-content --pad 60
```

Or `--url <downloadUrl>` instead of `--project/--file`, or `--input-json
<saved-envelope.json>` to decode an envelope offline (for example one returned
by the MCP `download_file` tool: its `image`/`html` fields are the same
payload). The script reads the key from `STITCH_API_KEY` (override with
`--env`), never prints it, and prints the artifact's byte count and SHA-256.

After fetching: confirm the file type and dimensions, **look at the image**
before embedding or citing it, and record its hash beside the resource IDs.

## Recording provenance

Wherever the artifact lands, keep one owner per fact:

- Engineering records (for example an app's `AGENTS.md`) hold the canonical
  Stitch project/screen IDs and the drift-check workflow.
- An audit snapshot manifest holds `tool`, `projectId`, `screenId`,
  `variantId`, whole-file `sourceSha256`, and the capture method/time.

Freeze the downloaded HTML/PNG byte-for-byte before auditing; later Stitch
edits must not silently change the evidence the audit describes. If a needed
state (empty, error, interruption…) is missing from Stitch, raise it as a
design gap instead of inventing it.

## Failure table

| Symptom | Cause | Fix |
|---|---|---|
| HTTP 401 on a download URL | No `X-Goog-Api-Key` header | Use the script or MCP `download_file`; never curl bare |
| Browser shows sign-in / 404 | Browser profile is not the MCP credential | Irrelevant route — use MCP/REST, not the browser |
| `list_screens` empty after generation | Listing lag | `get_screen` with the name generation returned |
| Session has no Stitch tools | MCP server not configured in this harness | Report the setup gap above; do not improvise a client |
| `opencode mcp list` says none configured | Listing can under-report live connections | Verify with a read-only `list_projects` call in-session |
