"""Vouch application entry point."""
import os
import sys

from vouch import create_app
from vouch.cli import register_cli

app = create_app()
register_cli(app)

if __name__ == "__main__" and len(sys.argv) == 1:
    app.run(
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG", "0") == "1",
    )
