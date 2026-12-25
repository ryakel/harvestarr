"""Database schema."""

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, UniqueConstraint, false, true
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


class UtcDateTime(TypeDecorator):
    """SQLite drops time zones; store UTC and hand back aware datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime refused")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return None if value is None else value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UtcDateTime, dict: JSON, list: JSON}


class Application(Base):
    """A connected Sonarr or Radarr instance."""

    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(100), unique=True)
    base_url: Mapped[str]
    # Where a browser finds it, if that differs.
    external_url: Mapped[str | None]
    api_key: Mapped[str]
    enabled: Mapped[bool] = mapped_column(default=True)
    version: Mapped[str | None]
    last_success_at: Mapped[datetime | None]
    last_error: Mapped[str | None]
    # Set when a scan was refused because a populated library came back empty.
    empty_library_held: Mapped[bool] = mapped_column(default=False)
    library_size: Mapped[int | None]  # at the last good scan
    # Whether a user may start searches in it from Harvestarr.
    allow_search: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Whether a user may have it import videos that Harvestarr downloaded.
    allow_import: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Whether a user may add things to it and remove them.
    allow_manage: Mapped[bool] = mapped_column(default=False, server_default=false())
    # What the user chose the last time they added something: profileId, folder and monitor.
    add_choices: Mapped[dict | None]
    # The staging folder as this application sees it, if that differs.
    import_path: Mapped[str | None]
    # What it uses to reach us as an indexer and a download client. Empty while that is off.
    connect_key: Mapped[str | None]


class GeneralOptions(Base):
    """Single row: process settings changed in the interface. Empty means the default."""

    __tablename__ = "general_options"

    id: Mapped[int] = mapped_column(primary_key=True)
    scan_interval_minutes: Mapped[int | None]
    log_level: Mapped[str | None] = mapped_column(String(16))
    staging_dir: Mapped[str | None]
    stream_domains: Mapped[str | None]


class Source(Base):
    """Somewhere to look for releases."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # prowlarr
    name: Mapped[str] = mapped_column(String(100), unique=True)
    base_url: Mapped[str]
    api_key: Mapped[str]
    enabled: Mapped[bool] = mapped_column(default=True)


class StreamSettings:
    """What a stream has of its own, or takes from its service. See streaming/config.py."""

    channel_search: Mapped[bool] = mapped_column(default=False)
    # Rewrites Sonarr's title, then the site's, before the two are compared.
    sonarr_match: Mapped[str | None]
    sonarr_replace: Mapped[str] = mapped_column(default="")
    site_match: Mapped[str | None]
    site_replace: Mapped[str] = mapped_column(default="")
    require: Mapped[str | None]
    strict_parts: Mapped[bool] = mapped_column(default=False)
    format: Mapped[str | None]
    subtitles: Mapped[list] = mapped_column(default=list)  # language codes
    auto_subtitles: Mapped[bool] = mapped_column(default=False)
    cookies_file: Mapped[str | None]  # a name in the cookies folder
    username: Mapped[str | None]
    password: Mapped[str | None]
    # Which of several matches comes first. Sites list the newest first.
    oldest_first: Mapped[bool] = mapped_column(default=True)
    # How long after the air date an automatic download may start.
    offset_minutes: Mapped[int] = mapped_column(default=0)


class StreamService(StreamSettings, Base):
    """Settings that several streams share."""

    __tablename__ = "stream_services"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(100), unique=True)
    url: Mapped[str | None]


ALL_MOVIES = "movies"  # stands in for the series of a stream that is for movies


class Stream(StreamSettings, Base):
    """Where the videos of a series are, and how to recognise its episodes there.

    A series can have several, such as a playlist for each season. The oldest goes first.
    In Radarr, a stream is for every movie it lacks, and series_key is ALL_MOVIES.
    """

    __tablename__ = "streams"
    __table_args__ = (Index("ix_streams_series", "application_id", "series_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"))
    series_key: Mapped[str]
    series_title: Mapped[str]
    service_id: Mapped[int | None] = mapped_column(ForeignKey("stream_services.id"))
    inherit: Mapped[list] = mapped_column(default=list)  # names of settings groups
    url: Mapped[str]  # with a service, it can be relative or empty
    enabled: Mapped[bool] = mapped_column(default=True)
    # Whether to download missing episodes without being asked.
    automatic: Mapped[bool] = mapped_column(default=False)
    # Overrides StreamOptions.prefer for this stream.
    prefer: Mapped[str | None] = mapped_column(String(8))
    checked_at: Mapped[datetime | None]
    last_error: Mapped[str | None]


class StreamOptions(Base):
    """Single row: how to treat all streaming sites."""

    __tablename__ = "stream_options"

    id: Mapped[int] = mapped_column(primary_key=True)
    default_format: Mapped[str] = mapped_column(
        default="bestvideo[width<=1920]+bestaudio/best[width<=1920]"
    )
    container: Mapped[str] = mapped_column(String(8), default="mkv")
    # Seconds between requests, and extra seconds between downloads.
    sleep_requests: Mapped[int] = mapped_column(default=0)
    download_delay: Mapped[int] = mapped_column(default=0)
    # Seconds to stay away when a site says to slow down, growing each time it says so again.
    rate_limit_sleep: Mapped[int] = mapped_column(default=900)
    exponential_backoff: Mapped[bool] = mapped_column(default=True)
    backoff_multiplier: Mapped[float] = mapped_column(default=2.0)
    backoff_max: Mapped[int] = mapped_column(default=3600)
    # Which goes first for an episode: "streams", or "indexers", which Sonarr looks after.
    prefer: Mapped[str] = mapped_column(String(8), default="streams", server_default="streams")
    # With indexers first, how many hours Sonarr gets before a stream is used automatically.
    head_start_hours: Mapped[int] = mapped_column(default=24, server_default="24")
    # Whether Harvestarr asks Sonarr to search by itself when it is the indexers' turn.
    auto_search: Mapped[bool] = mapped_column(default=False, server_default=false())


class Finding(Base):
    """One missing movie or episode. Rows are updated in place, never duplicated."""

    __tablename__ = "findings"
    __table_args__ = (
        UniqueConstraint("application_id", "key"),
        Index("ix_findings_kind_resolved", "kind", "resolved_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"))
    key: Mapped[str]
    kind: Mapped[str] = mapped_column(String(16))  # movie | episode
    group_key: Mapped[str | None] = mapped_column(index=True)  # collection or series
    group_title: Mapped[str | None]
    title: Mapped[str]
    sort_title: Mapped[str]
    year: Mapped[int | None]
    season: Mapped[int | None]
    episode: Mapped[int | None]
    release_date: Mapped[datetime | None]
    runtime: Mapped[int | None]  # in minutes
    page: Mapped[str | None]  # in the application's own interface
    reason: Mapped[str] = mapped_column(String(32))
    explanation: Mapped[str]
    monitored: Mapped[bool]
    availability: Mapped[str] = mapped_column(String(16))
    acquisition: Mapped[str] = mapped_column(String(16))
    identity_confirmed: Mapped[bool]
    evidence: Mapped[list]
    external_ids: Mapped[dict]
    upstream_id: Mapped[int | None]  # movie or episode id in the application, if it has one
    first_seen_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    resolved_at: Mapped[datetime | None]
    # Whether the user has been told of it. What was found before there were notifications counts.
    announced: Mapped[bool] = mapped_column(default=False, server_default=true())


class MediaGroup(Base):
    """Completeness of a movie collection or a series, from the last good scan."""

    __tablename__ = "media_groups"
    __table_args__ = (UniqueConstraint("application_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"))
    key: Mapped[str]
    kind: Mapped[str] = mapped_column(String(16))  # collection | series
    title: Mapped[str]
    sort_title: Mapped[str]
    monitored: Mapped[bool]
    total: Mapped[int]
    owned: Mapped[int]
    seasons: Mapped[list | None]  # that have episodes, for a series


class Exclusion(Base):
    """A user's decision to stop hearing about an item or a whole group, for good or for a while.

    Kept apart from findings so it outlives them: an item that disappears and
    comes back is still excluded.
    """

    __tablename__ = "exclusions"
    __table_args__ = (UniqueConstraint("application_id", "scope", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"))
    scope: Mapped[str] = mapped_column(String(16))  # item | group
    key: Mapped[str]
    title: Mapped[str]
    created_at: Mapped[datetime]
    until: Mapped[datetime | None]  # when a snooze ends; empty means for good


class ScanRun(Base):
    __tablename__ = "scan_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    trigger: Mapped[str] = mapped_column(String(16))  # scheduled | manual | import
    status: Mapped[str] = mapped_column(String(16))  # running | success | failed | interrupted
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    added: Mapped[int] = mapped_column(default=0)
    resolved: Mapped[int] = mapped_column(default=0)
    open_findings: Mapped[int] = mapped_column(default=0)
    message: Mapped[str | None]


class Action(Base):
    """Something asked of an application, and what came of it. Outlives the application."""

    __tablename__ = "actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int | None] = mapped_column(
        ForeignKey("applications.id", ondelete="SET NULL"), index=True
    )
    application_name: Mapped[str]
    finding_key: Mapped[str]
    title: Mapped[str]
    kind: Mapped[str] = mapped_column(String(16))
    # search | grab | import | add | remove | list | unblock
    status: Mapped[str] = mapped_column(String(16))  # sending | sent | refused | failed | unknown
    release_title: Mapped[str | None]  # for a grab or an import
    message: Mapped[str | None]
    requested_at: Mapped[datetime]
    # The search in the application, until we know how it ended.
    command_id: Mapped[int | None]
    grabbed: Mapped[int | None]  # how many releases that search sent to a download client
    # Whether Harvestarr did it by itself, for a stream set to automatic.
    automatic: Mapped[bool] = mapped_column(default=False, server_default=false())


class Offer(Base):
    """A video that an application may choose for an item, as if from an indexer."""

    __tablename__ = "offers"

    id: Mapped[int] = mapped_column(primary_key=True)
    finding_id: Mapped[int] = mapped_column(
        ForeignKey("findings.id", ondelete="CASCADE"), unique=True
    )
    stream_id: Mapped[int] = mapped_column(ForeignKey("streams.id", ondelete="CASCADE"))
    token: Mapped[str] = mapped_column(String(32), unique=True)
    url: Mapped[str]
    video_title: Mapped[str]
    lines: Mapped[int]  # of the picture, such as 1080
    created_at: Mapped[datetime]


class Download(Base):
    """A video on its way from the site to the application."""

    __tablename__ = "downloads"

    id: Mapped[int] = mapped_column(primary_key=True)
    finding_id: Mapped[int | None] = mapped_column(
        ForeignKey("findings.id", ondelete="SET NULL"), index=True
    )
    application_name: Mapped[str]
    title: Mapped[str]
    video_title: Mapped[str]
    url: Mapped[str]
    stream_id: Mapped[int | None] = mapped_column(ForeignKey("streams.id", ondelete="SET NULL"))
    automatic: Mapped[bool] = mapped_column(default=False)
    attempts: Mapped[int] = mapped_column(default=1)
    kept: Mapped[bool] = mapped_column(default=False)  # its video awaits the user's decision
    folder: Mapped[str]  # its own folder inside the staging folder
    # Whether the application chose it and imports it itself: "open" while it follows it, then
    # "closed".
    handed: Mapped[str | None] = mapped_column(String(8))
    # queued | downloading | importing, then imported | failed | cancelled | interrupted | unknown
    # If handed, it is ready instead of importing.
    status: Mapped[str] = mapped_column(String(16), index=True)
    message: Mapped[str | None]
    created_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]


class Notification(Base):
    """Somewhere to send messages, and which ones."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # discord | ntfy | pushover | webhook
    name: Mapped[str] = mapped_column(String(100), unique=True)
    url: Mapped[str]  # can hold a secret
    token: Mapped[str | None]
    user_key: Mapped[str | None]  # who Pushover sends it to, also a secret
    enabled: Mapped[bool] = mapped_column(default=True)
    on_missing: Mapped[bool] = mapped_column(default=True)
    on_import: Mapped[bool] = mapped_column(default=True)
    on_problem: Mapped[bool] = mapped_column(default=True)
    last_error: Mapped[str | None]


class LibraryItem(Base):
    """A movie or series that Radarr or Sonarr tracks, as of the last good scan."""

    __tablename__ = "library_items"
    __table_args__ = (UniqueConstraint("application_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"))
    key: Mapped[str]
    kind: Mapped[str] = mapped_column(String(16))  # movie | series
    upstream_id: Mapped[int]
    title: Mapped[str]
    sort_title: Mapped[str]
    year: Mapped[int | None]
    added_at: Mapped[datetime | None]
    monitored: Mapped[bool]
    # Episodes outside season 0, or 1 for a movie.
    total: Mapped[int]
    owned: Mapped[int]
    missing: Mapped[int]  # released, without a file
    page: Mapped[str | None]
    poster: Mapped[str | None]  # changes when the poster does; empty if there is none


class Seerr(Base):
    """Single row: where people ask for movies and series. Only ever read."""

    __tablename__ = "seerr"

    id: Mapped[int] = mapped_column(primary_key=True)
    base_url: Mapped[str]
    external_url: Mapped[str | None]
    api_key: Mapped[str]
    version: Mapped[str | None]
    last_success_at: Mapped[datetime | None]
    last_error: Mapped[str | None]


class MediaRequest(Base):
    """What someone asked for in Seerr, as of the last read. Declined ones are left out."""

    __tablename__ = "media_requests"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)  # Seerr's own
    kind: Mapped[str] = mapped_column(String(16))  # movie | tv
    status: Mapped[str] = mapped_column(String(16))  # pending | approved | failed | completed
    settled: Mapped[bool]  # whether Seerr itself expects nothing more
    tmdb_id: Mapped[int]
    tvdb_id: Mapped[int | None]
    seasons: Mapped[list]
    is_4k: Mapped[bool]
    requested_by: Mapped[str]
    requested_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    title: Mapped[str | None]  # looked up afterwards
    year: Mapped[int | None]


class AuthState(Base):
    """Single row: the login, the API key and the session signing secret."""

    __tablename__ = "auth_state"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str | None]
    password_hash: Mapped[str | None]
    api_key: Mapped[str]
    session_secret: Mapped[str]
