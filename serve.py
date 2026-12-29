#!/usr/bin/env python3

import asyncio

from textual_serve.server import Server

# Skapa och sätt en event-loop manuellt för Python 3.14
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

server = Server("python ./main.py", port=8080)
server.serve()
