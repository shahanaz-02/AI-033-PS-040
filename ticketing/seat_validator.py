"""Module 1: Seat contiguity and single-gap validation (BR-02)."""

from __future__ import annotations

from collections import defaultdict

from ticketing.models import (
    ContiguityViolationError,
    HoldLimitError,
    Screen,
    SeatRow,
    SeatUnavailableError,
    SingleGapViolationError,
)


MAX_SEATS_PER_HOLD = 10


def validate_hold_seats(
    screen: Screen,
    requested_seat_ids: list[str],
    occupied_seats: set[str],
) -> None:
    """Validate seat count, availability, contiguity (2-4 seats), and single-gap rule."""
    if not requested_seat_ids:
        raise HoldLimitError("At least 1 seat must be requested for a hold.")
    if len(requested_seat_ids) > MAX_SEATS_PER_HOLD:
        raise HoldLimitError(
            f"Cannot hold {len(requested_seat_ids)} seats; maximum allowed per hold is {MAX_SEATS_PER_HOLD}."
        )
    if len(set(requested_seat_ids)) != len(requested_seat_ids):
        raise HoldLimitError("Duplicate seat IDs in hold request.")

    # Resolve all seats and group by row.
    by_row: dict[str, tuple[SeatRow, list[int]]] = {}
    for seat_id in requested_seat_ids:
        row, col = screen.seat_info(seat_id)
        if seat_id in occupied_seats:
            raise SeatUnavailableError(f"Seat {seat_id} is already held or booked.")
        if row.label not in by_row:
            by_row[row.label] = (row, [])
        by_row[row.label][1].append(col)

    # BR-02 Clause 1: holds of 2 to 4 seats must be contiguous in one row.
    if 2 <= len(requested_seat_ids) <= 4:
        if len(by_row) != 1:
            raise ContiguityViolationError(
                f"Hold of {len(requested_seat_ids)} seats must be in a single row (BR-02)."
            )
        _, cols = next(iter(by_row.values()))
        sorted_cols = sorted(cols)
        for idx in range(1, len(sorted_cols)):
            if sorted_cols[idx] != sorted_cols[idx - 1] + 1:
                raise ContiguityViolationError(
                    f"Hold of {len(requested_seat_ids)} seats must be contiguous in the row (BR-02)."
                )

    # BR-02 Clause 2: no hold may leave a single isolated empty seat between it
    # and a row edge or another occupied seat.
    occupied_by_row: dict[str, set[int]] = defaultdict(set)
    for occ_id in occupied_seats:
        occ_row, occ_col = screen.seat_info(occ_id)
        occupied_by_row[occ_row.label].add(occ_col)

    for row_label, (row, new_cols) in by_row.items():
        after_cols = occupied_by_row[row_label] | set(new_cols)
        for col in new_cols:
            # Check left neighbor
            left = col - 1
            if left >= 1 and left not in after_cols:
                if left - 1 < 1 or (left - 1) in after_cols:
                    raise SingleGapViolationError(
                        f"Hold leaves isolated empty seat {row_label}{left} (BR-02)."
                    )
            # Check right neighbor
            right = col + 1
            if right <= row.seat_count and right not in after_cols:
                if right + 1 > row.seat_count or (right + 1) in after_cols:
                    raise SingleGapViolationError(
                        f"Hold leaves isolated empty seat {row_label}{right} (BR-02)."
                    )
