"""Module 3: Booking invoice and show occupancy report formatters."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from ticketing.models import (
    Booking,
    BookingStatus,
    Screen,
    SeatStatus,
    SeatTier,
    Show,
    Venue,
)


def format_booking_invoice(booking: Booking, show: Show, venue: Venue) -> str:
    """Format an auditable itemized invoice for box-office managers."""
    inv = booking.invoice
    lines = [
        "=" * 78,
        f"BOOKING INVOICE: {inv.booking_id} | STATUS: {booking.status.value}",
        f"Venue: {venue.name} ({venue.venue_id}) | Screen: {show.screen_id}",
        f"Show: {show.title} ({show.show_id}) | Rating: {show.rating.value} | Start: {show.start_time.strftime('%Y-%m-%d %H:%M')}",
        f"User: {booking.user_id} | Hold: {booking.hold_id} | Booked At: {booking.booked_at.strftime('%Y-%m-%d %H:%M:%S')}",
        "-" * 78,
        f"{'Seat':<6} {'Tier':<9} {'Base':>7} {'Mult':>5} {'Dyn':>8} {'TimeAdj':>8} {'Offer':>7} {'Loy':>7} {'Net':>8} {'GST%':>5} {'GST':>7} {'Total':>8}",
        "-" * 78,
    ]
    for t in inv.tickets:
        gst_pct_str = f"{int(t.gst_rate * 100)}%"
        lines.append(
            f"{t.seat_id:<6} {t.tier.value:<9} {t.base_price:>7.2f} {t.occupancy_multiplier:>5.2f} "
            f"{t.dynamic_price:>8.2f} {t.time_adjusted_price:>8.2f} {t.offer_discount:>7.2f} "
            f"{t.loyalty_discount:>7.2f} {t.net_ticket_price:>8.2f} {gst_pct_str:>5} "
            f"{t.gst_amount:>7.2f} {t.ticket_total_with_gst:>8.2f}"
        )
    lines.extend(
        [
            "-" * 78,
            f"Applied Offer:         {inv.applied_offer}",
            f"Net Ticket Total:      Rs {inv.net_ticket_total:.2f}",
            f"Entertainment GST:     Rs {inv.entertainment_gst_total:.2f}",
            f"Convenience Fee:       Rs {inv.convenience_fee:.2f}",
            f"Fee GST (18%):         Rs {inv.fee_gst:.2f}",
            f"GRAND TOTAL:           Rs {inv.grand_total:.2f}",
            f"Loyalty Redeemed:      {inv.points_redeemed} pts | Earned: {inv.points_earned} pts",
        ]
    )
    if booking.status != BookingStatus.CONFIRMED:
        lines.append(
            f"Cancellation Refund:   Rs {booking.refund_amount:.2f} ({booking.cancellation_reason or ''})"
        )
    lines.append("=" * 78)
    return "\n".join(lines)


def format_seat_map(screen: Screen, seat_statuses: dict[str, SeatStatus]) -> str:
    """Render an ASCII seat map showing [B]=Booked, [H]=Held, [.]=Available."""
    symbol_map = {
        SeatStatus.BOOKED: "B",
        SeatStatus.HELD: "H",
        SeatStatus.AVAILABLE: ".",
    }
    lines: list[str] = []
    for row in screen.rows:
        cells = [
            f"[{symbol_map[seat_statuses[f'{row.label}{col}']]}]"
            for col in range(1, row.seat_count + 1)
        ]
        lines.append(f"Row {row.label:<2} ({row.tier.value:<8}): " + " ".join(cells))
    return "\n".join(lines)


def format_show_occupancy_report(
    show: Show,
    venue: Venue,
    screen: Screen,
    seat_statuses: dict[str, SeatStatus],
    bookings: list[Booking],
    now: datetime,
) -> str:
    """Format a show occupancy, revenue, and seat-map report."""
    total = screen.total_seats()
    booked_cnt = sum(1 for s in seat_statuses.values() if s == SeatStatus.BOOKED)
    held_cnt = sum(1 for s in seat_statuses.values() if s == SeatStatus.HELD)
    avail_cnt = total - booked_cnt - held_cnt
    occ_pct = (Decimal(booked_cnt + held_cnt) / Decimal(total) * Decimal("100")) if total else Decimal("0.00")

    tier_counts: dict[SeatTier, dict[str, int]] = {
        tier: {"total": 0, "booked": 0, "held": 0} for tier in SeatTier
    }
    for row in screen.rows:
        tier_counts[row.tier]["total"] += row.seat_count
        for col in range(1, row.seat_count + 1):
            st = seat_statuses[f"{row.label}{col}"]
            if st == SeatStatus.BOOKED:
                tier_counts[row.tier]["booked"] += 1
            elif st == SeatStatus.HELD:
                tier_counts[row.tier]["held"] += 1

    confirmed_rev = sum(
        (b.invoice.grand_total for b in bookings if b.status == BookingStatus.CONFIRMED),
        Decimal("0.00"),
    )
    refunded_total = sum(
        (b.refund_amount for b in bookings if b.status != BookingStatus.CONFIRMED),
        Decimal("0.00"),
    )

    lines = [
        "=" * 78,
        f"SHOW OCCUPANCY REPORT: {show.show_id} ({show.title})",
        f"Venue: {venue.name} ({venue.venue_id}) | Screen: {screen.name} ({screen.screen_id})",
        f"Start: {show.start_time.strftime('%Y-%m-%d %H:%M')} | As Of: {now.strftime('%Y-%m-%d %H:%M:%S')} | Venue Cancelled: {show.cancelled_by_venue}",
        f"Seats: Total={total} | Booked={booked_cnt} | Held={held_cnt} | Available={avail_cnt} | Occupancy={occ_pct:.2f}%",
        "Tier Breakdown:",
    ]
    for tier in (SeatTier.RECLINER, SeatTier.PRIME, SeatTier.CLASSIC):
        tc = tier_counts[tier]
        if tc["total"] > 0:
            lines.append(
                f"  {tier.value:<8}: {tc['booked']} booked, {tc['held']} held, {tc['total'] - tc['booked'] - tc['held']} avail / {tc['total']} total"
            )
    lines.extend(
        [
            f"Confirmed Revenue (Grand Total): Rs {confirmed_rev:.2f} | Refunds Issued: Rs {refunded_total:.2f}",
            "-" * 78,
            format_seat_map(screen, seat_statuses),
            "Legend: [B]=Booked  [H]=Held  [.]=Available",
            "=" * 78,
        ]
    )
    return "\n".join(lines)
