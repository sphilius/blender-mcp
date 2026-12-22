"""Integration tests: real Blender running addon.py, driven through the MCP server over stdio.

Skipped automatically when Blender isn't available (see conftest.py). Run with:
    BLENDER_BIN=/path/to/blender uv run pytest -m blender
"""
import asyncio
import base64
import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from conftest import FIXTURES, REPO_ROOT

pytestmark = pytest.mark.blender


def call(port, steps, env_extra=None):
    """Start the real MCP server (stdio) pointed at Blender on `port`, run tool calls, return contents."""
    env = dict(os.environ, BLENDER_HOST="127.0.0.1", BLENDER_PORT=str(port), **(env_extra or {}))

    async def run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "blender_mcp.server"],
                                       env=env, cwd=str(REPO_ROOT))
        out = []
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                for name, args in steps:
                    res = await s.call_tool(name, args)
                    assert not res.isError, f"{name} failed: {res.content}"
                    out.append(res.content[0])
        return out

    return asyncio.run(run())


def test_scene_info_and_code(live_blender):
    scene, code = call(live_blender["port"], [
        ("get_scene_info", {}),
        ("execute_blender_code", {"code": "import bpy\nprint('VERSION', bpy.app.version_string)"}),
    ])
    info = json.loads(scene.text)
    assert "objects" in info and "object_count" in info
    assert "VERSION" in code.text  # stdout from Blender comes back to the caller


def test_run_fixture_script(live_blender):
    out, = call(live_blender["port"], [
        ("run_script_file", {"script_path": str(FIXTURES / "scripts" / "add_cube.py"),
                             "config": {"name": "CI_Cube", "size": 0.5}}),
    ])
    report = json.loads(out.text.partition("--- log ---")[0])
    assert report == {"ok": True, "object": "CI_Cube", "dimensions_m": [0.5, 0.5, 0.5]}


def test_viewport_screenshot_is_png(live_blender):
    # Content isn't checked: under a virtual display the viewport can read back black.
    img, = call(live_blender["port"], [("get_viewport_screenshot", {"max_size": 320})])
    assert img.type == "image"
    data = base64.b64decode(img.data)
    assert data.startswith(b"\x89PNG")


STARTER_KIT = os.environ.get("BLENDER_MCP_SCRIPTS_DIR")


@pytest.mark.skipif(not STARTER_KIT or not Path(STARTER_KIT, "quadruped_rig.py").exists(),
                    reason="set BLENDER_MCP_SCRIPTS_DIR to <game-dev-starter-kit>/pipeline3d/blender")
def test_creature_pipeline_to_godot_glb(live_blender, tmp_path):
    """The game pipeline end to end: build -> rig -> export a Godot-ready GLB."""
    glb = tmp_path / "wolf.glb"
    build, rig, export = call(live_blender["port"], [
        ("run_script_file", {"script_path": "build_lowpoly_creature.py", "config": {"preset": "wolf"}}),
        ("run_script_file", {"script_path": "quadruped_rig.py", "config": {}}),
        ("run_script_file", {"script_path": "export_for_godot.py", "config": {"export_path": str(glb)}}),
    ], env_extra={"BLENDER_MCP_SCRIPTS_DIR": STARTER_KIT})

    def report(content):
        return json.loads(content.text.partition("--- log ---")[0])

    b, r, e = report(build), report(rig), report(export)
    assert b["ok"] and b["non_manifold"] == 0 and b["tris"] <= 1000
    assert r["ok"] and r["unweighted_verts"] == 0
    assert {c["name"] for c in r["clips"]} >= {"idle", "walk", "attack", "death"}
    assert e["ok"] and e["bones"] == r["bones"]
    assert {a["name"] for a in e["animations"]} >= {"idle", "walk", "attack", "death"}
    assert glb.read_bytes()[:4] == b"glTF"  # binary glTF magic
