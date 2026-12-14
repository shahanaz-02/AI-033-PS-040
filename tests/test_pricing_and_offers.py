"""Unit tests for Module 2: Dynamic Pricing, Time-to-Show, Offers, GST, Fees, and Loyalty (BR-03..BR-09)."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from ticketing.booking_service import BookingService
from ticketing.hold_engine import HoldEngine
from ticketing.loyalty import LoyaltyLedger
from ticketing.models import Screen, SeatRow, SeatTier, Show, ShowRating, Venue


def setup_system(
    start_time: datetime,
    release_date: date,
    rows: list[SeatRow] | None = None,
    prices: dict[SeatTier, Decimal] | None = None,
) -> tuple[HoldEngine, LoyaltyLedger, BookingService]:
    engine = HoldEngine()
    loyalty = LoyaltyLedger()
    service = BookingService(engine, loyalty)

    venue = Venue("V1", "PVR")
    screen = Screen(
        "S1",
        "Screen 1",
        rows
        or [
            SeatRow("A", SeatTier.RECLINER, 4),
            SeatRow("B", SeatTier.PRIME, 6),
            SeatRow("C", SeatTier.CLASSIC, 10),
        ],
    )
    venue.add_screen(screen)
    engine.add_venue(venue)
    engine.add_show(
        Show(
            show_id="SH-1",
            title="Feature Film",
            venue_id="V1",
            screen_id="S1",
            start_time=start_time,
            release_date=release_date,
            rating=ShowRating.U,
            base_prices=prices
            or {
                SeatTier.RECLINER: Decimal("600.00"),
                SeatTier.PRIME: Decimal("250.00"),
                SeatTier.CLASSIC: Decimal("100.00"),
            },
        )
    )
    return engine, loyalty, service


def test_br03_edge_case_exact_50_pct_and_80_pct_occupancy_frozen_at_hold() -> None:
    # Total seats = 20 (4 + 6 + 10)
    engine, _, service = setup_system(
        start_time=datetime(2026, 12, 19, 18, 0, 0),  # Saturday
        release_date=date(2026, 12, 11),
    )
    t0 = datetime(2026, 12, 19, 10, 0, 0)

    # Book 10 seats (C1..C10) -> 0% at hold time => 1.00x
    h1 = engine.create_hold("SH-1", "U1", [f"C{i}" for i in range(1, 11)], t0)
    assert h1.base_multiplier == Decimal("1.00")
    service.confirm_booking(h1.hold_id, t0 + timedelta(minutes=1))

    # Next hold sees 10/20 = EXACTLY 50.00% occupancy => 1.15x!
    h2 = engine.create_hold("SH-1", "U2", ["B1", "B2", "B3", "B4", "B5", "B6"], t0 + timedelta(minutes=2))
    assert h2.occupancy_pct == Decimal("50")
    assert h2.base_multiplier == Decimal("1.15")

    # Even before U2 books, 16/20 = 80% seats are occupied -> U3 sees 80.00% => 1.30x
    h3 = engine.create_hold("SH-1", "U3", ["A1", "A2"], t0 + timedelta(minutes=3))
    assert h3.occupancy_pct == Decimal("80")
    assert h3.base_multiplier == Decimal("1.30")

    # Confirm U2 AFTER U3 pushed occupancy to 80%: U2 still pays frozen 1.15x!
    b2 = service.confirm_booking(h2.hold_id, t0 + timedelta(minutes=4))
    assert b2.invoice.tickets[0].occupancy_multiplier == Decimal("1.15")
    assert b2.invoice.tickets[0].dynamic_price == Decimal("287.50")


def test_br04_within_2_hours_classic_discount_only() -> None:
    start = datetime(2026, 12, 19, 18, 0, 0)  # Saturday non-opening
    engine, _, service = setup_system(start_time=start, release_date=date(2026, 12, 11))
    t_90m = start - timedelta(minutes=90)

    h = engine.create_hold("SH-1", "U1", ["B1", "B2", "C1", "C2", "C3"], t_90m)
    b = service.confirm_booking(h.hold_id, t_90m + timedelta(minutes=1))
    for t in b.invoice.tickets:
        if t.tier == SeatTier.CLASSIC:
            assert t.time_adjusted_price == Decimal("90.00")
            assert t.time_adjustment_label == "LAST_MINUTE(-10%)"
        else:
            assert t.time_adjusted_price == Decimal("250.00")
            assert t.time_adjustment_label == "NONE"


def test_br04_edge_case_opening_day_90_minutes_before_start() -> None:
    start = datetime(2026, 12, 18, 19, 0, 0)  # Opening day!
    engine, _, service = setup_system(start_time=start, release_date=date(2026, 12, 18))
    t_90m = start - timedelta(minutes=90)

    h = engine.create_hold("SH-1", "U1", ["C1", "C2"], t_90m)
    b = service.confirm_booking(h.hold_id, t_90m + timedelta(minutes=1))
    # Opening-day (+20%) wins; 10% last-minute CLASSIC discount does NOT apply.
    for t in b.invoice.tickets:
        assert t.time_adjustment_label == "OPENING_DAY(+20%)"
        assert t.time_adjusted_price == Decimal("120.00")


def test_br06_edge_case_entertainment_gst_exact_100_vs_above_100() -> None:
    start = datetime(2026, 12, 19, 18, 0, 0)  # Saturday
    engine, _, service = setup_system(
        start_time=start,
        release_date=date(2026, 12, 11),
        prices={
            SeatTier.RECLINER: Decimal("600.00"),
            SeatTier.PRIME: Decimal("101.00"),
            SeatTier.CLASSIC: Decimal("100.00"),
        },
    )
    t0 = datetime(2026, 12, 19, 10, 0, 0)

    h1 = engine.create_hold("SH-1", "U1", ["C1"], t0)
    b1 = service.confirm_booking(h1.hold_id, t0 + timedelta(minutes=1))
    t1 = b1.invoice.tickets[0]
    assert t1.net_ticket_price == Decimal("100.00")
    assert t1.gst_rate == Decimal("0.12")
    assert t1.gst_amount == Decimal("12.00")

    h2 = engine.create_hold("SH-1", "U2", ["B1"], t0)
    b2 = service.confirm_booking(h2.hold_id, t0 + timedelta(minutes=1))
    t2 = b2.invoice.tickets[0]
    assert t2.net_ticket_price == Decimal("101.00")
    assert t2.gst_rate == Decimal("0.18")
    assert t2.gst_amount == Decimal("18.18")


def test_br05_convenience_fee_slabs_and_gst() -> None:
    start = datetime(2026, 12, 19, 18, 0, 0)
    engine, _, service = setup_system(start_time=start, release_date=date(2026, 12, 11))
    t0 = datetime(2026, 12, 19, 10, 0, 0)

    # 2 tickets -> Rs 60 fee + 18% GST (10.80)
    h2 = engine.create_hold("SH-1", "U1", ["C1", "C2"], t0)
    b2 = service.confirm_booking(h2.hold_id, t0 + timedelta(minutes=1))
    assert b2.invoice.convenience_fee == Decimal("60.00")
    assert b2.invoice.fee_gst == Decimal("10.80")

    # 4 tickets -> Rs 60 + 2*25 = Rs 110 fee + 18% GST (19.80)
    h4 = engine.create_hold("SH-1", "U2", ["B1", "B2", "B3", "B4"], t0)
    b4 = service.confirm_booking(h4.hold_id, t0 + timedelta(minutes=1))
    assert b4.invoice.convenience_fee == Decimal("110.00")
    assert b4.invoice.fee_gst == Decimal("19.80")


def test_br07_br08_edge_case_6_seats_weekday_matinee_higher_wins() -> None:
    # Friday 10:30 AM -> Weekday Matinee!
    start = datetime(2026, 12, 18, 10, 30, 0)
    engine, _, service = setup_system(
        start_time=start,
        release_date=date(2026, 12, 11),
        rows=[
            SeatRow("A", SeatTier.RECLINER, 6),
            SeatRow("B", SeatTier.PRIME, 6),
            SeatRow("C", SeatTier.CLASSIC, 8),
        ],
        prices={
            SeatTier.RECLINER: Decimal("600.00"),
            SeatTier.PRIME: Decimal("600.00"),
            SeatTier.CLASSIC: Decimal("150.00"),
        },
    )
    t0 = datetime(2026, 12, 17, 15, 0, 0)

    # Case 1: 6 CLASSIC at Rs 150 -> Matinee = Rs 50*6 = 300 > Group 10% = Rs 15*6 = 90
    h1 = engine.create_hold("SH-1", "U1", ["C1", "C2", "C3", "C4", "C5", "C6"], t0)
    b1 = service.confirm_booking(h1.hold_id, t0 + timedelta(minutes=1))
    assert b1.invoice.applied_offer == "WEEKDAY_MATINEE_RS50"
    assert b1.invoice.net_ticket_total == Decimal("600.00")  # 6 * (150 - 50)

    # Case 2: 6 PRIME at Rs 600 -> Group 10% = Rs 60*6 = 360 > Matinee = Rs 50*6 = 300
    h2 = engine.create_hold("SH-1", "U2", ["B1", "B2", "B3", "B4", "B5", "B6"], t0)
    b2 = service.confirm_booking(h2.hold_id, t0 + timedelta(minutes=1))
    assert b2.invoice.applied_offer == "GROUP_10%"
    assert b2.invoice.net_ticket_total == Decimal("3240.00")  # 6 * 540


def test_br08_saturday_morning_not_weekday_matinee() -> None:
    start = datetime(2026, 12, 19, 10, 30, 0)  # Saturday
    engine, _, service = setup_system(start_time=start, release_date=date(2026, 12, 11))
    t0 = datetime(2026, 12, 18, 12, 0, 0)
    h = engine.create_hold("SH-1", "U1", ["B1", "B2"], t0)
    b = service.confirm_booking(h.hold_id, t0 + timedelta(minutes=1))
    assert b.invoice.applied_offer == "NONE"
    assert b.invoice.net_ticket_total == Decimal("500.00")


def test_br09_edge_case_loyalty_redemption_hits_50_pct_cap() -> None:
    start = datetime(2026, 12, 19, 18, 0, 0)
    engine, loyalty, service = setup_system(start_time=start, release_date=date(2026, 12, 11))
    t0 = datetime(2026, 12, 19, 10, 0, 0)

    # 2 PRIME seats = Rs 500. 50% cap = Rs 250 = 500 points.
    # Give user 1000 points and request 1000 -> clamped to 500 points!
    loyalty.credit_points("U1", 1000)
    h = engine.create_hold("SH-1", "U1", ["B1", "B2"], t0)
    b = service.confirm_booking(h.hold_id, t0 + timedelta(minutes=1), redeem_points=1000)
    assert b.invoice.points_redeemed == 500
    assert b.invoice.net_ticket_total == Decimal("250.00")
    # Earned 1 point per Rs 10 of net ticket price (250 / 10 = 25 pts)
    assert b.invoice.points_earned == 25
    assert loyalty.get_balance("U1") == 525  # 1000 - 500 + 25
