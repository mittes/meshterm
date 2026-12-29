#!/usr/bin/env python3
"""Webb-wrapper som exponerar Textual-appen (main.py) i webbläsaren.

SÄKERHETSGRÄNS: det finns ingen autentisering i denna wrapper — allt som
når servern får full interaktiv tillgång till MeshTerm (radiokomnandon,
kontakter, meddelanden). Servern binder därför uttryckligen till
127.0.0.1 (endast lokal åtkomst). Exponera den inte mot ett publikt
nätverk; vill du nå appen från en annan maskin, använd en SSH-tunnel:

    ssh -L 8080:127.0.0.1:8080 maskin

Appen startas med ``sys.executable`` (inter interpretern som kör denna
script) istället för "python" från PATH, vilket fungerar oberoende av
plattform (Windows saknar ofta "python" på PATH).
"""

import asyncio
import os
import sys

from textual_serve.server import Server

# Skapa och sätt en event-loop manuellt för Python 3.14
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

# Absolut sökväg till main.py bredvid denna script (citerad för shell-miljöer
# med mellanslag i sökvägen — både POSIX sh och Windows cmd)
main_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")

server = Server(
    f'"{sys.executable}" "{main_py}"',
    host="127.0.0.1",  # se säkerhetsgräns ovan — bind ALDRIG till 0.0.0.0
    port=8080,
    title="MeshTerm",
)
server.serve()
