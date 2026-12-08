"""Run inside Blender: install + enable addon.py from this repo and start its socket server.

Usage: blender --python tests/fixtures/start_addon.py -- <repo_root> <port>
"""
import sys

import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
repo_root, port = argv[0], int(argv[1])

bpy.ops.preferences.addon_install(filepath=f"{repo_root}/addon.py", overwrite=True)
bpy.ops.preferences.addon_enable(module="addon")

import addon  # noqa: E402  (importable once installed)


def _start():
    srv = addon.BlenderMCPServer(port=port)
    srv.start()
    bpy.types.blendermcp_server = srv  # keep a reference so it isn't garbage-collected
    print(f"BLENDERMCP_TEST_READY {port}", flush=True)
    return None  # run once


# Start from a timer so the UI event loop (which runs add-on commands) is already up.
bpy.app.timers.register(_start, first_interval=1.0)
