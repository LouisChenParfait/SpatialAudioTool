"""Spatial Audio Tool 核心模块。"""
from .project import Project, Source, Keyframe
from .ambisonics import encode_project, probe_duration
from .mux import mux, inject_spatial_metadata
from .detect import prelocate

__all__ = ["Project", "Source", "Keyframe", "encode_project", "probe_duration",
           "mux", "inject_spatial_metadata", "prelocate"]
