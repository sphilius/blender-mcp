# CLAUDE.md: blender-mcp (sphilius fork)

**Package version:** 1.2.0 (`pyproject.toml`). The add-on reports `bl_info` version (1, 3).
**Checked against:** `main` at f17fbf5 (Dec 2025).
**Upstream:** fork of [ahujasid/blender-mcp](https://github.com/ahujasid/blender-mcp) at its v1.1-era code. Upstream has moved on (2.x, and GPL-3.0 from 2.4.0), so don't copy upstream code in without checking its licence.

This fork adds the tools that drive the Blender to Godot asset pipeline in
[sphilius/game-dev-starter-kit `pipeline3d/`](https://github.com/sphilius/game-dev-starter-kit/tree/main/pipeline3d):
pipeline scripts, viewport screenshots, and Tripo, Meshy and Rodin generation with your own key.

## Architecture

Two processes, two links:

```
MCP client (Claude, Cursor)
      │  MCP over stdio. mcp.run() picks no other transport.
      ▼
MCP server: src/blender_mcp/server.py (FastMCP "BlenderMCP")
      │  TCP socket, JSON, BLENDER_HOST:BLENDER_PORT (default localhost:9876)
      ▼
Blender add-on: addon.py (BlenderMCPServer, runs inside Blender)
```

- **`src/blender_mcp/server.py`** defines all the MCP tools and prompts. Most tools forward one command to the add-on. A few do their work in the server process: `list_pipeline_scripts`, the file read in `run_script_file`, and the `gen3d` provider calls.
- **`addon.py`** is installed into Blender. Its sidebar panel (View3D > Sidebar > BlenderMCP) starts the socket server and holds the Poly Haven and Hyper3D toggles, the Rodin mode and the API key. The socket is read on a background thread, but every command runs on Blender's main thread through `bpy.app.timers`.
- **`src/blender_mcp/gen3d.py`** is a CLI and library for the Tripo, Meshy and Rodin APIs. It's vendored verbatim from `game-dev-starter-kit/pipeline3d/gen3d.py`, so **change both copies together.**
- `main.py` is a thin entry point. The installed script is `blender-mcp = blender_mcp.server:main`.

### Socket protocol

- Request: `{"type": "<command>", "params": {...}}`
- Reply: `{"status": "success", "result": ...}` or `{"status": "error", "message": "..."}`
- There's no length prefix. Each side keeps reading until the buffer parses as JSON.
- Server timeout: `BLENDER_MCP_TIMEOUT` (default 180 s). Pipeline scripts can take minutes, so raise it for long bakes.
- The add-on only registers Poly Haven and Hyper3D commands while their checkboxes are on. Otherwise it replies `Unknown command type`.

## Tools (20) and prompts (2)

`tests/test_server_unit.py::EXPECTED_TOOLS` is the source of truth. Update it whenever you add or rename a tool.

**Core**
- `get_scene_info`, `get_object_info(object_name)`
- `execute_blender_code(code)` runs arbitrary Python in Blender and returns captured stdout.
- `get_viewport_screenshot(max_size=800)` returns a PNG of the first 3D viewport. The bytes travel over the socket, so it also works when Blender is on another machine. It needs Blender's UI and raises if there's no 3D viewport.

**Pipeline scripts** (this fork)
- `list_pipeline_scripts(directory=None)` lists the `*.py` files in `BLENDER_MCP_SCRIPTS_DIR` (or `directory`), skipping `_private` ones, with the first docstring line of each.
- `run_script_file(script_path, config=None)` reads the script in the server, appends a call to `main(config)`, sends it as `execute_code`, and returns the JSON after the `PIPELINE_RESULT ` marker, plus the tail of the log. The script must define `main(config) -> dict`. A relative `script_path` resolves inside `BLENDER_MCP_SCRIPTS_DIR`.

**Cloud generation with your own key** (this fork, via `gen3d`)
- `generate_3d_via_api(provider, mode, prompt, image_paths, options)` takes provider `tripo`, `meshy` or `rodin`, and mode `text`, `image` or `multiview`. It doesn't block: it returns a task id.
- `poll_3d_api_task(provider, task_id)` checks that task id.
- `rig_3d_via_api(provider, task_id, options)` works with `tripo` or `meshy` only.
- `import_3d_api_result(provider, task_id, name, download_dir, prefer)` downloads the result (default `~/pipeline3d_downloads`) and imports it. When `BLENDER_HOST` isn't local, Blender downloads the result URL itself instead.
- Keys come from the MCP server's environment: `TRIPO_API_KEY`, `MESHY_API_KEY`, `RODIN_API_KEY`.

**Poly Haven** (add-on checkbox): `get_polyhaven_status`, `get_polyhaven_categories`, `search_polyhaven_assets`, `download_polyhaven_asset`, `set_texture`

**Hyper3D Rodin through the add-on** (add-on checkbox, mode, key): `get_hyper3d_status`, `generate_hyper3d_model_via_text`, `generate_hyper3d_model_via_images`, `poll_rodin_job_status`, `import_generated_asset`. Both generate tools take `tier` (`Sketch`, `Regular`, `Detail`, `Smooth`, `Gen-2`) and `mesh_mode` (`Raw` or `Quad`).

The add-on's Rodin mode decides which IDs come back and which you pass on:

| Mode | Generate returns | Poll with | Import with |
| --- | --- | --- | --- |
| `MAIN_SITE` (hyper3d.ai, free-trial key available) | `{"task_uuid", "subscription_key"}` | `subscription_key` | `task_uuid` |
| `FAL_AI` (queue.fal.run) | fal.ai's queue response, passed through unchanged. Its `request_id` is the ID you need | `request_id` | `request_id` |

Image input also depends on the mode: `MAIN_SITE` takes `input_image_paths` (local files) and `FAL_AI` takes `input_image_urls`.

**Prompts:** `game_asset_pipeline` (stage order, generate → clean → look → rig → animate → export, plus the rules for Godot assets) and `asset_creation_strategy` (which integration to try first).

## Configuration

These are environment variables for the MCP server (set in the client's `mcpServers` entry):

| Variable | Default | Used for |
| --- | --- | --- |
| `BLENDER_HOST` / `BLENDER_PORT` | `localhost` / `9876` | where the add-on listens |
| `BLENDER_MCP_TIMEOUT` | `180` | socket timeout in seconds |
| `BLENDER_MCP_SCRIPTS_DIR` | unset | pipeline scripts, usually `<game-dev-starter-kit>/pipeline3d/blender` |
| `TRIPO_API_KEY`, `MESHY_API_KEY`, `RODIN_API_KEY` | unset | `*_3d_via_api` tools |

The README has a client config example. Users must also install this fork's `addon.py` in Blender, because the screenshot and the Rodin tier and mesh options live there.

## Tests and CI

```bash
uv sync                      # installs pytest (dev group)
uv run pytest -m "not blender"   # unit: fake add-on socket, no Blender, fast

BLENDER_BIN=/path/to/blender \
BLENDER_MCP_SCRIPTS_DIR=/path/to/game-dev-starter-kit/pipeline3d/blender \
uv run pytest -m blender     # real Blender running addon.py, driven over MCP stdio
```

- `tests/conftest.py` has `FakeBlender`, which speaks the socket protocol, and the fixture that launches real Blender (under `xvfb-run` on Linux without a display).
- The integration tests cover scene info and code, a fixture script, the viewport PNG, and the full creature build → rig → Godot GLB export from the starter kit.
- `.github/workflows/tests.yml` runs on every push and PR. Its `unit` job, plus a `blender` matrix of 4.5.17 (oldest supported LTS) and 5.3.0 (current), checks out game-dev-starter-kit for the pipeline scripts. If that repo is private, the `STARTER_KIT_TOKEN` secret (read-only, that repo only) is needed, or the creature pipeline test is skipped with a warning. To bump Blender, edit that matrix.
- New tool checklist: add it to `EXPECTED_TOOLS`, give it a docstring (a test checks every tool has one), add a unit test against `FakeBlender`, and add a `blender`-marked test if it touches real `bpy`.

## Gotchas

- **Errors are text, not MCP errors.** Most tools catch exceptions and return `"Error ..."` strings, so the client sees `isError=False`. Callers and tests have to read the text. `get_viewport_screenshot` is the exception: it raises.
- **`bpy.ops.wm.read_factory_settings` (or anything that reloads preferences) over MCP kills the add-on's socket server.** Clear the scene with data API calls instead.
- **Screenshots under Xvfb can come back all black.** For headless previews, use `run_script_file("render_preview.py", ...)`.
- `run_script_file` executes whatever file it's given inside Blender. It's as powerful as `execute_blender_code`.
- The add-on has a built-in Rodin free-trial key. The free trial has daily limits, and `get_hyper3d_status` says which key type is in use.
- `pyproject.toml` still has placeholder author and URLs, and a stray `.DS_Store` is committed. Both are known and harmless.

## Working on this repo

- Keep tool docstrings accurate: they're the tool descriptions agents read.
- Keep `gen3d.py` byte-identical with the starter kit copy.
- Changes to the add-on's protocol need matching changes in `FakeBlender`, or the unit tests will keep passing on a stale protocol.
- Licence is MIT (`LICENSE`).
