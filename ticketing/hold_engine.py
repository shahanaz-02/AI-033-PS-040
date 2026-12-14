"""Module 1: Venue/Show registry and Seat Hold Engine (BR-01, BR-02, BR-03, BR-12)."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from ticketing.models import (
    HoldStatus,
    NotFoundError,
    ReholdRecord,
    Screen,
    SeatHold,
    SeatStatus,
    SeatTier,
    Show,
    ShowCancelledError,
    ValidationError,
    Venue,
)
from ticketing.seat_validator import validate_hold_seats


HOLD_TTL = timedelta(minutes=8)
REHOLD_GRACE_WINDOW = timedelta(seconds=60)


def compute_dynamic_multiplier(occupancy_pct: Decimal) -> Decimal:
    """Compute BR-03 dynamic occupancy multiplier from occupancy percentage."""
    if occupancy_pct < Decimal("50"):
        return Decimal("1.00")
    if occupancy_pct < Decimal("80"):
        return Decimal("1.15")
    return Decimal("1.30")


class HoldEngine:
    """Manages venues, shows, seat states, hold expiry, and BR-12 re-hold tracking."""

    def __init__(self) -> None:
        self.venues: dict[str, Venue] = {}
        self.shows: dict[str, Show] = {}
        self.holds: dict[str, SeatHold] = {}
        # show_id -> set of active hold_ids
        self._active_holds_by_show: dict[str, set[str]] = {}
        # show_id -> {seat_id: hold_id}
        self._held_seats: dict[str, dict[str, str]] = {}
        # show_id -> set of booked seat_ids
        self._booked_seats: dict[str, set[str]] = {}
        # (show_id, seat_id) -> ReholdRecord for BR-12 RECLINER release tracking
        self._rehold_cache: dict[tuple[str, str], ReholdRecord] = {}
        self._hold_counter: int = 0

    def add_venue(self, venue: Venue) -> None:
        if venue.venue_id in self.venues:
            raise ValidationError(f"Venue {venue.venue_id} already exists.")
        self.venues[venue.venue_id] = venue

    def get_venue(self, venue_id: str) -> Venue:
        if venue_id not in self.venues:
            raise NotFoundError(f"Venue {venue_id} not found.")
        return self.venues[venue_id]

    def get_screen(self, venue_id: str, screen_id: str) -> Screen:
        venue = self.get_venue(venue_id)
        if screen_id not in venue.screens:
            raise NotFoundError(f"Screen {screen_id} not found in venue {venue_id}.")
        return venue.screens[screen_id]

    def add_show(self, show: Show) -> None:
        if show.show_id in self.shows:
            raise ValidationError(f"Show {show.show_id} already exists.")
        # Ensure venue & screen exist
        self.get_screen(show.venue_id, show.screen_id)
        self.shows[show.show_id] = show
        self._active_holds_by_show[show.show_id] = set()
        self._held_seats[show.show_id] = {}
        self._booked_seats[show.show_id] = set()

    def get_show(self, show_id: str) -> Show:
        if show_id not in self.shows:
            raise NotFoundError(f"Show {show_id} not found.")
        return self.shows[show_id]

    def get_show_screen(self, show_id: str) -> Screen:
        show = self.get_show(show_id)
        return self.get_screen(show.venue_id, show.screen_id)

    def _record_reliner_release(
        self, show: Show, screen: Screen, hold: SeatHold, released_at: datetime
    ) -> None:
        """Record released RECLINER seats for BR-12 frozen occupancy re-hold."""
        for seat_id in hold.seat_ids:
            row, _ = screen.seat_info(seat_id)
            if row.tier == SeatTier.RECLINER:
                self._rehold_cache[(show.show_id, seat_id)] = ReholdRecord(
                    seat_id=seat_id,
                    released_at=released_at,
                    user_id=hold.user_id,
                    frozen_multiplier=hold.seat_multipliers[seat_id],
                    frozen_occupancy_pct=hold.occupancy_pct,
                )

    def expire_holds(self, show_id: str, now: datetime) -> list[SeatHold]:
        """Expire all active holds on a show whose TTL elapsed at or before `now`."""
        show = self.get_show(show_id)
        screen = self.get_show_screen(show_id)
        expired: list[SeatHold] = []

        for hold_id in list(self._active_holds_by_show.get(show_id, set())):
            hold = self.holds[hold_id]
            if now >= hold.expires_at:
                hold.status = HoldStatus.EXPIRED
                self._active_holds_by_show[show_id].discard(hold_id)
                for seat_id in hold.seat_ids:
                    self._held_seats[show_id].pop(seat_id, None)
                self._record_reliner_release(show, screen, hold, released_at=hold.expires_at)
                expired.append(hold)
        return expired

    def expire_all_shows(self, now: datetime) -> list[SeatHold]:
        """Expire holds across all shows up to `now`."""
        expired: list[SeatHold] = []
        for show_id in list(self.shows.keys()):
            expired.extend(self.expire_holds(show_id, now))
        return expired

    def _find_user_active_hold(self, show_id: str, user_id: str) -> SeatHold | None:
        for hold_id in self._active_holds_by_show.get(show_id, set()):
            hold = self.holds[hold_id]
            if hold.user_id == user_id and hold.status == HoldStatus.ACTIVE:
                return hold
        return None

    def release_hold(self, hold_id: str, now: datetime) -> SeatHold:
        """Explicitly release an active hold (BR-01/BR-12)."""
        if hold_id not in self.holds:
            raise NotFoundError(f"Hold {hold_id} not found.")
        hold = self.holds[hold_id]
        self.expire_holds(hold.show_id, now)
        if hold.status == HoldStatus.EXPIRED:
            raise ValidationError(f"Hold {hold_id} has already expired.")
        if hold.status != HoldStatus.ACTIVE:
            raise ValidationError(f"Hold {hold_id} is not active (status={hold.status.value}).")

        show = self.get_show(hold.show_id)
        screen = self.get_show_screen(hold.show_id)
        hold.status = HoldStatus.RELEASED
        self._active_holds_by_show[hold.show_id].discard(hold.hold_id)
        for seat_id in hold.seat_ids:
            self._held_seats[hold.show_id].pop(seat_id, None)
        self._record_reliner_release(show, screen, hold, released_at=now)
        return hold

    def create_hold(
        self,
        show_id: str,
        user_id: str,
        seat_ids: list[str],
        now: datetime,
    ) -> SeatHold:
        """Create an 8-minute hold (BR-01), enforcing BR-02, BR-03, and BR-12."""
        show = self.get_show(show_id)
        if show.cancelled_by_venue:
            raise ShowCancelledError(f"Show {show_id} has been cancelled by the venue.")

        screen = self.get_show_screen(show_id)
        self.expire_holds(show_id, now)

        # Check if user already has an active hold on this show (BR-01).
        prev_hold = self._find_user_active_hold(show_id, user_id)
        prev_seats = set(prev_hold.seat_ids) if prev_hold else set()

        booked = self._booked_seats[show_id]
        held_excluding_prev = set(self._held_seats[show_id].keys()) - prev_seats
        occupied_for_validation = booked | held_excluding_prev

        # Atomic validation before cancelling prior hold.
        validate_hold_seats(screen, seat_ids, occupied_for_validation)

        if prev_hold is not None:
            prev_hold.status = HoldStatus.RELEASED
            self._active_holds_by_show[show_id].discard(prev_hold.hold_id)
            for s_id in prev_hold.seat_ids:
                self._held_seats[show_id].pop(s_id, None)
            self._record_reliner_release(show, screen, prev_hold, released_at=now)

        # Measure occupancy at hold time (booked + active held) and freeze it (BR-03).
        occupied_count = len(self._booked_seats[show_id]) + len(self._held_seats[show_id])
        total_seats = screen.total_seats()
        occupancy_pct = (Decimal(occupied_count) / Decimal(total_seats)) * Decimal("100")
        base_multiplier = compute_dynamic_multiplier(occupancy_pct)

        seat_multipliers: dict[str, Decimal] = {}
        for seat_id in seat_ids:
            mult = base_multiplier
            row, _ = screen.seat_info(seat_id)
            if row.tier == SeatTier.RECLINER:
                rec = self._rehold_cache.get((show_id, seat_id))
                if (
                    rec is not None
                    and rec.user_id != user_id
                    and timedelta(0) <= (now - rec.released_at) <= REHOLD_GRACE_WINDOW
                ):
                    mult = rec.frozen_multiplier
            seat_multipliers[seat_id] = mult

        self._hold_counter += 1
        hold_id = f"HOLD-{self._hold_counter:04d}"
        hold = SeatHold(
            hold_id=hold_id,
            show_id=show_id,
            user_id=user_id,
            seat_ids=list(seat_ids),
            created_at=now,
            expires_at=now + HOLD_TTL,
            occupancy_pct=occupancy_pct,
            base_multiplier=base_multiplier,
            seat_multipliers=seat_multipliers,
            status=HoldStatus.ACTIVE,
        )
        self.holds[hold_id] = hold
        self._active_holds_by_show[show_id].add(hold_id)
        for seat_id in seat_ids:
            self._held_seats[show_id][seat_id] = hold_id

        return hold

    def mark_hold_converted(self, hold_id: str, now: datetime) -> SeatHold:
        """Convert an active hold to BOOKED seats during booking confirmation."""
        if hold_id not in self.holds:
            raise NotFoundError(f"Hold {hold_id} not found.")
        hold = self.holds[hold_id]
        show = self.get_show(hold.show_id)
        if show.cancelled_by_venue:
            raise ShowCancelledError(f"Show {hold.show_id} has been cancelled by the venue.")

        self.expire_holds(hold.show_id, now)
        if hold.status == HoldStatus.EXPIRED:
            raise ValidationError(f"Hold {hold_id} expired at {hold.expires_at.isoformat()}.")
        if hold.status != HoldStatus.ACTIVE:
            raise ValidationError(f"Hold {hold_id} is not active (status={hold.status.value}).")

        hold.status = HoldStatus.CONVERTED
        self._active_holds_by_show[hold.show_id].discard(hold_id)
        for seat_id in hold.seat_ids:
            self._held_seats[hold.show_id].pop(seat_id, None)
            self._booked_seats[hold.show_id].add(seat_id)
        return hold

    def release_booked_seats(self, show_id: str, seat_ids: list[str]) -> None:
        """Return booked seats to AVAILABLE upon user booking cancellation."""
        booked = self._booked_seats.get(show_id)
        if booked is None:
            raise NotFoundError(f"Show {show_id} not found.")
        for seat_id in seat_ids:
            booked.discard(seat_id)

    def cancel_all_holds_for_show(self, show_id: str) -> list[SeatHold]:
        """Cancel all active holds when a show is cancelled by the venue."""
        cancelled: list[SeatHold] = []
        for hold_id in list(self._active_holds_by_show.get(show_id, set())):
            hold = self.holds[hold_id]
            hold.status = HoldStatus.CANCELLED_BY_VENUE
            self._active_holds_by_show[show_id].discard(hold_id)
            for seat_id in hold.seat_ids:
                self._held_seats[show_id].pop(seat_id, None)
            cancelled.append(hold)
        return cancelled

    def seat_status_map(self, show_id: str, now: datetime) -> dict[str, SeatStatus]:
        """Return current SeatStatus for every seat on the show's screen after expiry."""
        screen = self.get_show_screen(show_id)
        self.expire_holds(show_id, now)
        booked = self._booked_seats[show_id]
        held = self._held_seats[show_id]

        result: dict[str, SeatStatus] = {}
        for seat_id in screen.all_seat_ids():
            if seat_id in booked:
                result[seat_id] = SeatStatus.BOOKED
            elif seat_id in held:
                result[seat_id] = SeatStatus.HELD
            else:
                result[seat_id] = SeatStatus.AVAILABLE
        return result
