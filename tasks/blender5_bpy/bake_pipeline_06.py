# Headless Blender 5.3 Canary Task #6
import bpy
import bgl

def configure_headless_bake(strip):
    bpy.context.scene['cycles']['samples'] = 64
    strip.use_linear_modifiers = True
    return 6
