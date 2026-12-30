#!/usr/bin/env python3

import logging
import os

from core.storage import Store, load_config
from interface.interface import MeshTerm
from meshcore_client import MeshCoreClient
from meshcore_client.errors import init_error_log

if __name__ == "__main__":
    cfg = load_config()
    store = Store(cfg["data_dir"])

    # Alltid-på-fellogg: alla slukade undantag ( reconnect-stormar etc.)
    # hamnar i meshterm_errors.log i data_dir — synliga även utan
    # MESHTERM_DEBUG=1 och utan att röra stderr (Textual-displayen).
    init_error_log(cfg["data_dir"])

    # MESHTERM_DEBUG=1 -> logga diagnosticer (bl.a. repeater-inloggning)
    # till meshterm_debug.log i data_dir (slås på bara med env-variabeln,
    # ingen shell-omdirigering behövs):
    #
    #   MESHTERM_DEBUG=1 python3 main.py
    #   tail -f saves/meshterm_debug.log
    #
    # Filen trunkeras vid starten så den aldrig sväller okontrollerat.
    # OBS: loggen innehåller råa radiopaket och kan alltså innehålla
    # känslig trafik (meddelanden, nycklar) — dela den inte och rensa
    # den när felsökningen är klar. data_dir är gitignored.
    # bleak/asyncio-loggarna filtreras bort (de är really bråkiga).
    # meshcore-loggen släpps igenom på DEBUG-nivå: varje rå ram som
    # radiot skickar loggas ("Received data: <hex>"), inklusive paket
    # vi inte känner igen ("Unhandled packet type") — avgörande för
    # att se om repetern faktiskt svarar på inloggning.
    _meshterm_debug = bool(os.environ.get("MESHTERM_DEBUG"))
    if _meshterm_debug:
        logging.basicConfig(
            level=logging.DEBUG,
            format="%(asctime)s %(name)s %(levelname)s: %(message)s",
            # expanduser() så att "~/.local/share/meshterm" (default i
            # load_config) fungerar här med — Store expanderar redan ~.
            filename=os.path.join(os.path.expanduser(cfg["data_dir"]), "meshterm_debug.log"),
            filemode="w",
        )
        logging.getLogger("meshterm").setLevel(logging.DEBUG)

        class _NoisyFilter(logging.Filter):
            """Släpper bara varningar/fel från bråkiga biblioteksloggar.

            meshcore släpps igenom på alla nivåer — dess DEBUG-logg
            ("Received data: <hex>", "Unhandled packet type") är rådata
            från radiot och behövs för att felsöka t.ex. inloggning.
            """

            NOISY = ("bleak", "asyncio")

            def filter(self, record):
                if record.levelno < logging.WARNING:
                    return not record.name.startswith(self.NOISY)
                return True

        for handler in logging.getLogger().handlers:
            handler.addFilter(_NoisyFilter())

        # Tvinga meshcore-loggen på DEBUG även om biblioteket själv
        # sätter nivån (MeshCore.__init__ gör det via only_error).
        logging.getLogger("meshcore").setLevel(logging.DEBUG)

    client = MeshCoreClient(
        port=cfg.get("port", "/dev/ttyACM0"),
        retry_interval=5,
        heartbeat_interval=30,
        heartbeat_timeout=10,
        store=store,
        transport=cfg.get("transport", "serial"),
        host=cfg.get("host", ""),
        tcp_port=int(cfg.get("tcp_port", 4000)),
        bt_address=cfg.get("bt_address"),
        bt_pin=cfg.get("bt_pin"),
    )

    MeshTerm(client).run()
