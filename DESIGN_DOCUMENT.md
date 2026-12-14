# PS-040 · Design Document: Cinema & Event Ticketing Back-End

**Project:** Multiplex Cinema & Event Ticketing with Seat Holds and Dynamic Pricing  
**Repository:** `AI-033-PS-040`  
**Language:** Python 3.10+ (Standard Library + `pytest` for testing)  
**Interface:** Command-file driven CLI (no UI)

---

## 1. Glossary of Terms

| Term | Definition |
| :--- | :--- |
| **Venue** | A multiplex location identified by `venue_id` and `name`, containing one or more `Screen`s. |
| **Screen** | An auditorium inside a `Venue` with a fixed rectangular/ragged seat map of `Row`s. |
| **Row** | A labelled row (`A`, `B`, ...) on a `Screen` belonging to a single `SeatTier` (`RECLINER`, `PRIME`, or `CLASSIC`) with numbered seats `1..N`. |
| **Seat** | An addressable seat (`<RowLabel><ColNumber>`, e.g., `A1`, `C4`) on a `Screen` within a `Show`. |
| **Seat Tier** | Pricing & comfort category of a seat: `RECLINER`, `PRIME`, or `CLASSIC`. |
| **Show** | A scheduled screening of a title on a `Screen` with `start_time`, `release_date`, `rating` (`U`, `UA`, `A`), and per-tier base prices. |
| **Opening-Day Show** | A show whose `start_time` date equals the movie's `release_date` (or explicitly flagged `is_opening_day`). |
| **Weekday Matinee** | A show starting strictly before `12:00` on Monday through Friday. |
| **Occupancy** | Percentage of total screen seats that are currently `BOOKED` or actively `HELD` at the moment a hold is created. |
| **Seat Hold** | A temporary 8-minute reservation of `1..10` seats for a user on a show, locking occupancy pricing at hold creation time. |
| **Single-Gap Rule** | Validation constraint prohibiting a hold from leaving a single isolated `AVAILABLE` seat between the hold and a row edge or another occupied seat. |
| **Ticket Price (Net)** | Per-ticket price after dynamic occupancy multiplier, time-to-show adjustment, promotional offer (`GROUP` / `MATINEE`), and loyalty discount, excluding GST and fees. |
| **Entertainment GST** | Tax evaluated per ticket after adjustments (`12%` if `<= Rs 100`, `18%` if `> Rs 100`). |
| **Convenience Fee** | Platform service charge (`Rs 30` each for tickets 1–2, `Rs 25` each for tickets 3+), plus `18%` GST on the fee. |
| **Loyalty Points** | User rewards earned at `1 point per Rs 10` of net ticket price; `100 points` redeem `Rs 50` off (max `50%` of ticket price). |
| **Booking** | A confirmed, paid conversion of an active `SeatHold`, producing an itemized `Invoice`. |
| **Venue Cancellation** | Cancellation of an entire `Show` by the multiplex, triggering 100% refunds (including fees) and `2x` loyalty points. |

---

## 2. Module Ownership

Work is partitioned into three cohesive modules for independent ownership and viva evaluation:

| Module | Owner | Files Owned | Responsibilities |
| :--- | :--- | :--- | :--- |
| **Module 1: Venue, Seat Map & Hold Engine** | Team Member 1 *(assign name)* | `ticketing/models.py`, `ticketing/seat_validator.py`, `ticketing/hold_engine.py` | Domain entities, venue/screen/show setup, BR-01 hold lifecycle & expiry, BR-02 contiguity & single-gap rule, BR-12 RECLINER re-hold occupancy cache |
| **Module 2: Pricing, Offers, Tax & Loyalty** | Team Member 2 *(assign name)* | `ticketing/pricing.py`, `ticketing/loyalty.py` | BR-03 dynamic multiplier, BR-04 time-to-show vs opening day, BR-05 convenience fee + GST, BR-06 entertainment GST slabs, BR-07 group vs BR-08 matinee non-stacking, BR-09 loyalty earn/redeem/reversal |
| **Module 3: Bookings, Refunds, Reporting & CLI** | Team Member 3 *(assign name)* | `ticketing/booking_service.py`, `ticketing/reporting.py`, `ticketing/command_runner.py`, `ticketing/__main__.py` | BR-11 age check, booking confirmation, BR-10 user & venue cancellations, itemized invoices, occupancy reports, command-file runner |

---

## 3. Class Diagram

```mermaid
classDiagram
    class Venue {
        +str venue_id
        +str name
        +dict~str, Screen~ screens
    }
    class Screen {
        +str screen_id
        +str name
        +list~SeatRow~ rows
        +total_seats() int
    }
    class SeatRow {
        +str label
        +SeatTier tier
        +int seat_count
    }
    class Show {
        +str show_id
        +str title
        +str venue_id
        +str screen_id
        +datetime start_time
        +date release_date
        +str rating
        +dict~SeatTier, Decimal~ base_prices
        +bool cancelled_by_venue
    }
    class SeatHold {
        +str hold_id
        +str show_id
        +str user_id
        +list~str~ seat_ids
        +datetime created_at
        +datetime expires_at
        +HoldStatus status
        +Decimal occupancy_pct
        +dict~str, Decimal~ seat_multipliers
    }
    class Booking {
        +str booking_id
        +str hold_id
        +str show_id
        +str user_id
        +list~str~ seat_ids
        +list~int~ holder_ages
        +Invoice invoice
        +BookingStatus status
        +datetime booked_at
    }
    class Invoice {
        +list~TicketPriceBreakup~ tickets
        +Decimal net_ticket_total
        +Decimal entertainment_gst_total
        +Decimal convenience_fee
        +Decimal fee_gst
        +Decimal grand_total
        +int points_redeemed
        +int points_earned
    }
    class LoyaltyLedger {
        +dict~str, int~ balances
        +earn(user_id, net_ticket_total) int
        +redeem(user_id, requested_pts, max_discount) tuple
        +reverse(user_id, points) void
    }

    Venue "1" *-- "*" Screen
    Screen "1" *-- "*" SeatRow
    Show --> Screen : scheduled_on
    SeatHold --> Show : reserves_on
    Booking --> SeatHold : converts_from
    Booking "1" *-- "1" Invoice
    Booking --> LoyaltyLedger : updates
```

---

## 4. State Diagram (Show Seat & Hold Lifecycle)

```mermaid
stateDiagram-v2
    [*] --> AVAILABLE : Show created
    AVAILABLE --> HELD : HOLD (BR-01, BR-02 pass)
    HELD --> AVAILABLE : TTL >= 8 min expires (BR-01)
    HELD --> AVAILABLE : User releases or creates 2nd hold (BR-01)
    HELD --> BOOKED : CONFIRM_BOOKING (BR-11 age pass, paid)
    BOOKED --> AVAILABLE : USER_CANCEL (BR-10 refund calc)
    HELD --> RELEASED_VENUE_CANCEL : CANCEL_SHOW_BY_VENUE
    BOOKED --> REFUNDED_VENUE_CANCEL : CANCEL_SHOW_BY_VENUE (100% + 2x pts)
```

---

## 5. Business-Rule Register

| Rule ID | Name | Specification & Implementation Summary |
| :--- | :--- | :--- |
| **BR-01** | Seat Hold & Expiry | Max `10` seats per user per show; TTL = `8 minutes`. A valid second hold by the same user on the same show cancels the first. Held seats are unavailable to others; once `now >= expires_at`, holds auto-release. |
| **BR-02** | Contiguity & Single-Gap | Holds of `2..4` seats must be contiguous in a single row. No hold may leave a single isolated `AVAILABLE` seat between any newly held seat and a row edge or another occupied (`BOOKED`/`HELD`) seat. |
| **BR-03** | Dynamic Occupancy Pricing | Base price multiplier by occupancy at hold time: `< 50%` -> `1.00x`; `50%..79.99%` -> `1.15x`; `>= 80%` -> `1.30x`. Frozen on the hold. |
| **BR-04** | Time-to-Show & Opening-Day | Within `2 hours` of show start -> `10%` off `CLASSIC` only. Opening-day show (`start_time.date() == release_date`) -> `+20%` on all tiers. Never combine; opening-day wins. |
| **BR-05** | Convenience Fee & GST | `Rs 30` per ticket for up to `2` tickets, `Rs 25` per ticket beyond `2`, plus `18%` GST on the convenience fee. |
| **BR-06** | Entertainment GST | `12%` per ticket when adjusted ticket price `<= Rs 100`; `18%` when `> Rs 100`. Evaluated per ticket after adjustments and before fees. |
| **BR-07** | Group Offer | `>= 6` seats in one booking -> `10%` off ticket price (after dynamic & time adjustments). Does not stack with weekday matinee; higher total discount wins. |
| **BR-08** | Weekday Matinee | Shows starting before `12:00` Monday–Friday -> `Rs 50` off `CLASSIC` and `PRIME` tickets. |
| **BR-09** | Loyalty Points | Earn `1 point` per `Rs 10` of net ticket price (excluding fees & GST). `100 points` redeem `Rs 50` (`Rs 0.50/pt`), capped at `50%` of pre-loyalty ticket price. Points earned on a cancelled booking are reversed. |
| **BR-10** | Cancellation & Venue Refund | User cancel: `> 4h` before show -> `75%` of ticket price (fees non-refundable); `2–4h` (inclusive) -> `50%`; `< 2h` -> `0%`. Venue cancel -> `100%` of grand total (including fees) + `2x` loyalty points. |
| **BR-11** | Age Restriction | `A`-rated shows require supplied ages for every ticket holder with all ages `>= 18`; any underage holder rejects the booking. |
| **BR-12** | RECLINER Re-Hold Occupancy | If a held `RECLINER` seat is released (expiry or explicit/replacement release) and re-held within `60 seconds` by another user, that seat retains the first hold's frozen occupancy multiplier. |

---

## 6. Pricing Pipeline Order

For each ticket $i$ in a booking of $N$ seats:

1. **Base Price** ($B_i$): Tier price on `Show`.
2. **Dynamic Occupancy Price** ($D_i$): $B_i \times M_i$, where $M_i \in \{1.00, 1.15, 1.30\}$ (frozen at hold time, or BR-12 carry-over).
3. **Time-to-Show Price** ($T_i$):
   - If opening day: $D_i \times 1.20$
   - Else if $\le 2\text{ hours}$ to show and `CLASSIC`: $D_i \times 0.90$
   - Else: $D_i$
4. **Offer Discount** ($O_i$): Compare total booking `GROUP` discount ($\ge 6$ seats: $10\%$ of $T_i$) vs total booking `MATINEE` discount (Mon–Fri $<12:00$: `Rs 50` on `CLASSIC`/`PRIME`); higher total discount wins. Post-offer price $P_i = T_i - O_i$.
5. **Loyalty Redemption** ($L_i$): Total redemption capped at $50\%$ of $\sum P_i$, allocated proportionally across tickets. Net ticket price $N_i = P_i - L_i$.
6. **Entertainment GST** ($G_i$): $N_i \times 0.12$ if $N_i \le 100$, else $N_i \times 0.18$.
7. **Convenience Fee + Fee GST**: $\text{Fee} = 30 \cdot \min(N, 2) + 25 \cdot \max(0, N - 2)$; $\text{FeeGST} = \text{Fee} \times 0.18$.
8. **Grand Total**: $\sum (N_i + G_i) + \text{Fee} + \text{FeeGST}$.

---

## 7. Explicit Edge-Case Matrix

| Edge Case | Expected Behaviour | Rule(s) |
| :--- | :--- | :--- |
| Hold of 3 seats leaving 1 empty seat at row edge | Rejected with `SingleGapViolationError` | BR-02 |
| Occupancy exactly `50.0%` at hold time | Dynamic multiplier = `1.15x` (`50–79%` bracket) | BR-03 |
| Ticket price exactly `Rs 100.00` after dynamic pricing | Entertainment GST = `12%` (`<= Rs 100`) | BR-06 |
| Opening-day show starting in 90 minutes | Only `+20%` opening-day applies; `10%` CLASSIC discount suppressed | BR-04 |
| Booking of 6 seats on a weekday matinee | Both eligible; total discount compared and higher single offer applied | BR-07, BR-08 |
| Loyalty redemption exceeding `50%` cap | Redeemed points & discount clamped to exact `50%` of ticket subtotal | BR-09 |
| Cancellation at exactly `4 hours` before show | Falls in `2–4 hours` inclusive bracket -> `50%` refund | BR-10 |
| Second hold by same user with `10s` left on first hold | First hold cancelled atomically; second hold created with fresh `8 min` TTL | BR-01 |
| `RECLINER` released and re-held by another user within 60s | New hold inherits first hold's frozen occupancy multiplier for that seat | BR-12 |
