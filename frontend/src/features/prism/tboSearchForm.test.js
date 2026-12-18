import { describe, expect, it } from 'vitest';
import { TBO_SEARCH_DEFAULTS, buildTboSearchParams, validateTboSearch } from './tboSearchForm.js';

const form = (overrides = {}) => ({
  ...TBO_SEARCH_DEFAULTS,
  checkIn: '2027-01-12',
  checkOut: '2027-01-14',
  ...overrides,
});

describe('TBO search form', () => {
  it('builds the TBO /Search body with HotelCodes, ChildrenAges and the request defaults', () => {
    const body = buildTboSearchParams(form({ hotelCodes: '1000777, 1022623', cityCode: '115936' }));
    expect(body).toEqual({
      CheckIn: '2027-01-12',
      CheckOut: '2027-01-14',
      GuestNationality: 'IN',
      PaxRooms: [{ Adults: 2, Children: 0, ChildrenAges: [] }],
      ResponseTime: 23,
      IsDetailedResponse: true,
      Filters: { Refundable: false, NoOfRooms: 0, MealType: 'All' },
      HotelCodes: '1000777,1022623',
    });
    expect(body).not.toHaveProperty('CityCode');
  });

  it('sends a City code only when no hotel codes are given (the backend resolves it)', () => {
    const body = buildTboSearchParams(form({ cityCode: ' 115936 ' }));
    expect(body.CityCode).toBe('115936');
    expect(body).not.toHaveProperty('HotelCodes');
  });

  it('accepts hotel codes without a City code and rejects a form with neither', () => {
    expect(validateTboSearch(form({ hotelCodes: '1000777' }))).toEqual([]);
    expect(validateTboSearch(form({ cityCode: '115936' }))).toEqual([]);
    expect(validateTboSearch(form()).join(' ')).toMatch(/hotel codes, or a City code/);
  });

  it('caps a search at 100 hotel codes', () => {
    const codes = Array.from({ length: 101 }, (_, i) => String(1000000 + i)).join(',');
    expect(validateTboSearch(form({ hotelCodes: codes })).join(' ')).toMatch(/at most 100/);
  });
});
