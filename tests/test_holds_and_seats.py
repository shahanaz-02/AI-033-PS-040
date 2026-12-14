"""Unit tests for Module 1: Holds, Contiguity, Single-Gap, and Re-Hold rules (BR-01, BR-02, BR-12)."""

from datetime import date, datetime, timedelta
from decimal import Decimal
import pytest

from ticketing.hold_engine import HoldEngine
from ticketing.models import (
    ContiguityViolationError,
    HoldLimitError,
    HoldStatus,
    Screen,
    SeatRow,
    SeatStatus,
    SeatTier,
    SeatUnavailableError,
    Show,
    ShowRating,
    SingleGapViolationError,
    Venue,
)


def make_engine_with_show(rows: list[SeatRow] | None = None) -> tuple[HoldEngine, datetime]:
    engine = HoldEngine()
    venue = Venue(venue_id="V1", name="Test Multiplex")
    default_rows = rows or [
        SeatRow("A", SeatTier.RECLINER, 6),
        SeatRow("B", SeatTier.PRIME, 8),
        SeatRow("C", SeatTier.CLASSIC, 10),
    ]
    venue.add_screen(Screen(screen_id="S1", name="Screen 1", rows=default_rows))
    engine.add_venue(venue)
    start = datetime(2026, 12, 20, 18, 0, 0)
    engine.add_show(
        Show(
            show_id="SH-1",
            title="Test Movie",
            venue_id="V1",
            screen_id="S1",
            start_time=start,
            release_date=date(2026, 12, 11),
            rating=ShowRating.UA,
            base_prices={
                SeatTier.RECLINER: Decimal("500"),
                SeatTier.PRIME: Decimal("300"),
                SeatTier.CLASSIC: Decimal("150"),
            },
        )
    )
    return engine, datetime(2026, 12, 20, 10, 0, 0)


def test_br01_hold_limit_max_10_seats() -> None:
    engine, now = make_engine_with_show([SeatRow("C", SeatTier.CLASSIC, 12)])
    too_many = [f"C{i}" for i in range(1, 12)]
    with pytest.raises(HoldLimitError):
        engine.create_hold("SH-1", "U1", too_many, now)

    exact_10 = [f"C{i}" for i in range(1, 11)]
    hold = engine.create_hold("SH-1", "U1", exact_10, now)
    assert len(hold.seat_ids) == 10


def test_br01_hold_expiry_after_8_minutes_releases_seats() -> None:
    engine, now = make_engine_with_show()
    hold = engine.create_hold("SH-1", "U1", ["B1", "B2"], now)

    # At +7m59s, still held and unavailable to U2.
    t_before = now + timedelta(minutes=7, seconds=59)
    with pytest.raises(SeatUnavailableError):
        engine.create_hold("SH-1", "U2", ["B1", "B2"], t_before)

    # At +8m00s, hold expires and U2 can hold B1, B2.
    t_expiry = now + timedelta(minutes=8)
    hold2 = engine.create_hold("SH-1", "U2", ["B1", "B2"], t_expiry)
    assert hold.status == HoldStatus.EXPIRED
    assert hold2.status == HoldStatus.ACTIVE


def test_br01_edge_case_second_hold_with_10s_left_cancels_first() -> None:
    engine, now = make_engine_with_show()
    hold1 = engine.create_hold("SH-1", "U1", ["B1", "B2"], now)
    t_10s_left = now + timedelta(minutes=7, seconds=50)

    hold2 = engine.create_hold("SH-1", "U1", ["B1", "B2", "B3"], t_10s_left)
    assert hold1.status == HoldStatus.RELEASED
    assert hold2.status == HoldStatus.ACTIVE
    assert hold2.expires_at == t_10s_left + timedelta(minutes=8)

    statuses = engine.seat_status_map("SH-1", t_10s_left)
    assert statuses["B1"] == SeatStatus.HELD
    assert statuses["B3"] == SeatStatus.HELD


def test_br01_invalid_second_hold_preserves_first_hold() -> None:
    engine, now = make_engine_with_show()
    hold1 = engine.create_hold("SH-1", "U1", ["B1", "B2"], now)
    with pytest.raises(ContiguityViolationError):
        engine.create_hold("SH-1", "U1", ["B1", "B4"], now + timedelta(minutes=1))
    assert hold1.status == HoldStatus.ACTIVE


def test_br02_contiguity_2_to_4_seats_same_row() -> None:
    engine, now = make_engine_with_show()
    # Non-contiguous in same row rejected
    with pytest.raises(ContiguityViolationError):
        engine.create_hold("SH-1", "U1", ["B1", "B3"], now)
    # Cross-row 2 seats rejected
    with pytest.raises(ContiguityViolationError):
        engine.create_hold("SH-1", "U1", ["B1", "C1"], now)
    # 5 seats across rows is allowed (not in 2..4 range)
    hold = engine.create_hold("SH-1", "U1", ["B1", "B2", "B3", "C1", "C2"], now)
    assert len(hold.seat_ids) == 5


def test_br02_edge_case_3_seats_leaving_single_empty_seat_at_row_edge() -> None:
    engine, now = make_engine_with_show()
    # Row B has 8 seats (B1..B8). Holding B2, B3, B4 leaves B1 isolated at left edge!
    with pytest.raises(SingleGapViolationError):
        engine.create_hold("SH-1", "U1", ["B2", "B3", "B4"], now)
    # Holding B5, B6, B7 leaves B8 isolated at right edge!
    with pytest.raises(SingleGapViolationError):
        engine.create_hold("SH-1", "U1", ["B5", "B6", "B7"], now)
    # Holding B1, B2, B3 leaves 5 seats -> valid!
    hold = engine.create_hold("SH-1", "U1", ["B1", "B2", "B3"], now)
    assert hold.status == HoldStatus.ACTIVE


def test_br02_single_gap_between_hold_and_occupied_seat_rejected() -> None:
    engine, now = make_engine_with_show()
    engine.create_hold("SH-1", "U1", ["C1", "C2"], now)
    # Holding C4, C5 leaves C3 isolated between C2 and C4!
    with pytest.raises(SingleGapViolationError):
        engine.create_hold("SH-1", "U2", ["C4", "C5"], now)


def test_br12_recliner_reheld_within_1_minute_inherits_frozen_occupancy() -> None:
    # 10 total seats: 6 RECLINER, 4 CLASSIC -> 5 seats = 50% occupancy (1.15x)
    rows = [SeatRow("A", SeatTier.RECLINER, 6), SeatRow("B", SeatTier.CLASSIC, 4)]
    engine, now = make_engine_with_show(rows)

    # First hold at 0% occupancy (1.00x) includes RECLINER A1, A2
    h_recliner = engine.create_hold("SH-1", "U1", ["A1", "A2"], now)
    assert h_recliner.base_multiplier == Decimal("1.00")

    # Another user holds B1, B2, B3, B4 (4 seats) -> total held = 6/10 = 60%
    engine.create_hold("SH-1", "U2", ["B1", "B2", "B3", "B4"], now + timedelta(seconds=10))

    # U1 releases A1, A2 at +1m00s
    t_release = now + timedelta(minutes=1)
    engine.release_hold(h_recliner.hold_id, t_release)

    # U3 re-holds A1, A2 + A3 within 40s (occupancy now 4/10=40% or even if 5/10=50%)
    # Let's push occupancy to 50% (5/10) with U4 holding A6 first? Wait: A5, A6 (2 seats) -> 6/10 = 60%!
    engine.create_hold("SH-1", "U4", ["A5", "A6"], t_release + timedelta(seconds=5))
    # Now occupancy is 6/10 = 60% -> base_multiplier = 1.15x
    h_new = engine.create_hold("SH-1", "U3", ["A1", "A2"], t_release + timedelta(seconds=30))
    assert h_new.base_multiplier == Decimal("1.15")
    assert h_new.seat_multipliers["A1"] == Decimal("1.00")
    assert h_new.seat_multipliers["A2"] == Decimal("1.00")


def test_br12_recliner_reheld_after_1_minute_or_by_same_user_uses_current_occupancy() -> None:
    rows = [SeatRow("A", SeatTier.RECLINER, 6), SeatRow("B", SeatTier.CLASSIC, 4)]
    engine, now = make_engine_with_show(rows)

    h1 = engine.create_hold("SH-1", "U1", ["A1", "A2"], now)
    t_release = now + timedelta(minutes=1)
    engine.release_hold(h1.hold_id, t_release)

    # Push occupancy to 60% (6/10)
    engine.create_hold("SH-1", "U2", ["B1", "B2", "B3", "B4"], t_release + timedelta(seconds=5))
    engine.create_hold("SH-1", "U3", ["A5", "A6"], t_release + timedelta(seconds=6))

    # Same user re-holding within 30s does NOT get BR-12 protection
    h_same = engine.create_hold("SH-1", "U1", ["A1", "A2"], t_release + timedelta(seconds=20))
    assert h_same.seat_multipliers["A1"] == Decimal("1.15")

    # Release again, wait > 60s, another user U4 gets current 1.15x
    t_rel2 = t_release + timedelta(seconds=30)
    engine.release_hold(h_same.hold_id, t_rel2)
    h_other_late = engine.create_hold("SH-1", "U4", ["A1", "A2"], t_rel2 + timedelta(seconds=61))
    assert h_other_late.seat_multipliers["A1"] == Decimal("1.15")
