"""The least of SABnzbd that Sonarr and Radarr need to list downloads.

Runs inside a container beside them. The jobs are fixed: one downloading, one failed, and one
completed in a folder that does not exist, so it can never import.
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

CATEGORY, DOWNLOADING, FAILED, UNIMPORTABLE = sys.argv[1:5]


def finished(job, name, status, storage="", message=""):
    return {
        "nzo_id": job,
        "name": name,
        "nzb_name": f"{name}.nzb",
        "category": CATEGORY,
        "status": status,
        "bytes": 700_000_000,
        "storage": storage,
        "fail_message": message,
        "download_time": 60,
    }


REPLIES = {
    "version": {"version": "4.5.1"},
    "get_config": {
        "config": {
            "misc": {
                "complete_dir": "/downloads",
                "enable_tv_sorting": False,
                "enable_movie_sorting": False,
                "enable_date_sorting": False,
                "pre_check": False,
                "history_retention": "",
                "history_retention_option": "all",
                "history_retention_number": 0,
            },
            "categories": [{"name": CATEGORY, "dir": "", "priority": 0, "pp": "", "script": ""}],
            "servers": [],
            "sorters": [],
        }
    },
    "queue": {
        "queue": {
            "paused": False,
            "slots": [
                {
                    "nzo_id": "job-downloading",
                    "filename": DOWNLOADING,
                    "cat": CATEGORY,
                    "status": "Downloading",
                    "mb": "700",
                    "mbleft": "350",
                    "timeleft": "0:10:00",
                    "percentage": "50",
                    "priority": "Normal",
                    "index": 0,
                }
            ],
        }
    },
    "history": {
        "history": {
            "slots": [
                finished("job-failed", FAILED, "Failed", message="Unpacking failed"),
                finished("job-unimportable", UNIMPORTABLE, "Completed", "/downloads/gone"),
            ]
        }
    },
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        mode = parse_qs(urlsplit(self.path).query).get("mode", [""])[0]
        body = json.dumps(REPLIES.get(mode, {"status": True})).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        """Accept any upload. It is not added to the queue."""
        self.rfile.read(int(self.headers["Content-Length"]))
        body = json.dumps({"status": True, "nzo_ids": ["job-added"]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()  # noqa: S104
