"""Module 3: Command-file parser and deterministic execution engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
import shlex

from ticketing.booking_service import BookingService
from ticketing.hold_engine import HoldEngine
from ticketing.loyalty import LoyaltyLedger
from ticketing.models import (
    Screen,
    SeatRow,
    SeatTier,
    Show,
    ShowRating,
    TicketingError,
    ValidationError,
    Venue,
)
from ticketing.reporting import format_booking_invoice, format_show_occupancy_report


@dataclass
class ExecutionResult:
    """Summary and output lines from running a command script."""

    outputs: list[str] = field(default_factory=list)
    total_commands: int = 0
    succeeded: int = 0
    rejected: int = 0
    expired_holds: int = 0
    bookings_confirmed: int = 0
    cancellations: int = 0


def _parse_rows(row_spec: str) -> list[SeatRow]:
    rows: list[SeatRow] = []
    for part in row_spec.split(","):
        pieces = part.strip().split(":")
        if len(pieces) != 3:
            raise ValidationError(f"Invalid row spec '{part}'. Expected LABEL:TIER:COUNT.")
        label, tier_str, count_str = pieces
        rows.append(
            SeatRow(
                label=label.strip(),
                tier=SeatTier(tier_str.strip().upper()),
                seat_count=int(count_str.strip()),
            )
        )
    return rows


class TicketingSystem:
    """Facade uniting HoldEngine, LoyaltyLedger, BookingService, and command runner."""

    def __init__(self) -> None:
        self.hold_engine = HoldEngine()
        self.loyalty = LoyaltyLedger()
        self.booking_service = BookingService(self.hold_engine, self.loyalty)

    def execute_lines(self, lines: list[str]) -> ExecutionResult:
        result = ExecutionResult()
        for line_no, raw_line in enumerate(lines, start=1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue

            result.total_commands += 1
            try:
                tokens = shlex.split(stripped)
                cmd = tokens[0].upper()
                args = tokens[1:]
                out_lines, stats = self._dispatch(cmd, args)
                result.outputs.extend(out_lines)
                result.succeeded += 1
                result.expired_holds += stats.get("expired", 0)
                result.bookings_confirmed += stats.get("booked", 0)
                result.cancellations += stats.get("cancelled", 0)
            except (TicketingError, ValueError, IndexError) as exc:
                result.rejected += 1
                result.outputs.append(
                    f"[Line {line_no}] REJECTED ({type(exc).__name__}): {exc}"
                )
        return result

    def _dispatch(self, cmd: str, args: list[str]) -> tuple[list[str], dict[str, int]]:
        stats: dict[str, int] = {}

        if cmd == "ADD_VENUE":
            venue_id, name = args[0], args[1]
            self.hold_engine.add_venue(Venue(venue_id=venue_id, name=name))
            return [f"OK ADD_VENUE {venue_id} ({name})"], stats

        if cmd == "ADD_SCREEN":
            venue_id, screen_id, name, row_spec = args[0], args[1], args[2], args[3]
            venue = self.hold_engine.get_venue(venue_id)
            rows = _parse_rows(row_spec)
            screen = Screen(screen_id=screen_id, name=name, rows=rows)
            venue.add_screen(screen)
            return [
                f"OK ADD_SCREEN {venue_id}/{screen_id} ({name}) seats={screen.total_seats()}"
            ], stats

        if cmd == "ADD_SHOW":
            (
                show_id,
                venue_id,
                screen_id,
                title,
                start_iso,
                release_iso,
                rating_str,
                recliner_p,
                prime_p,
                classic_p,
            ) = args[:10]
            show = Show(
                show_id=show_id,
                title=title,
                venue_id=venue_id,
                screen_id=screen_id,
                start_time=datetime.fromisoformat(start_iso),
                release_date=date.fromisoformat(release_iso),
                rating=ShowRating(rating_str.upper()),
                base_prices={
                    SeatTier.RECLINER: Decimal(recliner_p),
                    SeatTier.PRIME: Decimal(prime_p),
                    SeatTier.CLASSIC: Decimal(classic_p),
                },
            )
            self.hold_engine.add_show(show)
            return [f"OK ADD_SHOW {show_id} '{title}' start={start_iso}"], stats

        if cmd == "CREDIT_POINTS":
            user_id, pts_str = args[0], args[1]
            bal = self.loyalty.credit_points(user_id, int(pts_str))
            return [f"OK CREDIT_POINTS {user_id} +{pts_str} balance={bal}"], stats

        if cmd == "ADVANCE_TIME":
            now = datetime.fromisoformat(args[0])
            expired = self.hold_engine.expire_all_shows(now)
            stats["expired"] = len(expired)
            return [f"OK ADVANCE_TIME {now.isoformat()} expired={len(expired)}"], stats

        if cmd == "HOLD":
            now = datetime.fromisoformat(args[0])
            show_id, user_id, seats_csv = args[1], args[2], args[3]
            expired = self.hold_engine.expire_all_shows(now)
            stats["expired"] = len(expired)
            seat_ids = [s.strip() for s in seats_csv.split(",") if s.strip()]
            hold = self.hold_engine.create_hold(show_id, user_id, seat_ids, now)
            return [
                f"OK HOLD {hold.hold_id} show={show_id} user={user_id} "
                f"seats={','.join(hold.seat_ids)} occ={hold.occupancy_pct:.2f}% "
                f"mult={hold.base_multiplier:.2f} expires={hold.expires_at.isoformat()}"
            ], stats

        if cmd == "RELEASE_HOLD":
            now = datetime.fromisoformat(args[0])
            hold_id = args[1]
            expired = self.hold_engine.expire_all_shows(now)
            stats["expired"] = len(expired)
            hold = self.hold_engine.release_hold(hold_id, now)
            return [f"OK RELEASE_HOLD {hold.hold_id} status={hold.status.value}"], stats

        if cmd == "CONFIRM_BOOKING":
            now = datetime.fromisoformat(args[0])
            hold_id = args[1]
            expired = self.hold_engine.expire_all_shows(now)
            stats["expired"] = len(expired)

            holder_ages: list[int] | None = None
            redeem_points = 0
            for kv in args[2:]:
                if kv.startswith("ages="):
                    raw_ages = kv[len("ages=") :]
                    holder_ages = [int(a) for a in raw_ages.split(",") if a.strip()]
                elif kv.startswith("redeem="):
                    redeem_points = int(kv[len("redeem=") :])
                else:
                    raise ValidationError(f"Unknown CONFIRM_BOOKING option '{kv}'.")

            booking = self.booking_service.confirm_booking(
                hold_id=hold_id,
                now=now,
                holder_ages=holder_ages,
                redeem_points=redeem_points,
            )
            stats["booked"] = 1
            inv = booking.invoice
            return [
                f"OK BOOKING {booking.booking_id} show={booking.show_id} user={booking.user_id} "
                f"offer={inv.applied_offer} net=Rs {inv.net_ticket_total:.2f} "
                f"gst=Rs {inv.entertainment_gst_total:.2f} fee=Rs {inv.convenience_fee + inv.fee_gst:.2f} "
                f"total=Rs {inv.grand_total:.2f} pts_redeemed={inv.points_redeemed} pts_earned={inv.points_earned}"
            ], stats

        if cmd == "CANCEL_BOOKING":
            now = datetime.fromisoformat(args[0])
            booking_id = args[1]
            expired = self.hold_engine.expire_all_shows(now)
            stats["expired"] = len(expired)
            summary = self.booking_service.cancel_booking(booking_id, now)
            stats["cancelled"] = 1
            return [
                f"OK CANCEL_BOOKING {summary.booking_id} refund_pct={int(summary.refund_pct * 100)}% "
                f"refund=Rs {summary.refund_amount:.2f} pts_reversed={summary.points_reversed}"
            ], stats

        if cmd == "CANCEL_SHOW":
            now = datetime.fromisoformat(args[0])
            show_id = args[1]
            expired = self.hold_engine.expire_all_shows(now)
            stats["expired"] = len(expired)
            summaries = self.booking_service.cancel_show_by_venue(show_id, now)
            stats["cancelled"] = len(summaries)
            total_refund = sum((s.refund_amount for s in summaries))
            return [
                f"OK CANCEL_SHOW {show_id} bookings_refunded={len(summaries)} total_refund=Rs {total_refund:.2f}"
            ], stats

        if cmd == "PRINT_INVOICE":
            booking = self.booking_service.get_booking(args[0])
            show = self.hold_engine.get_show(booking.show_id)
            venue = self.hold_engine.get_venue(show.venue_id)
            return [format_booking_invoice(booking, show, venue)], stats

        if cmd == "SHOW_REPORT":
            now = datetime.fromisoformat(args[0])
            show_id = args[1]
            expired = self.hold_engine.expire_all_shows(now)
            stats["expired"] = len(expired)
            show = self.hold_engine.get_show(show_id)
            venue = self.hold_engine.get_venue(show.venue_id)
            screen = self.hold_engine.get_show_screen(show_id)
            statuses = self.hold_engine.seat_status_map(show_id, now)
            bookings = self.booking_service.show_bookings(show_id)
            return [
                format_show_occupancy_report(show, venue, screen, statuses, bookings, now)
            ], stats

        if cmd == "LOYALTY_BALANCE":
            user_id = args[0]
            return [f"LOYALTY {user_id}: {self.loyalty.get_balance(user_id)} pts"], stats

        raise ValidationError(f"Unknown command '{cmd}'.")
