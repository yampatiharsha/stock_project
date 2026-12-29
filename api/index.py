from urllib.parse import urlparse

from app import Handler


class handler(Handler):
    def do_GET(self):
        query = urlparse(self.path).query
        self.path = "/" + (f"?{query}" if query else "")
        super().do_GET()

    def do_POST(self):
        query = urlparse(self.path).query
        self.path = "/" + (f"?{query}" if query else "")
        super().do_POST()
