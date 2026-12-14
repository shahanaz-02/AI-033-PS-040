"""Module 2: Loyalty points ledger (BR-09)."""

from __future__ import annotations

from decimal import Decimal, ROUND_DOWN

from ticketing.models import ValidationError, round_money


POINTS_EARN_DIVISOR = Decimal("10.00")
RUPEES_PER_POINT = Decimal("0.50")  # 100 points = Rs 50
MAX_REDEMPTION_SHARE = Decimal("0.50")


class LoyaltyLedger:
    """Tracks per-user loyalty points balance, earning, redemption, and reversal."""

    def __init__(self) -> None:
        self._balances: dict[str, int] = {}

    def get_balance(self, user_id: str) -> int:
        return self._balances.get(user_id, 0)

    def credit_points(self, user_id: str, points: int) -> int:
        """Credit `points` to a user and return updated balance."""
        if points < 0:
            raise ValidationError("Points to credit cannot be negative.")
        self._balances[user_id] = self.get_balance(user_id) + points
        return self._balances[user_id]

    @staticmethod
    def calculate_earn_points(net_ticket_total: Decimal) -> int:
        """BR-09: 1 point per Rs 10 of net ticket price (excluding fees and GST)."""
        if net_ticket_total <= Decimal("0.00"):
            return 0
        return int(net_ticket_total // POINTS_EARN_DIVISOR)

    def earn(self, user_id: str, net_ticket_total: Decimal) -> int:
        """Award earned points for a confirmed booking and return points earned."""
        earned = self.calculate_earn_points(net_ticket_total)
        if earned > 0:
            self._balances[user_id] = self.get_balance(user_id) + earned
        return earned

    def redeem(
        self,
        user_id: str,
        requested_points: int,
        post_offer_ticket_total: Decimal,
    ) -> tuple[int, Decimal]:
        """Redeem points up to balance and 50% of post-offer ticket total (BR-09)."""
        if requested_points < 0:
            raise ValidationError("Requested loyalty points cannot be negative.")
        if requested_points == 0 or post_offer_ticket_total <= Decimal("0.00"):
            return 0, Decimal("0.00")

        available = max(0, self.get_balance(user_id))
        if available == 0:
            return 0, Decimal("0.00")

        # 50% cap rounded down to 0.01 so redemption never exceeds 50% of ticket price.
        max_discount = (post_offer_ticket_total * MAX_REDEMPTION_SHARE).quantize(
            Decimal("0.01"), rounding=ROUND_DOWN
        )
        max_points_by_cap = int(max_discount / RUPEES_PER_POINT)
        actual_points = min(requested_points, available, max_points_by_cap)
        if actual_points <= 0:
            return 0, Decimal("0.00")

        discount = round_money(Decimal(actual_points) * RUPEES_PER_POINT)
        self._balances[user_id] = self.get_balance(user_id) - actual_points
        return actual_points, discount

    def reverse(self, user_id: str, points: int) -> int:
        """Reverse previously earned points on user-initiated cancellation (BR-09)."""
        if points < 0:
            raise ValidationError("Points to reverse cannot be negative.")
        self._balances[user_id] = self.get_balance(user_id) - points
        return self._balances[user_id]
