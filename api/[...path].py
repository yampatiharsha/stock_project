from urllib.parse import urlparse

from app import Handler


class handler(Handler):
    def _normalize_path(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api"):
            path = path[len("/api"):]
            if path.rstrip("/") in ("", "/index", "/[...path]", "/[...path].py"):
                path = "/"
        self.path = path + (f"?{parsed.query}" if parsed.query else "")

    def do_GET(self):
        self._normalize_path()
        super().do_GET()

    def do_POST(self):
        self._normalize_path()
        super().do_POST()
