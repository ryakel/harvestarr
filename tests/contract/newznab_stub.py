"""A Usenet indexer offering the titles it is given. Runs inside a container beside Prowlarr."""

import json
import sys
import time
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HOST, *TITLES = sys.argv[1:]
FETCHED = []

CAPS = """<?xml version="1.0"?><caps><server title="stub"/><limits max="100" default="100"/>
<searching><search available="yes" supportedParams="q"/>
<tv-search available="yes" supportedParams="q,season,ep,tvdbid"/>
<movie-search available="yes" supportedParams="q,imdbid,tmdbid"/></searching>
<categories><category id="2000" name="Movies"/><category id="5000" name="TV"/>
</categories></caps>"""

NZB = """<?xml version="1.0" encoding="UTF-8"?><nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">
<file poster="a" date="1700000000" subject="x"><groups><group>a.b.c</group></groups>
<segments><segment bytes="100" number="1">a@b</segment></segments></file></nzb>"""


def item(number, title):
    category = 5000 if ".S0" in title else 2000
    link = f"http://{HOST}/nzb/{number}.nzb"
    return f"""<item><title>{title}</title><guid isPermaLink="true">http://{HOST}/{number}</guid>
<link>{link}</link><pubDate>{formatdate(time.time() - 259200)}</pubDate>
<enclosure url="{link}" length="3000000000" type="application/x-nzb"/>
<newznab:attr name="category" value="{category}"/>
<newznab:attr name="size" value="3000000000"/></item>"""


def feed():
    items = "".join(item(number, title) for number, title in enumerate(TITLES))
    return f"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"
xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/"><channel>
<newznab:response offset="0" total="{len(TITLES)}"/>{items}</channel></rss>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/fetched":
            body, kind = json.dumps(FETCHED), "application/json"
        elif url.path.startswith("/nzb/"):
            FETCHED.append(TITLES[int(url.path[5:-4])])
            body, kind = NZB, "application/x-nzb"
        else:
            caps = parse_qs(url.query).get("t") == ["caps"]
            body, kind = CAPS if caps else feed(), "application/xml"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()  # noqa: S104
