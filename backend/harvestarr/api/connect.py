"""Harvestarr as an indexer and a download client, for a Sonarr that chooses videos itself.

It speaks as little of Newznab and SABnzbd as Sonarr needs. Sonarr is told of the videos that the
automatic streams found for missing episodes, decides by its own rules, and imports what it chose.
Nothing here writes to Sonarr. See docs/adr/0004-interoperability.md.
"""

import re
import secrets
from datetime import datetime
from email.utils import format_datetime
from xml.sax.saxutils import escape, quoteattr

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..actions import blocked, excluded
from ..core.time import utcnow
from ..database.models import Application, Download, Finding, Offer, Stream
from ..integrations.imports import join
from ..streaming.automatic import may_try, next_attempt
from ..streaming.downloads import RefusedError, resolution
from ..streaming.site import Video
from .deps import Db

router = APIRouter(tags=["connect"], include_in_schema=False)
CATEGORY = "tv"  # what Sonarr enters by itself
MAX_FILE = 100_000  # ours are under 1 kB
JOB = "harvestarr_"
CAPS = """<?xml version="1.0" encoding="UTF-8"?>
<caps><server title="Harvestarr"/><limits max="100" default="100"/><searching>
<search available="yes" supportedParams="q"/>
<tv-search available="yes" supportedParams="q,tvdbid,season,ep"/>
</searching><categories><category id="5000" name="TV"/></categories></caps>"""


def _application(db: Session, key: str) -> Application | None:
    rows = db.scalars(select(Application).where(Application.connect_key.is_not(None)))
    found = [row for row in rows if secrets.compare_digest(row.connect_key.encode(), key.encode())]
    return found[0] if found and found[0].enabled else None


# The indexer


def _xml(text: str) -> Response:
    return Response(text, media_type="application/xml")


def _problem(code: int, text: str) -> Response:
    return _xml(f'<?xml version="1.0"?><error code="{code}" description={quoteattr(text)}/>')


def release_name(finding: Finding, lines: int) -> str:
    """A name from which Sonarr reads the right episode and quality."""

    def plain(text: str) -> str:
        return re.sub(r"[\W_]+", ".", re.sub(r"['’]", "", text)).strip(".")

    number = f"S{finding.season:02}E{finding.episode:02}"
    parts = (plain(finding.group_title or ""), number, plain(finding.title))
    name = ".".join(part for part in parts if part)
    return f"{name}.{resolution(lines)}p.WEB-DL-Harvestarr"


def _offers(request: Request, db: Session, application: Application) -> list[tuple]:
    """What may be downloaded right now. The rules are those of an automatic download."""
    if not application.allow_import or request.app.state.downloader.staging is None:
        return []
    rows = db.execute(
        select(Offer, Finding)
        .join(Finding, Offer.finding_id == Finding.id)
        .join(Stream, Offer.stream_id == Stream.id)
        .where(
            Finding.application_id == application.id,
            Finding.kind == "episode",
            Finding.monitored,
            Finding.resolved_at.is_(None),
            ~excluded,
            or_(Finding.release_date.is_(None), Finding.release_date <= utcnow()),
            Stream.enabled,
            Stream.automatic,
        )
        .order_by(Offer.created_at.desc(), Offer.id)
    ).all()
    out_of_scope = request.app.state.searcher.out_of_scope
    return [
        (offer, finding)
        for offer, finding in rows
        if not blocked(finding) and not out_of_scope(finding) and may_try(_last(db, finding.id))
    ]


def _last(db: Session, finding_id: int) -> Download | None:
    return db.scalar(
        select(Download)
        .where(Download.finding_id == finding_id)
        .order_by(Download.id.desc())
        .limit(1)
    )


def _item(title: str, guid: str, link: str, when: datetime, extra: dict[str, object]) -> str:
    attributes = "".join(
        f'<newznab:attr name="{name}" value={quoteattr(str(value))}/>'
        for name, value in ({"category": 5000} | extra).items()
    )
    return (
        f'<item><title>{escape(title)}</title><guid isPermaLink="false">{guid}</guid>'
        f"<link>{escape(link)}</link><pubDate>{format_datetime(when)}</pubDate>"
        f'<enclosure url={quoteattr(link)} length="0" type="application/x-nzb"/>{attributes}</item>'
    )


def _matches(finding: Finding, query: dict[str, str]) -> bool:
    if tvdb := query.get("tvdbid"):
        if finding.group_key != f"tvdb-series:{tvdb}":
            return False
    elif text := query.get("q"):
        words = set(re.findall(r"\w+", (finding.group_title or "").casefold()))
        if not words or not words <= set(re.findall(r"\w+", text.casefold())):
            return False
    season, episode = query.get("season"), query.get("ep")
    return (not season or season.lstrip("0") == str(finding.season).lstrip("0")) and (
        not episode or episode.lstrip("0") == str(finding.episode).lstrip("0")
    )


@router.get("/newznab/api")
def indexer(request: Request, db: Db) -> Response:
    query = {name.lower(): value for name, value in request.query_params.items()}
    what = query.get("t")
    if what == "caps":
        return _xml(CAPS)
    application = _application(db, query.get("apikey", ""))
    if application is None:
        return _problem(100, "Incorrect API key, or this is turned off in Harvestarr")
    if what == "get":
        return _file(request, db, application, query.get("id", ""))
    if what not in ("search", "tvsearch"):
        return _problem(202, "No such function")
    offers = [row for row in _offers(request, db, application) if _matches(row[1], query)]
    link = str(request.url.replace(query=""))
    items = [
        _item(
            release_name(finding, offer.lines),
            offer.token,
            f"{link}?t=get&id={offer.token}&apikey={application.connect_key}",
            offer.created_at,
            {"season": finding.season, "episode": finding.episode}
            | (
                {"tvdbid": finding.group_key.removeprefix("tvdb-series:")}
                if (finding.group_key or "").startswith("tvdb-series:")
                else {}
            ),
        )
        for offer, finding in offers
    ]
    if not {"q", "tvdbid"} & query.keys():
        # Sonarr calls an indexer without any release broken. It can't take this for an episode.
        items.append(_item("Harvestarr is connected", "none", link, utcnow(), {}))
    start = query.get("offset", "")
    start = int(start) if start.isdecimal() else 0
    page = "".join(items[start : start + 100])
    return _xml(
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" '
        'xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/"><channel>'
        f'<title>Harvestarr</title><newznab:response offset="{start}" total="{len(items)}"/>'
        f"{page}</channel></rss>"
    )


def _file(request: Request, db: Session, application: Application, token: str) -> Response:
    """The smallest file that Sonarr takes for a Usenet download. It only names the offer."""
    if not any(offer.token == token for offer, _ in _offers(request, db, application)):
        return _problem(300, "It is no longer offered")
    return Response(
        '<?xml version="1.0" encoding="UTF-8"?><nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">'
        f'<file poster="Harvestarr" date="1" subject="{token}"><groups><group>none</group></groups>'
        f'<segments><segment bytes="1" number="1">{token}@harvestarr</segment></segments>'
        "</file></nzb>",
        media_type="application/x-nzb",
        headers={"Content-Disposition": f'attachment; filename="{token}.nzb"'},
    )


# The download client


def _no(text: str) -> JSONResponse:
    return JSONResponse({"status": False, "error": text})


@router.get("/sabnzbd/api")
def client(request: Request, db: Db) -> JSONResponse:
    query = request.query_params
    mode = query.get("mode")
    if mode == "version":
        return JSONResponse({"version": "4.5.1"})  # the one whose answers these are
    application = _application(db, query.get("apikey", ""))
    if application is None:
        return _no("API Key Incorrect")
    downloader = request.app.state.downloader
    if mode in ("queue", "history") and query.get("name") == "delete":
        for job in query.get("value", "").split(","):
            row = _job(db, application, job)
            if row is not None:
                downloader.let_go(row.id)
        return JSONResponse({"status": True})
    if mode == "queue":
        rows = _jobs(db, application, ("queued", "downloading"))
        slots = [_waiting(row, downloader.progress_of(row.id) or 0, i) for i, row in rows]
        return JSONResponse({"queue": {"paused": False, "slots": slots}})
    if mode == "history":
        rows = _jobs(db, application, ("ready", "failed", "cancelled", "interrupted", "unknown"))
        folder = _folder(request, application)
        return JSONResponse({"history": {"slots": [_ended(row, folder) for _, row in rows]}})
    if mode == "get_config":
        return JSONResponse({"config": _config(_folder(request, application))})
    return _no("Not implemented")


def _folder(request: Request, application: Application) -> str:
    return application.import_path or str(request.app.state.downloader.staging or "")


def _jobs(db: Session, application: Application, statuses: tuple[str, ...]) -> list:
    rows = db.scalars(
        select(Download)
        .join(Finding, Download.finding_id == Finding.id)
        .where(
            Finding.application_id == application.id,
            Download.handed == "open",
            Download.status.in_(statuses),
        )
        .order_by(Download.id)
    )
    return list(enumerate(rows))


def _job(db: Session, application: Application, job: str) -> Download | None:
    number = job.removeprefix(JOB)
    if not job.startswith(JOB) or not number.isdecimal():
        return None
    return db.scalar(
        select(Download)
        .join(Finding, Download.finding_id == Finding.id)
        .where(
            Download.id == int(number),
            Download.handed == "open",
            Finding.application_id == application.id,
        )
    )


def _waiting(row: Download, progress: float, index: int) -> dict:
    return {
        "nzo_id": f"{JOB}{row.id}",
        "filename": row.title,
        "cat": CATEGORY,
        "status": "Downloading" if row.status == "downloading" else "Queued",
        "mb": "100",  # nobody knows the size, but this shows the progress
        "mbleft": f"{100 * (1 - progress):.1f}",
        "timeleft": "0:00:00",
        "percentage": str(int(progress * 100)),
        "priority": "Normal",
        "index": index,
    }


def _ended(row: Download, folder: str) -> dict:
    ready = row.status == "ready"
    return {
        "nzo_id": f"{JOB}{row.id}",
        "name": row.title,
        "nzb_name": f"{row.title}.nzb",
        "category": CATEGORY,
        "status": "Completed" if ready else "Failed",
        "bytes": 0,
        "storage": join(folder, row.folder) if ready else "",
        "fail_message": "" if ready else row.message or f"It was {row.status} in Harvestarr",
        "download_time": 0,
    }


def _config(folder: str) -> dict:
    return {
        "misc": {
            "complete_dir": folder,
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


async def _body(request: Request) -> bytes | None:
    data = b""
    async for part in request.stream():
        data += part
        if len(data) > MAX_FILE:
            return None
    return data


@router.post("/sabnzbd/api")
async def add(request: Request) -> JSONResponse:
    query = request.query_params
    if query.get("mode") != "addfile":
        return _no("Not implemented")
    data = await _body(request)
    return await run_in_threadpool(_add, request, query.get("apikey", ""), data)


def _add(request: Request, key: str, data: bytes | None) -> JSONResponse:
    """Only our own files are taken. They are searched, not parsed."""
    state = request.app.state
    with state.sessions() as db:
        application = _application(db, key)
        if application is None:
            return _no("API Key Incorrect")
        found = re.search(rb"([0-9a-f]{32})@harvestarr", data or b"")
        if found is None:
            return _no("Harvestarr only takes what it offered itself")
        token = found[1].decode()
        offer = next((o for o, _ in _offers(request, db, application) if o.token == token), None)
        if offer is None:
            return _no("It is no longer offered")
        attempts = next_attempt(_last(db, offer.finding_id))
    try:
        row = state.downloader.start(
            offer.finding_id,
            offer.stream_id,
            Video(offer.url, offer.video_title),
            automatic=True,
            attempts=attempts,
            handed=True,
        )
    except RefusedError as error:
        return _no(str(error))
    return JSONResponse({"status": True, "nzo_ids": [f"{JOB}{row.id}"]})
