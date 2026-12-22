from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from ..database.models import Download
from .deps import ApiModel, Db

router = APIRouter(prefix="/download", tags=["downloads"])


class DownloadOut(ApiModel):
    id: int
    application_name: str
    title: str
    video_title: str
    url: str
    status: str
    progress: float | None = None  # from 0 to 1, while downloading
    message: str | None
    automatic: bool
    kept: bool
    created_at: datetime
    finished_at: datetime | None


def to_out(row: Download, progress: float | None = None) -> DownloadOut:
    out = DownloadOut.model_validate(row)
    out.progress = progress if row.status == "downloading" else None
    return out


@router.get("")
def list_downloads(request: Request, db: Db) -> list[DownloadOut]:
    downloader = request.app.state.downloader
    rows = db.scalars(select(Download).order_by(Download.id.desc()).limit(1000))
    return [to_out(row, downloader.progress_of(row.id)) for row in rows]


@router.post("/{download_id}/cancel", status_code=204)
def cancel(download_id: int, request: Request) -> None:
    if not request.app.state.downloader.cancel(download_id):
        raise HTTPException(409, "It is too late to cancel this")


@router.delete("/{download_id}", status_code=204)
def remove(download_id: int, request: Request) -> None:
    """Forget a finished download, and delete its video if Harvestarr still has it."""
    if not request.app.state.downloader.remove(download_id):
        raise HTTPException(409, "It has not finished, or no longer exists")
