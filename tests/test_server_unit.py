"""Unit tests for the MCP server. No Blender needed: a fake add-on socket stands in for it."""
import asyncio
import base64
import json

import pytest

from blender_mcp import gen3d, server
from conftest import FIXTURES

SCRIPTS = FIXTURES / "scripts"

EXPECTED_TOOLS = {
    "get_scene_info", "get_object_info", "execute_blender_code",
    "get_polyhaven_categories", "search_polyhaven_assets", "download_polyhaven_asset",
    "set_texture", "get_polyhaven_status",
    "get_hyper3d_status", "generate_hyper3d_model_via_text", "generate_hyper3d_model_via_images",
    "poll_rodin_job_status", "import_generated_asset",
    "get_viewport_screenshot", "list_pipeline_scripts", "run_script_file",
    "generate_3d_via_api", "poll_3d_api_task", "rig_3d_via_api", "import_3d_api_result",
}


# ----------------------------------------------------------------------------- registration

def test_all_tools_registered():
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    missing = EXPECTED_TOOLS - names
    assert not missing, f"tools missing: {sorted(missing)}"


def test_prompts_registered():
    names = {p.name for p in asyncio.run(server.mcp.list_prompts())}
    assert {"game_asset_pipeline", "asset_creation_strategy"} <= names


def test_every_tool_has_a_description():
    for tool in asyncio.run(server.mcp.list_tools()):
        assert (tool.description or "").strip(), f"{tool.name} has no description"


# ----------------------------------------------------------------------------- connection

def test_no_blender_gives_readable_error(monkeypatch):
    from conftest import _free_port
    monkeypatch.setattr(server, "BLENDER_PORT", _free_port())  # nothing listening there
    monkeypatch.setattr(server, "_blender_connection", None)
    out = server.get_scene_info(None)
    assert "Could not connect to Blender" in out


def test_scene_info_roundtrip(fake_blender):
    fake_blender.handlers["get_scene_info"] = lambda p: {"name": "Scene", "object_count": 0, "objects": []}
    out = json.loads(server.get_scene_info(None))
    assert out["name"] == "Scene"


def test_large_reply_in_small_chunks(fake_blender):
    """The server must reassemble a JSON reply that arrives in many TCP pieces."""
    big = "x" * 200_000
    fake_blender.chunk_size = 4096
    fake_blender.handlers["execute_code"] = lambda p: {"executed": True, "result": big}
    out = server.execute_blender_code(None, "print('x')")
    assert out.endswith(big)


def test_addon_error_is_reported(fake_blender):
    def boom(params):
        raise RuntimeError("NameError: name 'bpyy' is not defined")
    fake_blender.handlers["execute_code"] = boom
    out = server.execute_blender_code(None, "bpyy.ops")
    assert out.startswith("Error executing code") and "bpyy" in out


def test_viewport_screenshot_decodes_png(fake_blender):
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 16
    fake_blender.handlers["get_viewport_screenshot"] = lambda p: {
        "image_base64": base64.b64encode(png).decode(), "width": 1, "height": 1}
    img = server.get_viewport_screenshot(None, max_size=321)
    assert img.data == png
    assert fake_blender.commands("get_viewport_screenshot")[-1]["params"]["max_size"] == 321


# ----------------------------------------------------------------------------- pipeline scripts

def test_list_pipeline_scripts_reads_docstrings_and_skips_private():
    rows = json.loads(server.list_pipeline_scripts(None, directory=str(SCRIPTS)))
    names = [r["script"].rsplit("/", 1)[-1] for r in rows]
    assert names == ["add_cube.py"]
    assert rows[0]["summary"].startswith("add_cube.py - test fixture")


def test_list_pipeline_scripts_without_folder(monkeypatch):
    monkeypatch.delenv("BLENDER_MCP_SCRIPTS_DIR", raising=False)
    assert "No scripts folder" in server.list_pipeline_scripts(None)


def test_run_script_file_missing_script():
    assert server.run_script_file(None, "/nope/does_not_exist.py").startswith("Error: script not found")


def test_run_script_file_sends_source_and_config(fake_blender, monkeypatch):
    """Relative names resolve in BLENDER_MCP_SCRIPTS_DIR; config reaches main(); report and log split."""
    monkeypatch.setenv("BLENDER_MCP_SCRIPTS_DIR", str(SCRIPTS))
    report = {"ok": True, "object": "Crate"}
    fake_blender.handlers["execute_code"] = lambda p: {
        "executed": True,
        "result": "[add_cube] created Crate\n" + server._RESULT_MARKER + json.dumps(report) + "\n"}
    out = server.run_script_file(None, "add_cube.py", {"name": "Crate", "size": 0.5})

    code = fake_blender.commands("execute_code")[-1]["params"]["code"]
    assert "def main(config=None):" in code  # the script's own source was sent
    # The config is passed as a JSON string literal; decoding it must give back what we sent.
    assert '"{\\"name\\": \\"Crate\\", \\"size\\": 0.5}"' in code
    head, _, log = out.partition("--- log ---")
    assert json.loads(head) == report
    assert "created Crate" in log


def test_run_script_file_without_report(fake_blender):
    fake_blender.handlers["execute_code"] = lambda p: {"executed": True, "result": "Traceback: boom"}
    out = server.run_script_file(None, str(SCRIPTS / "add_cube.py"))
    assert out.startswith("Script ran but returned no report") and "boom" in out


# ----------------------------------------------------------------------------- gen3d wrappers

def test_bad_provider_is_reported_not_exited():
    out = json.loads(server.poll_3d_api_task(None, provider="nope", task_id="t1"))
    assert out["ok"] is False and "provider must be one of" in out["error"]


def test_missing_api_key_is_reported(monkeypatch):
    for key in ("TRIPO_API_KEY", "MESHY_API_KEY", "RODIN_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    out = json.loads(server.poll_3d_api_task(None, provider="tripo", task_id="t1"))
    assert out["ok"] is False
    assert "TRIPO_API_KEY" in json.dumps(out)


def test_gen3d_providers():
    assert set(gen3d.PROVIDERS) == {"tripo", "meshy", "rodin"}
