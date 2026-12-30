"""Build a repeatable CPU Blender fixture, including calibrated cameras."""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

arguments = sys.argv[sys.argv.index("--") + 1:]
output = Path(arguments[0]).resolve()
smoke = "--smoke" in arguments[1:]
views_per_height = 13 if smoke else 26
photos = output / "photos"
photos.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 2
scene.cycles.use_denoising = False
scene.cycles.max_bounces = 2
scene.render.threads_mode = "FIXED"
scene.render.threads = 4
scene.render.resolution_x = 960 if smoke else 1920
scene.render.resolution_y = 540 if smoke else 1080
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "JPEG"
scene.render.image_settings.quality = 96
scene.view_settings.view_transform = "Standard"


def material(name, palette, scale):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    shader = nodes.get("Principled BSDF")
    tex = nodes.new("ShaderNodeTexNoise")
    tex.inputs["Scale"].default_value = scale
    tex.inputs["Detail"].default_value = 3
    coord = nodes.new("ShaderNodeTexCoord")
    links.new(coord.outputs["Object"], tex.inputs["Vector"])
    ramp = nodes.new("ShaderNodeValToRGB")
    first, last = ramp.color_ramp.elements
    first.position, first.color = palette[0]
    last.position, last.color = palette[-1]
    for position, color in palette[1:-1]:
        ramp.color_ramp.elements.new(position).color = color
    links.new(tex.outputs["Fac"], ramp.inputs[0])
    links.new(ramp.outputs[0], shader.inputs["Base Color"])
    links.new(ramp.outputs[0], shader.inputs["Emission Color"])
    shader.inputs["Emission Strength"].default_value = 0.28
    shader.inputs["Roughness"].default_value = 0.78
    return mat


object_material = material("Spotted ceramic", [
    (0.25, (0.012, 0.027, 0.17, 1)), (0.43, (0.012, 0.13, 0.23, 1)),
    (0.53, (0.04, 0.46, 0.42, 1)), (0.59, (0.82, 0.69, 0.08, 1)),
    (0.68, (0.57, 0.11, 0.027, 1)),
], 24)
table_material = material("Patterned cloth", [
    (0.26, (0.045, 0.019, 0.03, 1)), (0.42, (0.32, 0.12, 0.14, 1)),
    (0.53, (0.51, 0.36, 0.29, 1)), (0.64, (0.84, 0.75, 0.61, 1)),
], 17)

sectors = 148
levels = 64
vertices = []
for level in range(levels + 1):
    z = level / levels
    radius = (0.37 + 0.22 * math.sin(math.pi * z)**1.2
              + 0.025 * math.sin(2 * math.pi * 5 * z))
    for column in range(sectors):
        a = column * 2 * math.pi / sectors
        ripples = 1 + 0.085 * math.cos(3 * a + z) + 0.034 * math.cos(15 * a - 2 * z)
        vertices.append((0.14*z*z + radius*ripples*math.cos(a),
                         0.84*radius*ripples*math.sin(a),
                         z*(1 + 0.025*math.sin(a) + 0.024*math.cos(2*a))))
faces = []
for level in range(levels):
    for column in range(sectors):
        a = level * sectors + column
        b = level * sectors + (column + 1) % sectors
        faces.append((a, b, b + sectors, a + sectors))
faces.append(tuple(reversed(range(sectors))))
faces.append(tuple(range(levels * sectors, (levels + 1) * sectors)))
mesh = bpy.data.meshes.new("Ground truth")
mesh.from_pydata(vertices, [], faces)
mesh.update()
part = bpy.data.objects.new("Ceramic", mesh)
scene.collection.objects.link(part)
part.data.materials.append(object_material)
for poly in part.data.polygons:
    poly.use_smooth = len(poly.vertices) == 4
mesh.calc_loop_triangles()
with (output / "truth.obj").open("w") as handle:
    for vertex in vertices:
        print("v", *vertex, file=handle)
    for face in mesh.loop_triangles:
        print("f", *(i + 1 for i in face.vertices), file=handle)

bpy.ops.mesh.primitive_plane_add(size=6)
table = bpy.context.object
table.location.z = -0.006
table.data.materials.append(table_material)
scene.world = bpy.data.worlds.new("Studio")
scene.world.use_nodes = True
scene.world.node_tree.nodes.get("Background").inputs[0].default_value = (0.37, 0.43, 0.5, 1)
scene.world.node_tree.nodes.get("Background").inputs[1].default_value = 0.45
for location, power, size in [((0, -1.2, 5), 310, 4), ((-2, 2, 3), 200, 3)]:
    bpy.ops.object.light_add(type="AREA", location=location)
    lamp = bpy.context.object
    lamp.data.energy, lamp.data.shape, lamp.data.size = power, "DISK", size
    lamp.rotation_euler = (-lamp.location).to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add()
camera = bpy.context.object
scene.camera = camera
camera.data.lens = 37
camera.data.sensor_width = 36
focal = scene.render.resolution_x * camera.data.lens / camera.data.sensor_width


def render(path, theta, height):
    camera.location = (2.75 * math.cos(theta), 2.75 * math.sin(theta), height)
    camera.rotation_euler = (Vector((0, 0, 0.48)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()
    extrinsic = camera.matrix_world.to_3x3().transposed()
    extrinsic[1] = -extrinsic[1]
    extrinsic[2] = -extrinsic[2]
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    return {"name": path.name, "eye": list(camera.location),
            "rotation": [list(row) for row in extrinsic]}


cameras = []
for height in (1.23, 2.12):
    for i in range(views_per_height):
        path = photos / f"{len(cameras):03}.jpg"
        cameras.append(render(path, 2 * math.pi * i / views_per_height, height))
heldout = render(output / "heldout.jpg", 0.57, 1.65)
table.hide_render = True
scene.render.film_transparent = True
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"
render(output / "heldout-object.png", 0.57, 1.65)
(output / "cameras.json").write_text(json.dumps(
    {"focal": focal, "width": scene.render.resolution_x, "height": scene.render.resolution_y,
     "views": cameras, "heldout": heldout}))
