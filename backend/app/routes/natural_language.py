"""Parse only. These endpoints never invoke planning or mutate SQLite."""
from datetime import date, datetime
import re
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Body
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictStr, ValidationError, field_validator

from app.catalog.load import load_catalog
from app.nlp.parser import parse_trip_request
from app.nlp.prism_parser import parse_prism_request

router = APIRouter()


class ParseRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    text: StrictStr = Field(min_length=1, max_length=2000)
    reference_date: date | None = None
    timezone: StrictStr = Field(default='Asia/Kolkata', max_length=100)
    current_form: dict[str, Any] | None = None
    mode: Literal['review', 'live_fill'] = 'review'

    @field_validator('reference_date', mode='before')
    @classmethod
    def iso_reference(cls, value):
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value)):
            raise ValueError('reference_date must be an ISO calendar date')
        return value


class PrismParseRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    text: StrictStr = Field(min_length=1, max_length=2000)
    reference_date: date | None = None
    timezone: StrictStr = Field(default='Asia/Kolkata', max_length=100)
    current_form: dict[str, Any] | None = None
    available_destinations: list[StrictStr] | None = Field(default=None, max_length=20)
    supported_date_range: dict[str, Any] | None = None

    @field_validator('reference_date', mode='before')
    @classmethod
    def iso_reference(cls, value):
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value)):
            raise ValueError('reference_date must be an ISO calendar date')
        return value


@router.post('/parse-trip-request')
def parse_request(body=Body(None)):
    try:
        request = ParseRequest.model_validate(body)
        if not request.text.strip():
            raise ValueError('empty text')
        zone = ZoneInfo(request.timezone)
    except (ValidationError, ValueError, ZoneInfoNotFoundError):
        return JSONResponse(
            status_code=422,
            content={
                'error': 'INVALID_NATURAL_LANGUAGE_REQUEST',
                'message': 'Send 1 to 2000 characters of trip text, an optional ISO reference_date, and a valid timezone.',
            },
        )
    reference = request.reference_date or datetime.now(zone).date()
    result = parse_trip_request(
        request.text,
        load_catalog(),
        reference,
        current_form=request.current_form,
        mode=request.mode,
    )
    return {**result, 'timezone': request.timezone}


@router.post('/prism/parse-request')
def parse_prism(body=Body(None)):
    try:
        request = PrismParseRequest.model_validate(body)
        if not request.text.strip():
            raise ValueError('empty text')
        zone = ZoneInfo(request.timezone)
    except (ValidationError, ValueError, ZoneInfoNotFoundError):
        return JSONResponse(
            status_code=422,
            content={
                'error': 'INVALID_PRISM_NL_REQUEST',
                'message': 'Send 1 to 2000 characters of trip text, an optional ISO reference_date, and a valid timezone.',
            },
        )
    reference = request.reference_date or datetime.now(zone).date()
    result = parse_prism_request(
        request.text,
        reference_date=reference,
        current_form=request.current_form,
        available_destinations=request.available_destinations,
        supported_date_range=request.supported_date_range,
    )
    return {**result, 'timezone': request.timezone}
