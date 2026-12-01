"""用 Blender 生成 three.js 场景资产（听者头部 + 方向指示 + 品牌火焰信标）。

运行：
  "D:\Program Files\Blender Foundation\Blender 5.2\blender.exe" -b \
      --python webui/tools/blender_stage.py -- --out webui/static/assets/stage.glb
"""
import argparse
import math
import os
import sys

import bpy
from mathutils import Vector


def arg(key, default=""):
    if key in sys.argv:
        return sys.argv[sys.argv.index(key) + 1]
    return default


def material(name, color, metal=0.0, rough=0.6, emissive=None):
    """不用节点：glTF 导出器直接取 diffuse_color，避免版本间输入名差异导致白色材质。"""
    m = bpy.data.materials.new(name)
    m.use_nodes = False
    m.diffuse_color = (*color, 1.0)
    return m


def smooth(obj):
    if obj.type == "MESH":
        for p in obj.data.polygons:
            p.use_smooth = True
    return obj


def build_avatar(avatar_mat, amber):
    """导入用户提供的戴耳机头像 STL，居中、等比缩放、降面后作为听者。

    原始模型：面朝 -Y，Z 轴向上（与 Blender/GLB 的 Y-up 转换后 +Z 为前一致）。
    """
    src = arg("--avatar", "")
    if not src:
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "..", "assets", "avatar.stl")
    src = os.path.abspath(src)
    if not os.path.isfile(src):
        raise FileNotFoundError(f"找不到头像 STL：{src}")

    bpy.ops.wm.stl_import(filepath=src)
    obj = bpy.context.object
    obj.name = "ListenerAvatar"

    # 以包围盒中心为原点，最长边归一化到 0.44（球体半径为 1，头像约占 22%）
    coords = [obj.matrix_world @ v.co for v in obj.data.vertices]
    mn = Vector((min(c[i] for c in coords) for i in range(3)))
    mx = Vector((max(c[i] for c in coords) for i in range(3)))
    center = (mn + mx) / 2
    size = max(mx - mn)
    k = 0.44 / size
    for v in obj.data.vertices:
        v.co = (obj.matrix_world @ v.co - center) * k
    obj.matrix_world.identity()

    # 降面：86k → 约 1.5 万三角面，保留耳机与五官轮廓
    dec = obj.modifiers.new("WebDecimate", "DECIMATE")
    dec.ratio = 0.18
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=dec.name)

    for p in obj.data.polygons:
        p.use_smooth = True
    obj.data.materials.append(avatar_mat)

    # 底部方位环：跟随头部转动，作为朝向参照；不再需要前方箭头或顶部信标
    bpy.ops.mesh.primitive_torus_add(major_radius=0.34, minor_radius=0.006,
                                     major_segments=64, minor_segments=8,
                                     location=(0, 0, -0.22))
    ring = bpy.context.object
    ring.name = "HeadingRing"
    ring.data.materials.append(amber)


def main():
    out = arg("--out", "")
    if not out:
        out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "..", "static", "assets", "stage.glb")
    out = os.path.abspath(out)
    os.makedirs(os.path.dirname(out), exist_ok=True)

    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)

    avatar = material("AvatarListener", (0.82, 0.72, 0.62))
    amber = material("BrandEmber", (1.0, 0.30, 0.0), metal=0.0, rough=0.5,
                     emissive=(1.0, 0.22, 0.0))

    build_avatar(avatar, amber)

    bpy.ops.export_scene.gltf(filepath=out, export_format="GLB",
                              export_apply=True, export_yup=True)
    print("STAGE_ASSET", out)


if __name__ == "__main__":
    main()
