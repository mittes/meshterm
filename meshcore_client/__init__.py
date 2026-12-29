"""MeshCore client package.

Split from the former single-module meshcore_client.py into focused
modules (connection, messages, echo, ack, trace, device, settings,
cli, repeater). The public API is re-exported here so existing
``from meshcore_client import ...`` imports keep working unchanged.
"""

from .client import MeshCoreClient
from .utils import format_contact_path

__all__ = ["MeshCoreClient", "format_contact_path"]
