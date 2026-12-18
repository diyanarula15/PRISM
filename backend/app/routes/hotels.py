"""Hotel details, hotel photos and the photo credits list (read-only). Registered in app/main.py under /api."""

from fastapi import APIRouter, Header, Query, Response
from fastapi.responses import JSONResponse

from app.services.hotel_info import hotel_detail, hotel_image_path
from app.services.photos import cached_image_bytes, credit_rows

router = APIRouter()


@router.get("/hotels/{hotel_id}")
def get_hotel(hotel_id: str):
    detail = hotel_detail(hotel_id)
    if detail is None:
        return JSONResponse(
            status_code=404,
            content={"error": "HOTEL_NOT_FOUND", "message": f"No hotel with id {hotel_id}."},
        )
    return detail


@router.get("/hotels/{hotel_id}/image")
def get_hotel_image(
    hotel_id: str,
    w: int | None = Query(default=None, ge=80, le=640),
    if_none_match: str | None = Header(default=None),
):
    path = hotel_image_path(hotel_id)
    if path is None:
        return JSONResponse(
            status_code=404,
            content={"error": "IMAGE_NOT_FOUND", "message": "No photo for this hotel."},
        )
    data, etag = cached_image_bytes(path, width=w)
    headers = {
        "Cache-Control": "public, max-age=86400",
        "ETag": etag,
    }
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type="image/jpeg", headers=headers)


@router.get("/photo-credits")
def get_photo_credits():
    """Every photo the app can show, with its source, author and license (images/ATTRIBUTIONS.md)."""
    return {"credits": list(credit_rows())}
