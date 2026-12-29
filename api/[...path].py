from app import Handler


class handler(Handler):
    def _normalize_path(self):
        if self.path == "/api":
            self.path = "/"
        elif self.path.startswith("/api/"):
            self.path = self.path[len("/api"):]

    def do_GET(self):
        self._normalize_path()
        super().do_GET()

    def do_POST(self):
        self._normalize_path()
        super().do_POST()
