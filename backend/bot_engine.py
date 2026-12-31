from dataclasses import dataclass
from typing import Literal

Side = Literal["buy", "sell"]
Direction = Literal["long", "short", "neutral"]


@dataclass(frozen=True)
class PlannedOrder:
    level_index: int
    side: Side
    price: float
    size: int
    reduce_only: bool
    post_only: bool = True


def plan_initial_orders(
    levels: list[float],
    mark_price: float,
    direction: Direction,
    contracts_per_grid: int,
    open_initial_position: bool = False,
    orders_per_side: int = 0,
) -> tuple[list[PlannedOrder], int]:
    """Plan initial grid orders and optional initial market position size (Spec §2 & §3).

    - Keeps the level NEAREST to mark_price empty, so there are exactly N live orders:
      buys strictly below that empty level index, sells strictly above it.
    - Long:  instant buy q * len(sell_levels), post-only buys below, reduce-only sells above.
    - Short: instant sell q * len(buy_levels), post-only sells above, reduce-only buys below.
    - Neutral: NO initial position, buys below, sells above.
    - Optional `orders_per_side > 0`: cap initial placed orders to nearest K per side
      (while `initial_signed_qty` still covers the intended profit side or capped side).
    - Never place two orders on the same level.
    """
    if not levels or mark_price <= 0 or contracts_per_grid <= 0:
        return [], 0

    # Keep the level nearest to current price empty (matches Excel ROUND((P-L)/gap, 0))
    empty_idx = min(range(len(levels)), key=lambda i: (abs(levels[i] - mark_price), i))
    below_indices = list(range(0, empty_idx))
    above_indices = list(range(empty_idx + 1, len(levels)))

    if orders_per_side and orders_per_side > 0:
        # Nearest K levels on each side
        placed_below = below_indices[-orders_per_side:]
        placed_above = above_indices[:orders_per_side]
    else:
        placed_below = below_indices
        placed_above = above_indices

    orders: list[PlannedOrder] = []
    used_levels: set[int] = set()
    initial_signed_qty = 0
    d = direction.lower()

    if d == "long":
        for idx in placed_below:
            orders.append(PlannedOrder(idx, "buy", levels[idx], contracts_per_grid, reduce_only=False, post_only=True))
            used_levels.add(idx)

        if open_initial_position and above_indices:
            initial_signed_qty = len(above_indices) * contracts_per_grid
            for idx in placed_above:
                if idx not in used_levels:
                    orders.append(PlannedOrder(idx, "sell", levels[idx], contracts_per_grid, reduce_only=True, post_only=True))
                    used_levels.add(idx)

    elif d == "short":
        for idx in placed_above:
            orders.append(PlannedOrder(idx, "sell", levels[idx], contracts_per_grid, reduce_only=False, post_only=True))
            used_levels.add(idx)

        if open_initial_position and below_indices:
            initial_signed_qty = -len(below_indices) * contracts_per_grid
            for idx in placed_below:
                if idx not in used_levels:
                    orders.append(PlannedOrder(idx, "buy", levels[idx], contracts_per_grid, reduce_only=True, post_only=True))
                    used_levels.add(idx)

    else:  # neutral
        for idx in placed_below:
            orders.append(PlannedOrder(idx, "buy", levels[idx], contracts_per_grid, reduce_only=False, post_only=True))
            used_levels.add(idx)
        for idx in placed_above:
            if idx not in used_levels:
                orders.append(PlannedOrder(idx, "sell", levels[idx], contracts_per_grid, reduce_only=False, post_only=True))
                used_levels.add(idx)

    return orders, initial_signed_qty


def next_order_after_fill(
    levels: list[float],
    filled_level_index: int,
    filled_side: Side,
    direction: Direction,
    filled_size: int,
    occupied_levels: set[int],
) -> PlannedOrder | None:
    """Compute the paired replacement order after a grid fill.

    Never places an order on an already-occupied level or outside [0, len(levels)-1].
    - Long: buy at i fills -> reduce-only sell at i+1. Sell at i fills -> buy at i-1.
    - Short: sell at i fills -> reduce-only buy at i-1. Buy at i fills -> sell at i+1.
    - Neutral: buy at i fills -> sell at i+1. Sell at i fills -> buy at i-1.
    """
    if filled_size <= 0 or not levels:
        return None

    side = filled_side.lower()
    d = direction.lower()

    if side == "buy":
        target_idx = filled_level_index + 1
        target_side: Side = "sell"
        reduce_only = (d == "long")
    else:
        target_idx = filled_level_index - 1
        target_side = "buy"
        reduce_only = (d == "short")

    if target_idx < 0 or target_idx >= len(levels):
        return None
    if target_idx in occupied_levels:
        return None

    return PlannedOrder(
        level_index=target_idx,
        side=target_side,
        price=levels[target_idx],
        size=filled_size,
        reduce_only=reduce_only,
        post_only=True,
    )


def apply_fill_to_position(
    position_size: int,
    entry_price: float,
    fill_side: Side,
    fill_price: float,
    fill_size: int,
    contract_value: float,
) -> tuple[int, float, float]:
    """Update signed position size, weighted average entry price, and realized PnL.

    Returns (new_position_size, new_entry_price, realized_pnl_delta).
    """
    cv = contract_value if contract_value > 0 else 1.0
    signed_qty = fill_size if fill_side.lower() == "buy" else -fill_size
    if signed_qty == 0:
        return position_size, entry_price, 0.0

    # Empty or same-direction addition
    if position_size == 0 or (position_size > 0 and signed_qty > 0) or (position_size < 0 and signed_qty < 0):
        new_pos = position_size + signed_qty
        if position_size == 0:
            new_entry = fill_price
        else:
            new_entry = (abs(position_size) * entry_price + abs(signed_qty) * fill_price) / abs(new_pos)
        return new_pos, new_entry, 0.0

    # Reducing / closing / flipping position
    closing_qty = min(abs(position_size), abs(signed_qty))
    if position_size > 0:
        realized = (fill_price - entry_price) * closing_qty * cv
    else:
        realized = (entry_price - fill_price) * closing_qty * cv

    new_pos = position_size + signed_qty
    if new_pos == 0:
        new_entry = 0.0
    elif (position_size > 0 and new_pos < 0) or (position_size < 0 and new_pos > 0):
        # Flipped across zero; remainder opens at fill_price
        new_entry = fill_price
    else:
        new_entry = entry_price

    return new_pos, new_entry, realized


def compute_unrealized_pnl(
    position_size: int,
    entry_price: float,
    mark_price: float,
    contract_value: float,
) -> float:
    if position_size == 0 or entry_price <= 0 or mark_price <= 0:
        return 0.0
    cv = contract_value if contract_value > 0 else 1.0
    return (mark_price - entry_price) * position_size * cv


def check_stop_loss_take_profit(
    direction: Direction,
    mark_price: float,
    stop_loss: float | None,
    take_profit: float | None,
) -> Literal["stop_loss", "take_profit", None]:
    if mark_price <= 0:
        return None
    d = direction.lower()
    if stop_loss and stop_loss > 0:
        if d == "long" and mark_price <= stop_loss:
            return "stop_loss"
        if d == "short" and mark_price >= stop_loss:
            return "stop_loss"
        if d == "neutral" and mark_price <= stop_loss:
            return "stop_loss"
    if take_profit and take_profit > 0:
        if d == "long" and mark_price >= take_profit:
            return "take_profit"
        if d == "short" and mark_price <= take_profit:
            return "take_profit"
        if d == "neutral" and mark_price >= take_profit:
            return "take_profit"
    return None
