# 1. Python, FastAPI, SQLite and React

**Decision.** Python and FastAPI with SQLAlchemy, Alembic and SQLite, in one process with one
scheduler thread. React and TypeScript, built by Vite, served by the same process.

**Why not .NET.** It would make Sonarr and Radarr code easier to borrow, but the part worth
keeping is Stream Harvestarr's matching engine, which is Python and built on yt-dlp, also
Python. The upstream code we would most like to reuse, the interface, is not .NET.

**Why one process.** This serves one household. Scans take seconds and run one at a time.

**Layers.** Adapters produce `DiscoveryResult`; nothing else knows about upstream JSON.
Reconciliation turns a result into stored findings. The API only reads the database and queues
scans. Any of these can be replaced alone.

**Findings are rows that change, not a log.** Each is identified by application and external
ID. Rescans update it, disappearance resolves it, reappearance reopens it. Exclusions are
stored separately, so they outlive the finding.

**License.** GPL-3.0, required by reusing Stream Harvestarr code. Files adapted from it say so.
