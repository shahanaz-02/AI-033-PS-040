"""Module 2: Dynamic pricing, time-to-show, offers, GST, and convenience fees (BR-03..BR-08)."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from ticketing.loyalty import LoyaltyLedger
from ticketing.models import (
    Invoice,
    Screen,
    SeatHold,
    SeatTier,
    Show,
    TicketPriceBreakup,
    round_money,
)


WITHIN_2_HOURS = timedelta(hours=2)
OPENING_DAY_SURCHARGE = Decimal("1.20")
LAST_MINUTE_CLASSIC_FACTOR = Decimal("0.90")
GROUP_OFFER_MIN_SEATS = 6
GROUP_OFFER_RATE = Decimal("0.10")
MATINEE_DISCOUNT_AMOUNT = Decimal("50.00")

GST_LOW_THRESHOLD = Decimal("100.00")
GST_LOW_RATE = Decimal("0.12")
GST_HIGH_RATE = Decimal("0.18")

FEE_FIRST_TWO_RATE = Decimal("30.00")
FEE_BEYOND_TWO_RATE = Decimal("25.00")
FEE_GST_RATE = Decimal("0.18")


def compute_convenience_fee(ticket_count: int) -> tuple[Decimal, Decimal]:
    """BR-05: Rs 30/ticket up to 2 tickets, Rs 25/ticket beyond, plus 18% GST on fee."""
    if ticket_count <= 0:
        return Decimal("0.00"), Decimal("0.00")
    first_tier = min(ticket_count, 2)
    extra_tier = max(0, ticket_count - 2)
    fee = (Decimal(first_tier) * FEE_FIRST_TWO_RATE) + (
        Decimal(extra_tier) * FEE_BEYOND_TWO_RATE
    )
    fee = round_money(fee)
    fee_gst = round_money(fee * FEE_GST_RATE)
    return fee, fee_gst


def compute_entertainment_gst(net_ticket_price: Decimal) -> tuple[Decimal, Decimal]:
    """BR-06: 12% GST when ticket price <= Rs 100, else 18%."""
    rate = GST_LOW_RATE if net_ticket_price <= GST_LOW_THRESHOLD else GST_HIGH_RATE
    return rate, round_money(net_ticket_price * rate)


def _allocate_loyalty_discounts(
    post_offer_prices: list[Decimal], total_loyalty_discount: Decimal
) -> list[Decimal]:
    """Proportionally allocate total loyalty discount across tickets down to 0.01 precision."""
    if total_loyalty_discount <= Decimal("0.00"):
        return [Decimal("0.00")] * len(post_offer_prices)

    total_post_offer = sum(post_offer_prices, Decimal("0.00"))
    if total_post_offer <= Decimal("0.00"):
        return [Decimal("0.00")] * len(post_offer_prices)

    allocations: list[Decimal] = []
    allocated = Decimal("0.00")
    for idx, price in enumerate(post_offer_prices):
        if idx == len(post_offer_prices) - 1:
            share = total_loyalty_discount - allocated
        else:
            share = round_money((price / total_post_offer) * total_loyalty_discount)
        share = min(share, price)
        allocations.append(share)
        allocated += share

    # Adjust any rounding remainder on remaining headroom.
    diff = total_loyalty_discount - allocated
    if diff != Decimal("0.00"):
        for idx in range(len(allocations)):
            headroom = post_offer_prices[idx] - allocations[idx]
            if diff > Decimal("0.00") and headroom > Decimal("0.00"):
                add = min(diff, headroom)
                allocations[idx] += add
                diff -= add
            elif diff < Decimal("0.00") and allocations[idx] > Decimal("0.00"):
                sub = min(-diff, allocations[idx])
                allocations[idx] -= sub
                diff += sub
    return allocations


def build_invoice(
    booking_id: str,
    show: Show,
    screen: Screen,
    hold: SeatHold,
    loyalty: LoyaltyLedger,
    pricing_time: datetime,
    requested_points: int = 0,
) -> Invoice:
    """Compute complete per-ticket price breakup and booking invoice (BR-03..BR-09)."""
    within_2h = timedelta(0) <= (show.start_time - pricing_time) <= WITHIN_2_HOURS
    opening_day = show.is_opening_day()
    weekday_matinee = show.is_weekday_matinee()
    seat_count = len(hold.seat_ids)

    tiers: list[SeatTier] = []
    base_prices: list[Decimal] = []
    multipliers: list[Decimal] = []
    dynamic_prices: list[Decimal] = []
    time_labels: list[str] = []
    time_adj_prices: list[Decimal] = []

    for seat_id in hold.seat_ids:
        row, _ = screen.seat_info(seat_id)
        tier = row.tier
        base_price = show.base_prices[tier]
        mult = hold.seat_multipliers[seat_id]
        dyn_price = round_money(base_price * mult)

        # BR-04: Opening-day (+20% all tiers) overrides 2-hour last-minute (-10% CLASSIC).
        if opening_day:
            t_label = "OPENING_DAY(+20%)"
            t_price = round_money(dyn_price * OPENING_DAY_SURCHARGE)
        elif within_2h and tier == SeatTier.CLASSIC:
            t_label = "LAST_MINUTE(-10%)"
            t_price = round_money(dyn_price * LAST_MINUTE_CLASSIC_FACTOR)
        else:
            t_label = "NONE"
            t_price = dyn_price

        tiers.append(tier)
        base_prices.append(base_price)
        multipliers.append(mult)
        dynamic_prices.append(dyn_price)
        time_labels.append(t_label)
        time_adj_prices.append(t_price)

    # BR-07 & BR-08: Group offer vs Weekday Matinee (non-stacking; higher discount wins).
    group_discounts = [
        round_money(p * GROUP_OFFER_RATE) if seat_count >= GROUP_OFFER_MIN_SEATS else Decimal("0.00")
        for p in time_adj_prices
    ]
    matinee_discounts = [
        min(MATINEE_DISCOUNT_AMOUNT, p)
        if (weekday_matinee and tiers[idx] in (SeatTier.CLASSIC, SeatTier.PRIME))
        else Decimal("0.00")
        for idx, p in enumerate(time_adj_prices)
    ]

    total_group_disc = sum(group_discounts, Decimal("0.00"))
    total_matinee_disc = sum(matinee_discounts, Decimal("0.00"))

    if total_group_disc == Decimal("0.00") and total_matinee_disc == Decimal("0.00"):
        applied_offer = "NONE"
        chosen_discounts = [Decimal("0.00")] * seat_count
    elif total_group_disc >= total_matinee_disc:
        applied_offer = "GROUP_10%"
        chosen_discounts = group_discounts
    else:
        applied_offer = "WEEKDAY_MATINEE_RS50"
        chosen_discounts = matinee_discounts

    post_offer_prices = [
        time_adj_prices[idx] - chosen_discounts[idx] for idx in range(seat_count)
    ]
    post_offer_total = sum(post_offer_prices, Decimal("0.00"))

    # BR-09: Loyalty redemption capped at 50% of ticket total.
    points_redeemed, total_loyalty_discount = loyalty.redeem(
        hold.user_id, requested_points, post_offer_total
    )
    loyalty_allocs = _allocate_loyalty_discounts(post_offer_prices, total_loyalty_discount)

    ticket_breakups: list[TicketPriceBreakup] = []
    net_ticket_total = Decimal("0.00")
    entertainment_gst_total = Decimal("0.00")

    for idx, seat_id in enumerate(hold.seat_ids):
        net_price = post_offer_prices[idx] - loyalty_allocs[idx]
        gst_rate, gst_amount = compute_entertainment_gst(net_price)
        with_gst = net_price + gst_amount

        offer_label_for_seat = (
            applied_offer if chosen_discounts[idx] > Decimal("0.00") else "NONE"
        )
        ticket_breakups.append(
            TicketPriceBreakup(
                seat_id=seat_id,
                tier=tiers[idx],
                base_price=base_prices[idx],
                occupancy_multiplier=multipliers[idx],
                dynamic_price=dynamic_prices[idx],
                time_adjustment_label=time_labels[idx],
                time_adjusted_price=time_adj_prices[idx],
                offer_label=offer_label_for_seat,
                offer_discount=chosen_discounts[idx],
                post_offer_price=post_offer_prices[idx],
                loyalty_discount=loyalty_allocs[idx],
                net_ticket_price=net_price,
                gst_rate=gst_rate,
                gst_amount=gst_amount,
                ticket_total_with_gst=with_gst,
            )
        )
        net_ticket_total += net_price
        entertainment_gst_total += gst_amount

    conv_fee, fee_gst = compute_convenience_fee(seat_count)
    grand_total = net_ticket_total + entertainment_gst_total + conv_fee + fee_gst
    points_earned = loyalty.earn(hold.user_id, net_ticket_total)

    return Invoice(
        booking_id=booking_id,
        show_id=show.show_id,
        user_id=hold.user_id,
        tickets=ticket_breakups,
        applied_offer=applied_offer,
        net_ticket_total=net_ticket_total,
        entertainment_gst_total=entertainment_gst_total,
        convenience_fee=conv_fee,
        fee_gst=fee_gst,
        grand_total=grand_total,
        points_redeemed=points_redeemed,
        points_earned=points_earned,
    )
