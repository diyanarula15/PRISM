// TBO hotel_search parameters, shaped as TBO's `/Search` body. The backend
// (`normalize_tbo_hotel_search_params` in prism_connectivity.py) resolves a City code with no hotel
// codes to the first 100 hotels of that city's cached TBOHotelCodeList response, drops CityCode, and
// fills any default this form leaves out. `PaxRooms[0].Adults` is also read by
// `_enrich_tbo_hotel_results_from_static_cache`.
export const TBO_SEARCH_DEFAULTS = {
  cityCode: '',
  checkIn: '',
  checkOut: '',
  nationality: 'IN',
  hotelCodes: '',
  adults: '2',
};
const TBO_NATIONALITY_RE = /^[A-Za-z]{2}$/;
const TBO_HOTEL_CODE_RE = /^[A-Za-z0-9_-]+$/;
export const TBO_MAX_HOTEL_CODES = 100;
export const TBO_SEARCH_BODY_DEFAULTS = {
  ResponseTime: 23,
  IsDetailedResponse: true,
  Filters: { Refundable: false, NoOfRooms: 0, MealType: 'All' },
};

export function parseTboHotelCodes(raw) {
  return String(raw || '').split(',').map((s) => s.trim()).filter(Boolean);
}

export function validateTboSearch(form) {
  const errors = [];
  const codes = parseTboHotelCodes(form.hotelCodes);
  if (!form.cityCode.trim() && !codes.length) {
    errors.push('Enter hotel codes, or a City code whose hotel list (hotel_static) is cached.');
  }
  if (!form.checkIn) errors.push('Check-in date is required.');
  if (!form.checkOut) errors.push('Check-out date is required.');
  if (form.checkIn && form.checkOut && form.checkOut <= form.checkIn) {
    errors.push('Check-out must be after check-in.');
  }
  if (!TBO_NATIONALITY_RE.test(form.nationality.trim())) {
    errors.push('Guest nationality must be a 2-letter country code.');
  }
  const adults = Number(form.adults);
  if (!Number.isInteger(adults) || adults < 1 || adults > 9) {
    errors.push('Adults per room must be a whole number from 1 to 9.');
  }
  if (codes.some((code) => !TBO_HOTEL_CODE_RE.test(code))) {
    errors.push('Hotel codes must be comma-separated letters, digits, "-" or "_".');
  }
  if (codes.length > TBO_MAX_HOTEL_CODES) {
    errors.push(`TBO Search takes at most ${TBO_MAX_HOTEL_CODES} hotel codes per call.`);
  }
  return errors;
}

export function buildTboSearchParams(form) {
  const params = {
    CheckIn: form.checkIn,
    CheckOut: form.checkOut,
    GuestNationality: form.nationality.trim().toUpperCase(),
    PaxRooms: [{ Adults: Number(form.adults), Children: 0, ChildrenAges: [] }],
    ...TBO_SEARCH_BODY_DEFAULTS,
  };
  const codes = parseTboHotelCodes(form.hotelCodes);
  if (codes.length) params.HotelCodes = codes.join(',');
  else params.CityCode = form.cityCode.trim();
  return params;
}
