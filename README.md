# PS-040 · Cinema & Event Ticketing Back-End

Command-file driven ticketing back-end for a multiplex cinema chain supporting tiered seating (`RECLINER`, `PRIME`, `CLASSIC`), 8-minute seat holds with contiguity & single-gap validation, dynamic occupancy & time-to-show pricing, non-stacking offers, loyalty points, entertainment GST & convenience fees, and time-based / venue cancellations.

---

## Project Structure

```text
AI-033-PS-040/
├── README.md
├── DESIGN_DOCUMENT.md          # Glossary, class/state diagrams, BR-01..BR-12 register, module ownership
├── DECISION_LOG.md             # 14 concise architectural and edge-case decisions
├── pyproject.toml              # Pytest configuration
├── ticketing/
│   ├── __init__.py
│   ├── __main__.py             # CLI entrypoint (`python -m ticketing <command_file>`)
│   ├── models.py               # Module 1: Domain models, enums, exceptions, Decimal rounding
│   ├── seat_validator.py       # Module 1: BR-02 contiguity (2-4 seats) & single-gap rule
│   ├── hold_engine.py          # Module 1: BR-01, BR-03, BR-12 hold lifecycle & occupancy freeze
│   ├── pricing.py              # Module 2: BR-03..BR-08 dynamic, time-to-show, offers, GST, fees
│   ├── loyalty.py              # Module 2: BR-09 loyalty earn, 50%-capped redeem, reversal
│   ├── booking_service.py      # Module 3: BR-10, BR-11 booking confirmation & cancellations
│   ├── reporting.py            # Module 3: Box-office itemized invoices & show occupancy reports
│   └── command_runner.py       # Module 3: Command-file parser & deterministic runner
├── sample_data/
│   └── weekend_commands.txt    # 2 venues x 3 screens, 12 shows, 15 expiries, 8 cancellations, 45 bookings
└── tests/
    ├── test_holds_and_seats.py
    ├── test_pricing_and_offers.py
    ├── test_bookings_and_cancel.py
    └── test_command_runner.py
```

---

## Prerequisites

- **Python 3.10+** (verified on Python 3.13.7; zero third-party runtime dependencies)
- **pytest** (for running the automated test suite)

---

## How to Run

### 1. Execute the Sample Weekend Command File

```bash
python -m ticketing sample_data/weekend_commands.txt
```

This runs 2 venues × 3 screens each, 12 weekend shows, 153 commands including 45 confirmed bookings, 15 hold expiries, 8 cancellations (including 1 venue show cancellation), itemized invoices, and 6 show occupancy reports.

### 2. Run the Automated Test Suite (Single Command)

```bash
pytest -v
```

---

## Command-File Reference

| Command | Arguments | Description |
| :--- | :--- | :--- |
| `ADD_VENUE` | `<venue_id> "<name>"` | Register a multiplex venue |
| `ADD_SCREEN` | `<venue_id> <screen_id> "<name>" <row_spec>` | Add screen (`LABEL:TIER:COUNT,...`) |
| `ADD_SHOW` | `<show_id> <venue_id> <screen_id> "<title>" <start_iso> <release_iso> <rating> <rec> <pri> <cla>` | Schedule a show |
| `CREDIT_POINTS` | `<user_id> <points>` | Seed loyalty points balance |
| `HOLD` | `<ts_iso> <show_id> <user_id> <s1,s2,...>` | Hold 1–10 seats for 8 min (BR-01, BR-02, BR-03, BR-12) |
| `RELEASE_HOLD` | `<ts_iso> <hold_id>` | Explicitly release an active hold |
| `CONFIRM_BOOKING` | `<ts_iso> <hold_id> [ages=a1,a2] [redeem=pts]` | Convert hold to booking & invoice (BR-04..BR-11) |
| `CANCEL_BOOKING` | `<ts_iso> <booking_id>` | User cancellation with time-based refund (BR-10) |
| `CANCEL_SHOW` | `<ts_iso> <show_id>` | Venue show cancellation: 100% refund + 2x points (BR-10) |
| `ADVANCE_TIME` | `<ts_iso>` | Advance clock and expire elapsed holds |
| `PRINT_INVOICE` | `<booking_id>` | Print itemized box-office invoice |
| `SHOW_REPORT` | `<ts_iso> <show_id>` | Print occupancy metrics, revenue & ASCII seat map |
| `LOYALTY_BALANCE` | `<user_id>` | Print user loyalty points balance |

---

## Business Rules Implemented

All 12 business rules (`BR-01` through `BR-12`) and all 8 brief edge cases are documented in [DESIGN_DOCUMENT.md](DESIGN_DOCUMENT.md), justified in [DECISION_LOG.md](DECISION_LOG.md), and verified by `pytest`.
