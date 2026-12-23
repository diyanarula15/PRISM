"""Attraction details and photos (read-only). Registered in app/main.py under /api."""
from fastapi import APIRouter, Header, Query, Response
from fastapi.responses import JSONResponse

from app.services.attraction_info import attraction_detail, attraction_image_path
from app.services.photos import cached_image_bytes

router = APIRouter()


def _not_found(attraction_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={"error": "ATTRACTION_NOT_FOUND", "message": f"No attraction with id {attraction_id}."},
    )


@router.get("/attractions/{attraction_id}")
def get_attraction(attraction_id: str):
    detail = attraction_detail(attraction_id)
    if detail is None:
        return _not_found(attraction_id)
    return detail


@router.get("/attractions/{attraction_id}/image")
def get_attraction_image(
    attraction_id: str,
    w: int | None = Query(default=None, ge=80, le=720),
    if_none_match: str | None = Header(default=None),
):
    path = attraction_image_path(attraction_id)
    if path is None:
        return JSONResponse(status_code=404, content={"error": "IMAGE_NOT_FOUND", "message": "No photo for this attraction."})
    data, etag = cached_image_bytes(path, width=w)
    headers = {"Cache-Control": "public, max-age=86400", "ETag": etag}
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type="image/jpeg", headers=headers)
