"""ASGI entry point: `uvicorn app.main:app`.

`fort` is exposed for FastFort's CLI, e.g.
`uv run fastfort check --deploy --app app.main:fort`.
"""

import logging

from app.factory import create_app

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

app = create_app()
fort = app.state.fort
