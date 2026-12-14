"""Module 1: Domain models, enums, exceptions, and monetary helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum


TWO_PLACES = Decimal("0.01")


def round_money(value: Decimal) -> Decimal:
    """Round a Decimal currency value to 2 decimal places using HALF_UP."""
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


class TicketingError(Exception):
    """Base exception for all ticketing domain errors."""


class ValidationError(TicketingError):
    """Raised when input arguments or state transitions are invalid."""


class NotFoundError(TicketingError):
    """Raised when a venue, screen, show, hold, or booking does not exist."""


class HoldLimitError(ValidationError):
    """Raised when a hold violates BR-01 seat count limits (1..10)."""


class SeatUnavailableError(ValidationError):
    """Raised when one or more requested seats are already held or booked."""


class ContiguityViolationError(ValidationError):
    """Raised when a hold of 2-4 seats is not contiguous in one row (BR-02)."""


class SingleGapViolationError(ValidationError):
    """Raised when a hold leaves a single isolated empty seat (BR-02)."""


class AgeRestrictionError(ValidationError):
    """Raised when an A-rated show booking has underage or missing ages (BR-11)."""


class ShowCancelledError(ValidationError):
    """Raised when attempting actions on a venue-cancelled show."""


class SeatTier(str, Enum):
    RECLINER = "RECLINER"
    PRIME = "PRIME"
    CLASSIC = "CLASSIC"


class SeatStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    HELD = "HELD"
    BOOKED = "BOOKED"


class HoldStatus(str, Enum):
    ACTIVE = "ACTIVE"
    CONVERTED = "CONVERTED"
    RELEASED = "RELEASED"
    EXPIRED = "EXPIRED"
    CANCELLED_BY_VENUE = "CANCELLED_BY_VENUE"


class BookingStatus(str, Enum):
    CONFIRMED = "CONFIRMED"
    CANCELLED_BY_USER = "CANCELLED_BY_USER"
    CANCELLED_BY_VENUE = "CANCELLED_BY_VENUE"


class ShowRating(str, Enum):
    U = "U"
    UA = "UA"
    A = "A"


@dataclass(frozen=True)
class SeatRow:
    """Represents a single row of seats belonging to one tier."""

    label: str
    tier: SeatTier
    seat_count: int

    def __post_init__(self) -> None:
        if not self.label or not self.label.strip():
            raise ValidationError("Row label cannot be empty.")
        if self.seat_count < 1:
            raise ValidationError(f"Row {self.label} must have at least 1 seat.")

    def seat_ids(self) -> list[str]:
        return [f"{self.label}{col}" for col in range(1, self.seat_count + 1)]


@dataclass
class Screen:
    """Represents a multiplex auditorium screen with ordered seat rows."""

    screen_id: str
    name: str
    rows: list[SeatRow]

    def __post_init__(self) -> None:
        if not self.rows:
            raise ValidationError(f"Screen {self.screen_id} must have at least one row.")
        seen_labels: set[str] = set()
        for row in self.rows:
            if row.label in seen_labels:
                raise ValidationError(f"Duplicate row label {row.label} in screen {self.screen_id}.")
            seen_labels.add(row.label)
        self._seat_lookup: dict[str, tuple[SeatRow, int]] = {
            f"{row.label}{col}": (row, col)
            for row in self.rows
            for col in range(1, row.seat_count + 1)
        }

    def total_seats(self) -> int:
        return sum(row.seat_count for row in self.rows)

    def seat_info(self, seat_id: str) -> tuple[SeatRow, int]:
        if seat_id not in self._seat_lookup:
            raise ValidationError(f"Seat {seat_id} does not exist on screen {self.screen_id}.")
        return self._seat_lookup[seat_id]

    def all_seat_ids(self) -> list[str]:
        return list(self._seat_lookup.keys())


@dataclass
class Venue:
    """Represents a multiplex venue containing screens."""

    venue_id: str
    name: str
    screens: dict[str, Screen] = field(default_factory=dict)

    def add_screen(self, screen: Screen) -> None:
        if screen.screen_id in self.screens:
            raise ValidationError(f"Screen {screen.screen_id} already exists in venue {self.venue_id}.")
        self.screens[screen.screen_id] = screen


@dataclass
class Show:
    """Represents a scheduled screening of a movie or event."""

    show_id: str
    title: str
    venue_id: str
    screen_id: str
    start_time: datetime
    release_date: date
    rating: ShowRating
    base_prices: dict[SeatTier, Decimal]
    cancelled_by_venue: bool = False

    def is_opening_day(self) -> bool:
        return self.start_time.date() == self.release_date

    def is_weekday_matinee(self) -> bool:
        return self.start_time.weekday() < 5 and self.start_time.hour < 12


@dataclass
class SeatHold:
    """Represents a temporary seat hold with frozen occupancy pricing."""

    hold_id: str
    show_id: str
    user_id: str
    seat_ids: list[str]
    created_at: datetime
    expires_at: datetime
    occupancy_pct: Decimal
    base_multiplier: Decimal
    seat_multipliers: dict[str, Decimal]
    status: HoldStatus = HoldStatus.ACTIVE


@dataclass(frozen=True)
class ReholdRecord:
    """Tracks recently released RECLINER seats for BR-12 re-hold occupancy freeze."""

    seat_id: str
    released_at: datetime
    user_id: str
    frozen_multiplier: Decimal
    frozen_occupancy_pct: Decimal


@dataclass(frozen=True)
class TicketPriceBreakup:
    """Itemized per-ticket price breakup for auditability."""

    seat_id: str
    tier: SeatTier
    base_price: Decimal
    occupancy_multiplier: Decimal
    dynamic_price: Decimal
    time_adjustment_label: str
    time_adjusted_price: Decimal
    offer_label: str
    offer_discount: Decimal
    post_offer_price: Decimal
    loyalty_discount: Decimal
    net_ticket_price: Decimal
    gst_rate: Decimal
    gst_amount: Decimal
    ticket_total_with_gst: Decimal


@dataclass(frozen=True)
class Invoice:
    """Full booking invoice containing per-ticket breakups, fees, GST, and loyalty."""

    booking_id: str
    show_id: str
    user_id: str
    tickets: list[TicketPriceBreakup]
    applied_offer: str
    net_ticket_total: Decimal
    entertainment_gst_total: Decimal
    convenience_fee: Decimal
    fee_gst: Decimal
    grand_total: Decimal
    points_redeemed: int
    points_earned: int


@dataclass
class Booking:
    """Represents a confirmed or cancelled booking converted from a SeatHold."""

    booking_id: str
    hold_id: str
    show_id: str
    user_id: str
    seat_ids: list[str]
    holder_ages: list[int]
    invoice: Invoice
    booked_at: datetime
    status: BookingStatus = BookingStatus.CONFIRMED
    cancelled_at: datetime | None = None
    refund_amount: Decimal = Decimal("0.00")
    cancellation_reason: str | None = None


@dataclass(frozen=True)
class CancellationSummary:
    """Result of cancelling a booking by user or by venue."""

    booking_id: str
    show_id: str
    user_id: str
    cancelled_by_venue: bool
    refund_pct: Decimal
    refund_amount: Decimal
    points_reversed: int
    bonus_points_credited: int
