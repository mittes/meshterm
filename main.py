from interface import MeshTerm
from meshcore_client import MeshCoreClient


if __name__ == "__main__":

    client = MeshCoreClient(
        port="/dev/ttyACM0",
        retry_interval=5,
        heartbeat_interval=30,
        heartbeat_timeout=10
    )


    MeshTerm(client).run()