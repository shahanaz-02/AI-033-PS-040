"""Module 3: Booking confirmation, age validation, and cancellation workflows (BR-10, BR-11)."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from ticketing.hold_engine import HoldEngine
from ticketing.loyalty import LoyaltyLedger
from ticketing.models import (
    AgeRestrictionError,
    Booking,
    BookingStatus,
    CancellationSummary,
    HoldStatus,
    NotFoundError,
    ShowCancelledError,
    ShowRating,
    ValidationError,
    round_money,
)
from ticketing.pricing import build_invoice


FOUR_HOURS = timedelta(hours=4)
TWO_HOURS = timedelta(hours=2)


class BookingService:
    """Orchestrates seat booking conversion, age enforcement, and cancellations."""

    def __init__(self, hold_engine: HoldEngine, loyalty: LoyaltyLedger) -> None:
        self.hold_engine = hold_engine
        self.loyalty = loyalty
        self.bookings: dict[str, Booking] = {}
        self._booking_counter: int = 0

    def get_booking(self, booking_id: str) -> Booking:
        if booking_id not in self.bookings:
            raise NotFoundError(f"Booking {booking_id} not found.")
        return self.bookings[booking_id]

    def show_bookings(self, show_id: str) -> list[Booking]:
        return [b for b in self.bookings.values() if b.show_id == show_id]

    def confirm_booking(
        self,
        hold_id: str,
        now: datetime,
        holder_ages: list[int] | None = None,
        redeem_points: int = 0,
    ) -> Booking:
        """Convert an active SeatHold into a confirmed Booking (BR-09, BR-11)."""
        if hold_id not in self.hold_engine.holds:
            raise NotFoundError(f"Hold {hold_id} not found.")
        hold = self.hold_engine.holds[hold_id]
        show = self.hold_engine.get_show(hold.show_id)
        if show.cancelled_by_venue:
            raise ShowCancelledError(f"Show {show.show_id} has been cancelled by the venue.")

        # Expire holds before validation so expired holds fail cleanly.
        self.hold_engine.expire_holds(show.show_id, now)
        if hold.status == HoldStatus.EXPIRED:
            raise ValidationError(f"Hold {hold_id} expired at {hold.expires_at.isoformat()}.")
        if hold.status != HoldStatus.ACTIVE:
            raise ValidationError(f"Hold {hold_id} is not active (status={hold.status.value}).")

        # BR-11: A-rated shows require all ticket holders age >= 18.
        ages = list(holder_ages) if holder_ages is not None else []
        if show.rating == ShowRating.A:
            if len(ages) != len(hold.seat_ids):
                raise AgeRestrictionError(
                    f"A-rated show {show.show_id} requires {len(hold.seat_ids)} holder ages; got {len(ages)}."
                )
            underage = [age for age in ages if age < 18]
            if underage:
                raise AgeRestrictionError(
                    f"Booking rejected for A-rated show {show.show_id}: underage holder(s) {underage} (BR-11)."
                )
        elif ages and len(ages) != len(hold.seat_ids):
            raise ValidationError(
                f"Provided {len(ages)} ages for {len(hold.seat_ids)} seats."
            )

        if redeem_points < 0:
            raise ValidationError("Redeem points cannot be negative.")

        screen = self.hold_engine.get_show_screen(show.show_id)
        self._booking_counter += 1
        booking_id = f"BKG-{self._booking_counter:04d}"

        invoice = build_invoice(
            booking_id=booking_id,
            show=show,
            screen=screen,
            hold=hold,
            loyalty=self.loyalty,
            pricing_time=now,
            requested_points=redeem_points,
        )
        self.hold_engine.mark_hold_converted(hold_id, now)

        booking = Booking(
            booking_id=booking_id,
            hold_id=hold_id,
            show_id=show.show_id,
            user_id=hold.user_id,
            seat_ids=list(hold.seat_ids),
            holder_ages=ages,
            invoice=invoice,
            booked_at=now,
            status=BookingStatus.CONFIRMED,
        )
        self.bookings[booking_id] = booking
        return booking

    def cancel_booking(
        self,
        booking_id: str,
        now: datetime,
        reason: str = "User cancellation",
    ) -> CancellationSummary:
        """Cancel a confirmed booking by the user with time-based refund (BR-09, BR-10)."""
        booking = self.get_booking(booking_id)
        if booking.status != BookingStatus.CONFIRMED:
            raise ValidationError(
                f"Booking {booking_id} cannot be cancelled (status={booking.status.value})."
            )
        show = self.hold_engine.get_show(booking.show_id)
        if show.cancelled_by_venue:
            raise ShowCancelledError(f"Show {show.show_id} was already cancelled by the venue.")

        time_before_show = show.start_time - now
        # BR-10: > 4h -> 75%; 2-4h (inclusive) -> 50%; < 2h -> 0%.
        if time_before_show > FOUR_HOURS:
            refund_pct = Decimal("0.75")
        elif time_before_show >= TWO_HOURS:
            refund_pct = Decimal("0.50")
        else:
            refund_pct = Decimal("0.00")

        refund_amount = round_money(booking.invoice.net_ticket_total * refund_pct)

        # BR-09: Points earned on a cancelled booking are reversed.
        points_reversed = booking.invoice.points_earned
        if points_reversed > 0:
            self.loyalty.reverse(booking.user_id, points_reversed)

        self.hold_engine.release_booked_seats(show.show_id, booking.seat_ids)
        booking.status = BookingStatus.CANCELLED_BY_USER
        booking.cancelled_at = now
        booking.refund_amount = refund_amount
        booking.cancellation_reason = reason

        return CancellationSummary(
            booking_id=booking_id,
            show_id=show.show_id,
            user_id=booking.user_id,
            cancelled_by_venue=False,
            refund_pct=refund_pct,
            refund_amount=refund_amount,
            points_reversed=points_reversed,
            bonus_points_credited=0,
        )

    def cancel_show_by_venue(
        self,
        show_id: str,
        now: datetime,
        reason: str = "Cancelled by venue",
    ) -> list[CancellationSummary]:
        """Cancel a show by the venue: 100% refund incl. fees + 2x loyalty points (BR-10)."""
        show = self.hold_engine.get_show(show_id)
        if show.cancelled_by_venue:
            raise ShowCancelledError(f"Show {show_id} is already cancelled.")

        show.cancelled_by_venue = True
        self.hold_engine.cancel_all_holds_for_show(show_id)

        summaries: list[CancellationSummary] = []
        for booking in self.show_bookings(show_id):
            if booking.status != BookingStatus.CONFIRMED:
                continue

            refund_amount = booking.invoice.grand_total
            # Restore redeemed points and add 1x bonus so total earned for booking is 2x.
            if booking.invoice.points_redeemed > 0:
                self.loyalty.credit_points(booking.user_id, booking.invoice.points_redeemed)
            bonus_points = booking.invoice.points_earned
            if bonus_points > 0:
                self.loyalty.credit_points(booking.user_id, bonus_points)

            self.hold_engine.release_booked_seats(show_id, booking.seat_ids)
            booking.status = BookingStatus.CANCELLED_BY_VENUE
            booking.cancelled_at = now
            booking.refund_amount = refund_amount
            booking.cancellation_reason = reason

            summaries.append(
                CancellationSummary(
                    booking_id=booking.booking_id,
                    show_id=show_id,
                    user_id=booking.user_id,
                    cancelled_by_venue=True,
                    refund_pct=Decimal("1.00"),
                    refund_amount=refund_amount,
                    points_reversed=0,
                    bonus_points_credited=bonus_points,
                )
            )
        return summaries
