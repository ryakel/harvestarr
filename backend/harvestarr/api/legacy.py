"""Take over the settings in Stream Harvestarr's config.yml.

A preview does everything an import does, and then undoes it. Importing the same file twice adds
nothing the second time.
"""

import difflib
import urllib.parse
from pathlib import Path
from typing import Annotated

import yaml
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.settings import EDITABLE, Settings
from ..database.models import Application, MediaGroup, Stream, StreamOptions, StreamService
from ..streaming.config import full_url
from . import cookies, general
from .applications import ApplicationIn, new_application
from .deps import ApiModel, Config, Db, not_in_demo
from .general import DOMAIN, GeneralIn
from .stream_settings import OptionsBody, ServiceIn, store_service
from .streams import StreamIn, store_stream

router = APIRouter(prefix="/stream/import", tags=["streams"])

# Which keys of a series or service belong to which settings group.
KEYS = {
    "login": ("username", "password"),
    "cookies": ("cookies_file",),
    "format": ("format",),
    "order": ("playlistreverse",),
    "offset": ("offset",),
    "subtitles": ("subtitles",),
    "matching": ("regex",),
    "parts": ("strict_parts",),
    "search": ("channel_search",),
}
KNOWN = {"title", "url", "service"} | {key for keys in KEYS.values() for key in keys}
SECTIONS = {"streamharvestarr", "sonarrytdl", "sonarr", "ytdl", "services", "series"}
OPTIONS = {
    "sleep_requests": "seconds between requests",
    "download_delay": "extra seconds between downloads",
    "rate_limit_sleep": "seconds to pause when limited",
    "exponential_backoff": "pause longer each time",
    "backoff_multiplier": "pause multiplier",
    "backoff_max": "longest pause",
}
GENERAL = {
    "scan_interval_minutes": "Scan interval",
    "log_level": "Log level",
    "stream_domains": "Allowed sites",
}


class ImportIn(ApiModel):
    content: Annotated[str, Field(max_length=1_000_000, repr=False)]
    # Whether the streams download by themselves, as they did before.
    automatic: bool = False


class ImportOut(ApiModel):
    changes: list[str] = []
    unchanged: list[str] = []
    skipped: list[str] = []
    notes: list[str] = []
    # Whether series are left that can only be added after Sonarr has been scanned.
    again: bool = False


class SkipError(Exception):
    """This entry can't be taken over. The message says why."""


def _read(text: str) -> dict:
    try:
        # As the original did. It makes only text, lists and mappings.
        found = yaml.load(text, Loader=yaml.BaseLoader)  # noqa: S506
    except (yaml.YAMLError, RecursionError) as error:
        mark = getattr(error, "problem_mark", None)
        where = f". See line {mark.line + 1}" if mark else ""
        raise HTTPException(400, f"This is not valid YAML{where}") from error
    if not isinstance(found, dict) or not {"streamharvestarr", "sonarrytdl", "series"} & set(found):
        raise HTTPException(400, "This is not a config.yml of Stream Harvestarr")
    return found


def _section(config: dict, name: str) -> dict:
    found = config.get(name)
    return found if isinstance(found, dict) else {}


def _entries(config: dict, name: str) -> list[dict]:
    found = config.get(name)
    return [row for row in found if isinstance(row, dict)] if isinstance(found, list) else []


def _yes(value: object) -> bool:
    return value in ("true", "True")


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _https(url: str) -> str:
    return "https://" + url[7:] if url.lower().startswith("http://") else url


def _problem(error: ValidationError) -> str:
    # Never the value itself, which could be a password.
    return "; ".join(
        f"{'.'.join(map(str, row['loc'])) or 'settings'}: {row['msg']}" for row in error.errors()
    )


def _title(text: object) -> str:
    quotes = str.maketrans("\u2018\u2019\u201c\u201d", "''\"\"")
    return text.translate(quotes).strip() if isinstance(text, str) else ""


def _minutes(offset: object) -> int:
    if not isinstance(offset, dict):
        raise SkipError("its offset can't be read")
    units = {"weeks": 10_080, "days": 1440, "hours": 60, "minutes": 1}
    try:
        return sum(int(offset.get(name, 0)) * size for name, size in units.items())
    except (TypeError, ValueError) as error:
        raise SkipError("its offset can't be read") from error


class Importer:
    def __init__(self, db: Session, config: Settings, environment: Settings, body: ImportIn):
        self.db, self.config, self.environment = db, config, environment
        self.file = _read(body.content)
        self.automatic = body.automatic
        self.report = ImportOut()
        self.services: dict[str, StreamService] = {}
        self.service_keys: dict[str, set[str]] = {}

    def run(self) -> None:
        # Older versions called this section sonarrytdl.
        main = _section(self.file, "sonarrytdl") or _section(self.file, "streamharvestarr")
        self._general(main)
        self._options(main, _section(self.file, "ytdl"))
        application = self._sonarr(_section(self.file, "sonarr"))
        for entry in _entries(self.file, "services"):
            self._attempt("shared settings", entry, self._service)
        if application:
            self._series(application)
        for name in self.file:
            if name not in SECTIONS:
                self.report.notes.append(
                    f"{name} is left out, because Stream Harvestarr doesn't use it either"
                )

    # Settings for everything

    def _general(self, main: dict) -> None:
        now = general.values(self.config)
        new = dict(now)
        if "scan_interval" in main:
            try:
                minutes = int(main["scan_interval"])
            except TypeError, ValueError:
                self.report.notes.append("scan_interval can't be read, so it stays as it is")
            else:
                new["scan_interval_minutes"] = min(max(minutes, 5), 43_200)
                if minutes < 5:
                    self.report.notes.append("Harvestarr scans at most every 5 minutes")
        if "debug" in main:
            new["log_level"] = "DEBUG" if _yes(main["debug"]) else "INFO"
        sites = [name for name in self._sites() if not self._allowed(name, now["stream_domains"])]
        new["stream_domains"] = now["stream_domains"] + sites
        for name in EDITABLE:
            if new[name] == now[name]:
                continue
            if name in self.environment.model_fields_set:
                self.report.notes.append(
                    f"{GENERAL[name]} stays as it is, because HARVESTARR_{name.upper()} sets it"
                )
                new[name] = now[name]
                continue
            before, after = (
                ", ".join(value) if isinstance(value, list) else value
                for value in (now[name], new[name])
            )
            self.report.changes.append(f"{GENERAL[name]}: {before} → {after}")
        if new != now:
            body = GeneralIn(**new)
            self.config = general.store_general(self.db, self.config, self.environment, body)

    @staticmethod
    def _allowed(name: str, domains: list[str]) -> bool:
        return any(name == domain or name.endswith(f".{domain}") for domain in domains)

    def _sites(self) -> list[str]:
        """The sites that the file's addresses are on."""
        urls = [
            row.get("url") for name in ("services", "series") for row in _entries(self.file, name)
        ]
        names = []
        for url in urls:
            try:
                name = urllib.parse.urlsplit(url).hostname if isinstance(url, str) else None
            except ValueError:
                continue
            name = (name or "").removeprefix("www.")
            if DOMAIN.fullmatch(name) and name not in names:
                names.append(name)
        return names

    def _options(self, main: dict, ytdl: dict) -> None:
        row = self.db.scalar(select(StreamOptions))
        now = OptionsBody.model_validate(row) if row else OptionsBody()
        wanted = {name: (label, main[name]) for name, label in OPTIONS.items() if name in main}
        if "default_format" in ytdl:
            wanted["default_format"] = "default format", ytdl["default_format"]
        if "merge_output_format" in ytdl:
            wanted["container"] = "container", ytdl["merge_output_format"]
        new = now
        for name, (label, value) in wanted.items():
            if name == "exponential_backoff":
                value = _yes(value)
            try:
                new = OptionsBody.model_validate(new.model_dump() | {name: value})
            except ValidationError as error:
                self.report.notes.append(
                    f"The {label} can't be used, so it stays as it is. {_problem(error)}"
                )
                continue
            if getattr(new, name) != getattr(now, name):
                self.report.changes.append(
                    f"Options, {label}: {getattr(now, name)} → {getattr(new, name)}"
                )
        if new != now:
            self.db.merge(StreamOptions(id=1, **new.model_dump()))
            self.db.flush()

    def _sonarr(self, sonarr: dict) -> Application | None:
        known = self.db.scalars(select(Application).where(Application.kind == "sonarr")).all()
        if "root_folder" in sonarr:
            self.report.notes.append("root_folder isn't needed: Sonarr places the files itself")
        body = None
        if sonarr:
            scheme = "https" if str(sonarr.get("ssl", "")).lower() == "true" else "http"
            base = (_text(sonarr.get("basedir")) or "").strip("/")
            url = f"{scheme}://{sonarr.get('host')}:{sonarr.get('port')}/{base}"
            try:
                body = ApplicationIn(
                    kind="sonarr", name="Sonarr", base_url=url, api_key=sonarr.get("apikey")
                )
            except ValidationError as error:
                self.report.notes.append(f"Sonarr's settings can't be used. {_problem(error)}")
        same = [app for app in known if body and app.base_url == body.base_url]
        if same or len(known) == 1:
            application = (same or known)[0]
            if body and not same:
                self.report.notes.append(
                    f"The file has Sonarr at {body.base_url}. The connected one at "
                    f"{application.base_url} is used instead"
                )
            return application
        if known:
            self.report.skipped.append(
                "All series: several Sonarrs are connected, and none has the address in the file"
            )
            return None
        if body is None or not body.api_key:
            self.report.skipped.append("All series: connect Sonarr first")
            return None
        if self.db.scalar(select(Application.id).where(Application.name == body.name)):
            body.name = "Sonarr (imported)"
        application = new_application(body)
        self.db.add(application)
        self.db.flush()
        self.report.changes.append(f"Connect Sonarr at {body.base_url}")
        return application

    # Series and services

    def _attempt(self, kind: str, entry: dict, action, *arguments) -> None:
        name = _title(entry.get("title")) or "Without a title"
        try:
            action(name, entry, *arguments)
        except SkipError as error:
            self.report.skipped.append(f"{name}: {error}")
        except ValidationError as error:
            self.report.skipped.append(f"{name}: {_problem(error)}")
        except HTTPException as error:
            if error.status_code == 409:
                self.report.unchanged.append(f"{name}: these {kind} are already here")
            else:
                self.report.skipped.append(f"{name}: {error.detail}")

    def _service(self, name: str, entry: dict) -> None:
        stored = self.db.scalar(select(StreamService).where(StreamService.title == name))
        self.service_keys[name] = set(entry)
        if stored:
            self.services[name] = stored
            self.report.unchanged.append(f"{name}: these shared settings are already here")
            return
        url = _https(_text(entry.get("url")) or "")
        body = ServiceIn(title=name, url=url or None, **self._values(name, entry))
        self.services[name] = store_service(self.db, self.config, StreamService(), body)
        self.report.changes.append(f"Add the shared settings {name}")

    def _series(self, application: Application) -> None:
        groups: dict[str, list[MediaGroup]] = {}
        for group in self.db.scalars(
            select(MediaGroup).where(
                MediaGroup.application_id == application.id, MediaGroup.kind == "series"
            )
        ):
            groups.setdefault(_title(group.title), []).append(group)
        entries = _entries(self.file, "series")
        if entries and not groups:
            self.report.again = True
            self.report.skipped.append(
                f"All {len(entries)} series: {application.name} hasn't been scanned yet. Import "
                "the file again after the first scan"
            )
            return
        for entry in entries:
            self._attempt("streams", entry, self._stream, application, groups)

    def _stream(self, name: str, entry: dict, application: Application, groups: dict) -> None:
        found = groups.get(name)
        if not found:
            near = difflib.get_close_matches(name, groups, 1, 0.8)
            hint = f'. Is it "{near[0]}"?' if near else ""
            raise SkipError(f"{application.name} has no series with exactly this title{hint}")
        service, inherit = None, []
        if "service" in entry:
            title = _title(entry["service"])
            service = self.services.get(title)
            if service is None:
                raise SkipError(f'the shared settings "{title}" are missing')
            inherit = [
                group
                for group, keys in KEYS.items()
                if not set(keys) & set(entry) and set(keys) & self.service_keys[title]
            ]
        url = _https(_text(entry.get("url")) or "")
        values = self._values(name, entry)
        for group in found:
            body = StreamIn(
                application_id=application.id,
                series_key=group.key,
                service_id=service.id if service else None,
                inherit=inherit,
                url=url,
                automatic=self.automatic,
                **values,
            )
            store_stream(self.db, self.config, Stream(), body, None)
            address = full_url(url, service.url if service else None)
            self.report.changes.append(f"Add a stream for {group.title}: {address}")

    def _values(self, name: str, entry: dict) -> dict:
        notes = self.report.notes
        if unknown := sorted(set(entry) - KNOWN):
            notes.append(f"{name}: {', '.join(unknown)} means nothing, so it is left out")
        values: dict = {
            "channel_search": _yes(entry.get("channel_search")),
            "strict_parts": _yes(entry.get("strict_parts")),
            "oldest_first": entry.get("playlistreverse") not in ("false", "False"),
            "format": _text(entry.get("format")),
        }
        if cookies_file := _text(entry.get("cookies_file")):
            values["cookies_file"] = Path(cookies_file).name
            if not (cookies.folder(self.config) / values["cookies_file"]).is_file():
                notes.append(f"{name}: add {values['cookies_file']} under Cookies Files")
        username, password = entry.get("username"), entry.get("password")
        if username and password:
            values |= {"username": username, "password": password}
        elif username or password:
            notes.append(f"{name}: a login needs a username and a password, so it is left out")
        if "offset" in entry:
            values["offset_minutes"] = max(0, minutes := _minutes(entry["offset"]))
            if minutes < 0:
                notes.append(f"{name}: a negative offset has no effect, so it is left out")
        subtitles = entry.get("subtitles")
        if isinstance(subtitles, dict):
            languages = subtitles.get("languages", ["en"])
            values["subtitles"] = [languages] if isinstance(languages, str) else languages
            values["auto_subtitles"] = _yes(subtitles.get("autogenerated"))
        elif _yes(subtitles):
            values["subtitles"] = ["en"]
        regex = entry.get("regex")
        if isinstance(regex, dict):
            for side in ("sonarr", "site"):
                if isinstance(rule := regex.get(side), dict):
                    values[f"{side}_match"] = rule.get("match")
                    values[f"{side}_replace"] = rule.get("replace", "")
            values["require"] = regex.get("require")
        return values


@router.post("/preview", dependencies=[Depends(not_in_demo)])
def preview(body: ImportIn, request: Request, db: Db, config: Config) -> ImportOut:
    with request.app.state.searcher.lock:
        importer = Importer(db, config, request.app.state.environment, body)
        try:
            importer.run()
        finally:
            db.rollback()
    return importer.report


@router.post("", dependencies=[Depends(not_in_demo)])
def run(body: ImportIn, request: Request, db: Db, config: Config) -> ImportOut:
    state = request.app.state
    with state.searcher.lock:
        importer = Importer(db, config, state.environment, body)
        importer.run()
        db.commit()
        general.apply(request.app)
    sonarrs = db.scalars(select(Application).where(Application.kind == "sonarr")).all()
    state.scheduler.request([app.id for app in sonarrs if app.enabled and not app.last_success_at])
    if body.automatic:
        for app in sonarrs:
            state.automatic.request(app.id)
    return importer.report
