"""Unit tests for Module 3: Age Restrictions and Cancellations (BR-10, BR-11)."""

from datetime import date, datetime, timedelta
from decimal import Decimal
import pytest

from ticketing.booking_service import BookingService
from ticketing.hold_engine import HoldEngine
from ticketing.loyalty import LoyaltyLedger
from ticketing.models import (
    AgeRestrictionError,
    BookingStatus,
    HoldStatus,
    Screen,
    SeatRow,
    SeatStatus,
    SeatTier,
    Show,
    ShowCancelledError,
    ShowRating,
    ValidationError,
    Venue,
)


def setup_booking_env(rating: ShowRating = ShowRating.UA) -> tuple[HoldEngine, LoyaltyLedger, BookingService, datetime]:
    engine = HoldEngine()
    loyalty = LoyaltyLedger()
    service = BookingService(engine, loyalty)

    venue = Venue("V1", "PVR")
    venue.add_screen(
        Screen(
            "S1",
            "Audi 1",
            [SeatRow("A", SeatTier.RECLINER, 4), SeatRow("B", SeatTier.PRIME, 6)],
        )
    )
    engine.add_venue(venue)
    start = datetime(2026, 12, 19, 20, 0, 0)
    engine.add_show(
        Show(
            show_id="SH-1",
            title="Show Title",
            venue_id="V1",
            screen_id="S1",
            start_time=start,
            release_date=date(2026, 12, 11),
            rating=rating,
            base_prices={
                SeatTier.RECLINER: Decimal("400.00"),
                SeatTier.PRIME: Decimal("200.00"),
                SeatTier.CLASSIC: Decimal("100.00"),
            },
        )
    )
    return engine, loyalty, service, start


def test_br11_a_rated_rejects_underage_and_missing_ages() -> None:
    engine, _, service, start = setup_booking_env(rating=ShowRating.A)
    t0 = start - timedelta(hours=8)
    hold = engine.create_hold("SH-1", "U1", ["B1", "B2"], t0)

    with pytest.raises(AgeRestrictionError):
        service.confirm_booking(hold.hold_id, t0 + timedelta(minutes=1), holder_ages=None)

    with pytest.raises(AgeRestrictionError):
        service.confirm_booking(hold.hold_id, t0 + timedelta(minutes=1), holder_ages=[25, 17])

    # Hold stays active and succeeds once valid 18+ ages supplied.
    booking = service.confirm_booking(hold.hold_id, t0 + timedelta(minutes=2), holder_ages=[18, 25])
    assert booking.status == BookingStatus.CONFIRMED


def test_br10_user_cancellation_more_than_4h_reverses_points_and_releases_seats() -> None:
    engine, loyalty, service, start = setup_booking_env()
    t0 = start - timedelta(hours=8)
    hold = engine.create_hold("SH-1", "U1", ["B1", "B2"], t0)
    booking = service.confirm_booking(hold.hold_id, t0 + timedelta(minutes=1))
    # Net = 400.00, earned = 40 pts
    assert loyalty.get_balance("U1") == 40

    # Cancel 5 hours before show (> 4h -> 75% of 400 = 300)
    summary = service.cancel_booking(booking.booking_id, start - timedelta(hours=5))
    assert summary.refund_pct == Decimal("0.75")
    assert summary.refund_amount == Decimal("300.00")
    assert summary.points_reversed == 40
    assert loyalty.get_balance("U1") == 0

    statuses = engine.seat_status_map("SH-1", start - timedelta(hours=5))
    assert statuses["B1"] == SeatStatus.AVAILABLE
    assert statuses["B2"] == SeatStatus.AVAILABLE


def test_br10_edge_case_cancellation_at_exact_4_hours_gives_50_pct() -> None:
    engine, _, service, start = setup_booking_env()
    t0 = start - timedelta(hours=8)
    hold = engine.create_hold("SH-1", "U1", ["B1", "B2"], t0)
    booking = service.confirm_booking(hold.hold_id, t0 + timedelta(minutes=1))

    # Exactly 4h00m00s before start -> 50% refund (NOT 75%)
    summary = service.cancel_booking(booking.booking_id, start - timedelta(hours=4))
    assert summary.refund_pct == Decimal("0.50")
    assert summary.refund_amount == Decimal("200.00")


def test_br10_cancellation_2h_exact_and_under_2h() -> None:
    engine, _, service, start = setup_booking_env()
    t0 = start - timedelta(hours=8)
    h1 = engine.create_hold("SH-1", "U1", ["B1", "B2"], t0)
    b1 = service.confirm_booking(h1.hold_id, t0 + timedelta(minutes=1))
    h2 = engine.create_hold("SH-1", "U2", ["B3", "B4"], t0)
    b2 = service.confirm_booking(h2.hold_id, t0 + timedelta(minutes=1))

    # Exactly 2 hours -> 50%
    s1 = service.cancel_booking(b1.booking_id, start - timedelta(hours=2))
    assert s1.refund_pct == Decimal("0.50")

    # 1h 59m 59s -> 0%
    s2 = service.cancel_booking(b2.booking_id, start - timedelta(hours=1, minutes=59, seconds=59))
    assert s2.refund_pct == Decimal("0.00")
    assert s2.refund_amount == Decimal("0.00")


def test_br10_venue_show_cancellation_100_pct_incl_fees_and_2x_points() -> None:
    engine, loyalty, service, start = setup_booking_env()
    loyalty.credit_points("U1", 100)
    t0 = start - timedelta(hours=8)

    h_booked = engine.create_hold("SH-1", "U1", ["A1", "A2"], t0)
    booking = service.confirm_booking(h_booked.hold_id, t0 + timedelta(minutes=1), redeem_points=100)
    # 800 - 50 (redeemed) = 750 net -> earned 75 pts. Balance now: 100 - 100 + 75 = 75.
    assert loyalty.get_balance("U1") == 75

    # Active hold by U2 should be cancelled by venue cancellation
    h_active = engine.create_hold("SH-1", "U2", ["B1", "B2"], t0 + timedelta(minutes=2))

    summaries = service.cancel_show_by_venue("SH-1", t0 + timedelta(minutes=5))
    assert len(summaries) == 1
    assert summaries[0].refund_pct == Decimal("1.00")
    assert summaries[0].refund_amount == booking.invoice.grand_total
    assert summaries[0].bonus_points_credited == 75
    # Redeemed 100 restored + 75 original + 75 bonus = 250 pts!
    assert loyalty.get_balance("U1") == 250
    assert h_active.status == HoldStatus.CANCELLED_BY_VENUE

    with pytest.raises(ShowCancelledError):
        engine.create_hold("SH-1", "U3", ["B1", "B2"], t0 + timedelta(minutes=6))


def test_confirm_expired_hold_rejected() -> None:
    engine, _, service, start = setup_booking_env()
    t0 = start - timedelta(hours=8)
    hold = engine.create_hold("SH-1", "U1", ["B1", "B2"], t0)
    with pytest.raises(ValidationError):
        service.confirm_booking(hold.hold_id, t0 + timedelta(minutes=8))
