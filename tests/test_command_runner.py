"""End-to-end integration tests for the command runner and sample weekend dataset."""

from pathlib import Path

from ticketing.__main__ import main
from ticketing.command_runner import TicketingSystem


SAMPLE_FILE = Path(__file__).resolve().parent.parent / "sample_data" / "weekend_commands.txt"


def test_sample_weekend_commands_end_to_end() -> None:
    lines = SAMPLE_FILE.read_text(encoding="utf-8").splitlines()
    system = TicketingSystem()
    result = system.execute_lines(lines)

    assert len(system.hold_engine.venues) == 2
    assert sum(len(v.screens) for v in system.hold_engine.venues.values()) == 6
    assert len(system.hold_engine.shows) == 12
    assert result.total_commands >= 90
    assert result.bookings_confirmed == 45
    assert result.expired_holds == 15
    assert result.cancellations == 8
    # Exactly 2 intentional edge-case rejections in sample data (underage A-rated + 3-seat single gap)
    assert result.rejected == 2

    joined = "\n".join(result.outputs)
    assert "BOOKING INVOICE: BKG-0001" in joined
    assert "SHOW OCCUPANCY REPORT: SH-01" in joined
    assert "SHOW OCCUPANCY REPORT: SH-11" in joined


def test_cli_main_exit_code(capsys) -> None:
    rc = main([str(SAMPLE_FILE)])
    assert rc == 0
    captured = capsys.readouterr()
    assert "SUMMARY:" in captured.out
    assert "bookings=45" in captured.out
