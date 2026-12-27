import socket
import threading
import time
from contextlib import contextmanager

import uvicorn


@contextmanager
def serve(app, **options):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                access_log=False,
                lifespan="off",
                log_level="error",
                **options,
            )
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            yield port
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()
