#!/usr/bin/env python3

from interface import MeshTerm
from meshcore_client import MeshCoreClient
from storage import Store, load_config


if __name__ == "__main__":

    cfg = load_config()
    store = Store(cfg["data_dir"])

    client = MeshCoreClient(
        port=cfg.get("port", "/dev/ttyACM0"),
        retry_interval=5,
        heartbeat_interval=30,
        heartbeat_timeout=10,
        store=store,
    )

    MeshTerm(client).run()