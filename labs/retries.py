"""Observe a committed write whose HTTP response never reaches the client."""

import argparse
from contextlib import closing, contextmanager
from http.client import HTTPConnection, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Lock, Thread


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", location=None):
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        if body:
            self.send_header("Content-Type", "application/json")
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        if self.path != "/jobs":
            self.reply(404)
            return
        with closing(sqlite3.connect(self.server.database)) as db:
            rows = db.execute("SELECT id, task FROM jobs ORDER BY id").fetchall()
        self.reply(200, json.dumps(rows).encode())

    def do_POST(self):
        if self.path == "/jobs":
            self.write_job(None)
        else:
            self.reply(404)

    def do_PUT(self):
        if self.path == "/jobs/42":
            self.write_job(42)
        else:
            self.reply(404)

    def write_job(self, job_id):
        size = int(self.headers["Content-Length"])
        task = self.rfile.read(size).decode()
        with closing(sqlite3.connect(self.server.database)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if job_id is None:
                insert = db.execute("INSERT INTO jobs(task) VALUES (?)", (task,))
                job_id = insert.lastrowid
                status = 201
            else:
                existing = db.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone()
                db.execute(
                    "INSERT INTO jobs(id, task) VALUES (?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET task=excluded.task",
                    (job_id, task),
                )
                status = 204 if existing else 201

        # The SQLite transaction has committed. Discard exactly one response.
        with self.server.fault_lock:
            if self.server.drop_next:
                self.server.drop_next = False
                self.close_connection = True
                return
        self.reply(status, location=f"/jobs/{job_id}" if status == 201 else None)


@contextmanager
def serve():
    with TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.database = Path(folder) / "jobs.db"
        with closing(sqlite3.connect(server.database)) as db, db:
            db.execute("CREATE TABLE jobs(id INTEGER PRIMARY KEY, task TEXT NOT NULL)")
        server.fault_lock = Lock()
        server.drop_next = True
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            worker.join()


def request(address, method, path, body=None):
    with closing(HTTPConnection(*address, timeout=5)) as connection:
        headers = {"Content-Type": "text/plain"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        reply = connection.getresponse()
        return reply.status, reply.read()


def snapshot(address):
    status, body = request(address, "GET", "/jobs")
    assert status == 200
    return json.loads(body)


def exercise(case):
    path, first_id, retry_status, final_ids = {
        "post": ("/jobs", 1, 201, [1, 2]),
        "put": ("/jobs/42", 42, 204, [42]),
    }[case]
    method = case.upper()
    task = b"export"
    with serve() as address:
        try:
            request(address, method, path, task)
        except RemoteDisconnected:
            pass
        else:
            raise AssertionError("expected the first connection to close before response headers")
        assert snapshot(address) == [[first_id, "export"]]
        print(f"{method} {path}: response=lost  committed_ids=[{first_id}]")

        status, _ = request(address, method, path, task)
        rows = snapshot(address)
        assert status == retry_status and rows == [[job_id, "export"] for job_id in final_ids]
        print(f"retry: status={status}  committed_ids={[job_id for job_id, _ in rows]}  rows={len(rows)}")


def main():
    cases = ("post", "put")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", nargs="?", choices=cases)
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    if args.list:
        print(*cases, sep="\n")
        return
    for case in [args.case] if args.case else cases:
        exercise(case)


if __name__ == "__main__":
    main()
