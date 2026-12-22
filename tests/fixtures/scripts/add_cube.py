"""add_cube.py - test fixture: add a named cube and report it (pipeline-script contract: main(config) -> dict)."""

CONFIG = {
    "name": "TestCube",
    "size": 2.0,
}


def main(config=None):
    import bpy  # imported here so the file can be listed without Blender

    cfg = dict(CONFIG, **(config or {}))
    bpy.ops.mesh.primitive_cube_add(size=cfg["size"])
    obj = bpy.context.active_object
    obj.name = cfg["name"]
    print(f"[add_cube] created {obj.name}")
    return {"ok": True, "object": obj.name, "dimensions_m": [round(v, 3) for v in obj.dimensions]}
