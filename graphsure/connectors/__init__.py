"""Connects the check to a graph. `connect("graph.toml")` reads any graph a mapping file describes."""

from .mapping import MappingError, connect

__all__ = ["MappingError", "connect"]
