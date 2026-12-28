"""
Offline tests for Republic Services holiday-shifted pickups.

publicPickup advances nextServiceDays on the original unshifted date. Holiday
adjustments (One Day Delay / Service Moved / Not Running) still need that
unshifted date in the projected schedule, including on the day between the
original pickup and the shifted collection.

Network calls and date.today() are mocked.

Not auto-discovered by pytest (see pytest.ini python_files). Run it explicitly:

    pytest tests/test_republicservices_com.py
"""

import os
import sys
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

sys.path.append(
    os.path.abspath(
        os.path.join(
            os.path.dirname(__file__),
            "..",
            "custom_components",
            "waste_collection_schedule",
        )
    )
)

from waste_collection_schedule.source import republicservices_com

ADDRESS = {
    "data": [
        {
            "addressHash": "abc123",
            "longitude": -84.5588,
            "latitude": 38.2098,
        }
    ]
}

CHRISTMAS_DELAY = {
    "serviceImpacted": True,
    "LOB": "RESIDENTIAL",
    "date": "2026-12-25T00:00:00",
    "name": "Christmas Day",
    "holidaySchedule": "One Day Delay",
    "altPickUpDate": None,
}

NEW_YEAR_DELAY = {
    "serviceImpacted": True,
    "LOB": "RESIDENTIAL",
    "date": "2027-01-01T00:00:00",
    "name": "New Year's Day",
    "holidaySchedule": "One Day Delay",
    "altPickUpDate": None,
}


def _pickup_payload(
    next_days,
    *,
    period_length=1,
    period_unit="W",
    waste_type="Solid Waste",
    product="SOLID WASTE",
    service="RESIDENTIAL",
):
    return {
        "data": {
            "isColaAccount": False,
            "residential": [
                {
                    "numberOfPickupsPeriodLength": period_length,
                    "numberOfPickupsPeriodUnit": period_unit,
                    "containerCategory": service,
                    "nextServiceDays": next_days,
                    "wasteTypeDescription": waste_type,
                    "productDescription": product,
                }
            ],
        }
    }


def _response(payload):
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status = MagicMock()
    return response


def _fetch(today, pickup_payload, holidays, method=2):
    def get(url, **kwargs):
        if "addresses" in url:
            return _response(ADDRESS)
        if "publicPickup" in url:
            return _response(pickup_payload)
        raise AssertionError(f"unexpected GET {url}")

    def post(url, **kwargs):
        if "holidaySchedules" in url:
            return _response({"data": holidays})
        raise AssertionError(f"unexpected POST {url}")

    session = MagicMock()
    session.get.side_effect = get
    session.post.side_effect = post

    class FrozenDate(date):
        @classmethod
        def today(cls):
            return today

    with (
        patch.object(republicservices_com.requests, "Session", return_value=session),
        patch.object(republicservices_com, "date", FrozenDate),
    ):
        entries = republicservices_com.Source("123 Test St", method=method).fetch()
    return sorted((entry.date, entry.type) for entry in entries)


def _dates(entries):
    return [item[0] for item in entries]


CHRISTMAS_WEEK_HOLIDAYS = [CHRISTMAS_DELAY, NEW_YEAR_DELAY]


def test_holiday_shift_visible_before_original_pickup_day():
    entries = _fetch(
        date(2026, 12, 24),
        _pickup_payload(["2026-12-25"]),
        CHRISTMAS_WEEK_HOLIDAYS,
    )
    dates = _dates(entries)
    assert dates[0] == date(2026, 12, 26)
    assert date(2026, 12, 25) not in dates
    assert date(2027, 1, 2) in dates
    assert date(2027, 1, 8) in dates


def test_holiday_shifted_pickup_kept_after_api_advances_past_unshifted_date():
    # Friday 2026-12-25: publicPickup has already moved nextServiceDays to the
    # next unshifted Friday, but the delayed collection is still Saturday.
    entries = _fetch(
        date(2026, 12, 25),
        _pickup_payload(["2027-01-01"]),
        CHRISTMAS_WEEK_HOLIDAYS,
    )
    dates = _dates(entries)
    assert dates[0] == date(2026, 12, 26)
    assert date(2026, 12, 25) not in dates
    assert date(2027, 1, 1) not in dates
    assert date(2027, 1, 2) in dates


def test_holiday_shifted_pickup_kept_on_shifted_day():
    entries = _fetch(
        date(2026, 12, 26),
        _pickup_payload(["2027-01-01"]),
        CHRISTMAS_WEEK_HOLIDAYS,
    )
    dates = _dates(entries)
    assert dates[0] == date(2026, 12, 26)
    assert date(2026, 12, 25) not in dates


def test_past_shifted_and_unshifted_dates_are_not_emitted():
    entries = _fetch(
        date(2026, 12, 27),
        _pickup_payload(["2027-01-01"]),
        CHRISTMAS_WEEK_HOLIDAYS,
    )
    dates = _dates(entries)
    assert date(2026, 12, 25) not in dates
    assert date(2026, 12, 26) not in dates
    assert dates[0] == date(2027, 1, 2)


def test_past_unshifted_weekly_date_is_not_emitted_without_holiday():
    entries = _fetch(
        date(2026, 12, 26),
        _pickup_payload(["2027-01-01"]),
        [],
    )
    dates = _dates(entries)
    assert date(2026, 12, 18) not in dates
    assert date(2026, 12, 25) not in dates
    assert dates[0] == date(2027, 1, 1)


def test_unshifted_pickup_still_returned_on_collection_day():
    entries = _fetch(
        date(2026, 12, 25),
        _pickup_payload(["2026-12-25"]),
        [],
    )
    dates = _dates(entries)
    assert dates[0] == date(2026, 12, 25)
    assert date(2026, 12, 18) not in dates


def test_biweekly_holiday_shift_after_api_advances():
    entries = _fetch(
        date(2026, 12, 25),
        _pickup_payload(["2027-01-08"], period_length=2),
        [CHRISTMAS_DELAY],
    )
    dates = _dates(entries)
    assert dates[0] == date(2026, 12, 26)
    assert date(2026, 12, 25) not in dates
    assert date(2026, 12, 11) not in dates
    assert date(2027, 1, 8) in dates


def test_not_running_holiday_cancels_seeded_prior_pickup():
    holiday = {
        **CHRISTMAS_DELAY,
        "holidaySchedule": "Not Running",
    }
    entries = _fetch(
        date(2026, 12, 25),
        _pickup_payload(["2027-01-01"]),
        [holiday],
    )
    dates = _dates(entries)
    assert date(2026, 12, 25) not in dates
    assert date(2026, 12, 26) not in dates
    assert dates[0] == date(2027, 1, 1)


def test_service_moved_keeps_alternate_date_after_api_advances():
    holiday = {
        **CHRISTMAS_DELAY,
        "holidaySchedule": "Service Moved",
        "altPickUpDate": "2026-12-28T00:00:00",
    }
    entries = _fetch(
        date(2026, 12, 26),
        _pickup_payload(["2027-01-01"]),
        [holiday],
    )
    dates = _dates(entries)
    assert dates[0] == date(2026, 12, 28)
    assert date(2026, 12, 25) not in dates
    assert date(2026, 12, 26) not in dates


def test_non_weekly_holiday_shift_when_original_date_still_listed():
    entries = _fetch(
        date(2026, 12, 25),
        _pickup_payload(["2026-12-25", "2027-01-01"], period_unit=""),
        [CHRISTMAS_DELAY],
    )
    dates = _dates(entries)
    assert date(2026, 12, 26) in dates
    assert date(2026, 12, 25) not in dates
    assert date(2027, 1, 1) in dates


def test_non_weekly_past_unshifted_date_is_not_emitted():
    entries = _fetch(
        date(2026, 12, 26),
        _pickup_payload(["2026-12-25", "2027-01-01"], period_unit=""),
        [],
    )
    dates = _dates(entries)
    assert date(2026, 12, 25) not in dates
    assert dates[0] == date(2027, 1, 1)


def test_multiple_next_service_days_do_not_duplicate_after_prior_seed():
    payload = _pickup_payload(["2026-12-28", "2026-12-31"])
    entries = _fetch(date(2026, 12, 25), payload, [])
    dates = _dates(entries)
    assert dates.count(date(2026, 12, 28)) == 1
    assert dates.count(date(2026, 12, 31)) == 1
    assert date(2026, 12, 21) not in dates
    assert date(2026, 12, 24) not in dates


@pytest.mark.parametrize("period_unit", ["W", "week"])
def test_weekly_period_unit_aliases_seed_prior_interval(period_unit):
    entries = _fetch(
        date(2026, 12, 25),
        _pickup_payload(["2027-01-01"], period_unit=period_unit),
        [CHRISTMAS_DELAY],
    )
    assert _dates(entries)[0] == date(2026, 12, 26)
