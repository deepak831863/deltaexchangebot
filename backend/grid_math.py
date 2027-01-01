import math
import time
import uuid
from typing import Any


def tick_decimals(tick_size: float) -> int:
    if not tick_size or tick_size <= 0:
        return 4
    s = f"{tick_size:.10f}".rstrip("0")
    if "." not in s:
        return 0
    return len(s.split(".")[1])


def snap_price(price: float, tick_size: float) -> float:
    if not tick_size or tick_size <= 0:
        return round(price, 4)
    dec = tick_decimals(tick_size)
    snapped = round(price / tick_size) * tick_size
    return round(snapped, dec)


def format_price_str(price: float, tick_size: float) -> str:
    dec = tick_decimals(tick_size)
    return f"{snap_price(price, tick_size):.{dec}f}"


def linspace_levels(
    lower_price: float,
    upper_price: float,
    grid_count: int,
    tick_size: float = 0.01,
    spacing_type: str = "arithmetic",
) -> list[float]:
    """Generate grids + 1 price levels (arithmetic or geometric) snapped to tick_size."""
    if lower_price <= 0 or upper_price <= lower_price:
        raise ValueError("Invalid price range: lower_price must be > 0 and < upper_price")
    if grid_count < 2 or grid_count > 1000:
        raise ValueError("grid_count must be between 2 and 1000")

    if str(spacing_type).lower() == "geometric":
        ratio = (upper_price / lower_price) ** (1.0 / grid_count)
        return [snap_price(lower_price * (ratio ** i), tick_size) for i in range(grid_count + 1)]

    step = (upper_price - lower_price) / grid_count
    return [snap_price(lower_price + i * step, tick_size) for i in range(grid_count + 1)]


def profit_per_grid_pct(step: float, ref_price: float, maker_fee: float) -> float:
    """Net profit per grid = step / price - 2 * fee_rate (returned as percent)."""
    if ref_price <= 0:
        return 0.0
    return ((step / ref_price) - (2.0 * maker_fee)) * 100.0


def round_lot_size(contracts: int | float, min_size: int = 1, lot_step: int = 1) -> int:
    val = int(math.floor(float(contracts) / max(1, lot_step))) * max(1, lot_step)
    return max(min_size, val)


def calculate_required_margin(
    levels: list[float],
    contracts_per_grid: int,
    contract_value: float,
    leverage: int,
    direction: str = "long",
) -> float:
    """Minimum margin required to cover ALL levels from lower to upper.

    For 'hedged' (dual-side Long + Short at every level), multiplies by 2
    so both independent legs are fully funded.
    """
    if leverage <= 0:
        raise ValueError("leverage must be >= 1")
    cv = contract_value if contract_value > 0 else 1.0
    total_notional = sum(p * contracts_per_grid * cv for p in levels)
    side_multiplier = 2.0 if str(direction).lower() == "hedged" else 1.0
    return (total_notional * side_multiplier) / float(leverage)


def calculate_full_range_cost(
    levels: list[float],
    contracts_per_grid: int,
    contract_value: float,
    leverage: int,
    direction: str = "long",
) -> dict[str, float]:
    """Return full notional value & minimum required margin from lower to upper."""
    cv = contract_value if contract_value > 0 else 1.0
    single_notional = sum(p * contracts_per_grid * cv for p in levels)
    mult = 2.0 if str(direction).lower() == "hedged" else 1.0
    full_notional = single_notional * mult
    min_margin = full_notional / float(max(1, leverage))
    return {
        "single_side_notional": round(single_notional, 6),
        "full_range_notional": round(full_notional, 6),
        "min_required_margin": round(min_margin, 6),
        "side_multiplier": mult,
    }


def estimate_liquidation_price(
    entry_price: float,
    leverage: int,
    direction: str,
    maintenance_margin_pct: float = 0.5,
    extra_margin: float = 0.0,
    position_notional_qty: float = 0.0,
) -> float | None:
    """Isolated liquidation estimate (spec §6).

    Rough isolated formula:
      - Long:  (entry - margin / quantity) / (1 - mm)
      - Short: (entry + margin / quantity) / (1 + mm)
    Where margin = (entry * qty / leverage) + extra_margin (dynamic/reserved margin).
    """
    if entry_price <= 0 or leverage < 1:
        return None
    mm = max(0.0, maintenance_margin_pct) / 100.0
    d = direction.lower()
    if position_notional_qty > 0 and extra_margin > 0:
        margin = (entry_price * position_notional_qty) / float(leverage) + float(extra_margin)
        margin_per_unit = margin / float(position_notional_qty)
    else:
        margin_per_unit = entry_price / float(leverage)

    if d == "short":
        denom = 1.0 + mm
        return (entry_price + margin_per_unit) / denom
    # For long & neutral show conservative downside liquidation
    denom = max(0.01, 1.0 - mm)
    return max(0.0, (entry_price - margin_per_unit) / denom)


def nearest_level_index(levels: list[float], mark_price: float) -> int:
    """Return index of the grid level nearest to mark_price (kept empty per spec §2).

    Matches Excel: MIN(N, MAX(0, ROUND((P - L) / gap, 0))) for arithmetic grids
    and closest level for geometric grids.
    """
    if not levels:
        return 0
    return min(range(len(levels)), key=lambda i: (abs(levels[i] - mark_price), i))


def estimate_pionex_grid_launch(
    lower_price: float,
    upper_price: float,
    grid_count: int,
    mark_price: float,
    investment: float,
    leverage: int,
    direction: str = "long",
    spacing_type: str = "arithmetic",
    contract_value: float = 1.0,
    contracts_per_grid: int = 1,
    tick_size: float = 0.01,
    maker_fee: float = 0.0002,
    maintenance_margin_pct: float = 0.5,
    extra_margin: float = 0.0,
) -> dict[str, Any]:
    """Compute exact launch split matching the attached Excel Calculator & Spec §2–§6.

    Returns both:
      - proportional investment split (`estimate_margin_used`, `estimate_position_notional`, `estimate_coin_qty`)
      - fixed contract-per-grid split (`contract_instant_notional`, `contract_instant_margin`, `contract_instant_qty`)
      - pair net profit after BOTH maker fees & liquidation-in-range safety flag.
    """
    levels = linspace_levels(lower_price, upper_price, grid_count, tick_size, spacing_type=spacing_type)
    empty_idx = nearest_level_index(levels, mark_price)
    buy_levels = levels[:empty_idx]
    sell_levels = levels[empty_idx + 1:]
    b = len(buy_levels)
    a = len(sell_levels)
    sum_buys = sum(buy_levels)
    sum_sells = sum(sell_levels)
    cv = contract_value if contract_value > 0 else 1.0
    lev = max(1, int(leverage))
    d = direction.lower()

    # Spec §3 proportional investment formulas (exact match to Calculator sheet)
    if d == "long" and (a * mark_price + sum_buys) > 0:
        est_margin = (investment * a * mark_price) / (a * mark_price + sum_buys)
        est_position = est_margin * lev
        est_coin_qty = est_position / mark_price if mark_price > 0 else 0.0
    elif d == "short" and (b * mark_price + sum_sells) > 0:
        est_margin = (investment * b * mark_price) / (b * mark_price + sum_sells)
        est_position = est_margin * lev
        est_coin_qty = est_position / mark_price if mark_price > 0 else 0.0
    else:
        est_margin = 0.0
        est_position = 0.0
        est_coin_qty = 0.0

    # Spec §3 fixed contract-per-grid (1 contract/grid project rule)
    init_levels_count = a if d == "long" else (b if d == "short" else 0)
    contract_instant_qty = init_levels_count * max(1, int(contracts_per_grid))
    contract_instant_notional = contract_instant_qty * cv * mark_price
    contract_instant_margin = contract_instant_notional / float(lev)

    # Profit of one completed pair after BOTH maker fees (spec §4)
    min_pair_profit_pct = 0.0
    if len(levels) >= 2:
        pair_pcts = [
            ((levels[i + 1] - levels[i]) - (levels[i + 1] + levels[i]) * maker_fee) / max(1e-12, levels[i]) * 100.0
            for i in range(len(levels) - 1)
        ]
        min_pair_profit_pct = min(pair_pcts)

    qty_units = contract_instant_qty * cv
    liq_price = estimate_liquidation_price(
        mark_price,
        lev,
        "long" if d == "hedged" else d,
        maintenance_margin_pct=maintenance_margin_pct,
        extra_margin=extra_margin,
        position_notional_qty=qty_units if qty_units > 0 else 0.0,
    )
    liq_in_range = bool(
        liq_price is not None
        and d in ("long", "short")
        and lower_price <= liq_price <= upper_price
    )

    return {
        "levels": levels,
        "price_gap": round((upper_price - lower_price) / grid_count, 8) if spacing_type == "arithmetic" else None,
        "empty_level_index": empty_idx,
        "empty_level": levels[empty_idx],
        "buys_below": b,
        "sells_above": a,
        "sum_buy_prices": round(sum_buys, 6),
        "sum_sell_prices": round(sum_sells, 6),
        "estimate_margin_used": round(est_margin, 2),
        "estimate_position_notional": round(est_position, 2),
        "estimate_coin_qty": round(est_coin_qty, 6),
        "contract_instant_contracts": contract_instant_qty,
        "contract_instant_notional": round(contract_instant_notional, 4),
        "contract_instant_margin": round(contract_instant_margin, 4),
        "min_pair_profit_pct": round(min_pair_profit_pct, 4),
        "liquidation_price": round(liq_price, 6) if liq_price is not None else None,
        "liquidation_in_range": liq_in_range,
    }


def make_client_order_id(bot_id: str, level_index: int, side: str) -> str:
    """Generate unique Delta client_order_id starting with 'g' (max 32 chars)."""
    short_bot = bot_id.replace("-", "")[:8]
    s = "b" if side.lower() == "buy" else "s"
    nonce = uuid.uuid4().hex[:6]
    ts = int(time.time()) % 100000
    cid = f"g{short_bot}{level_index}{s}{ts}{nonce}"
    return cid[:32]


def is_bot_client_order_id(client_order_id: str | None) -> bool:
    return bool(client_order_id and str(client_order_id).startswith("g"))


def client_order_id_belongs_to_bot(
    client_order_id: str | None,
    bot_id: str,
    leg: str | None = None,
) -> bool:
    """Return True if a Delta client_order_id was created by the given bot.

    Matches all client_order_id formats:
      - Grid / Cross Margin / Moon: g<short8>...
      - DCA:                        gD<short7>...
      - Hedged L/S:                 gL<short8>... / gS<short8>...
    """
    if not client_order_id or not bot_id:
        return False
    cid = str(client_order_id)
    if not cid.startswith("g"):
        return False
    clean_id = bot_id.replace("-", "")
    short8 = clean_id[:8]
    short7 = clean_id[:7]
    if leg:
        lg = leg.upper()
        return cid.startswith(f"g{lg}{short8}") or cid.startswith(f"gA{lg}{short7}")
    return (
        cid.startswith(f"g{short8}")
        or cid.startswith(f"gD{short7}")
        or cid.startswith(f"gL{short8}")
        or cid.startswith(f"gS{short8}")
        or cid.startswith(f"gAN{short7}")
        or cid.startswith(f"gAL{short7}")
        or cid.startswith(f"gAS{short7}")
    )


def apply_slippage_price(
    price: float,
    side: str,
    slippage_pct: float,
    tick_size: float = 0.01,
) -> float:
    """Apply directional slippage tolerance to an order price, snapped to tick_size.

    - Buy orders shift UP: price * (1 + slippage_pct / 100)
    - Sell orders shift DOWN: price * (1 - slippage_pct / 100)
    """
    if price <= 0 or slippage_pct <= 0:
        return snap_price(max(0.0, price), tick_size)
    factor = max(0.0, float(slippage_pct)) / 100.0
    if side.lower() == "buy":
        adjusted = price * (1.0 + factor)
    else:
        adjusted = max(tick_size, price * (1.0 - factor))
    return snap_price(adjusted, tick_size)


def calculate_slippage_cost(
    expected_price: float,
    actual_price: float,
    side: str,
    size: int,
    contract_value: float = 1.0,
) -> float:
    """Return adverse slippage cost in quote currency (>= 0 when fill is worse than expected)."""
    cv = contract_value if contract_value > 0 else 1.0
    if side.lower() == "buy":
        return (actual_price - expected_price) * size * cv
    return (expected_price - actual_price) * size * cv


def validate_grid_config(
    lower_price: float,
    upper_price: float,
    grid_count: int,
    contracts_per_grid: int,
    leverage: int,
    max_leverage: int,
    investment: float,
    available_balance: float,
    tick_size: float,
    contract_value: float,
    min_size: int = 1,
    direction: str = "long",
    spacing_type: str = "arithmetic",
    allow_queue_insufficient: bool = False,
    maker_fee: float = 0.0,
    mark_price: float = 0.0,
    maintenance_margin_pct: float = 0.5,
    extra_margin: float = 0.0,
    enforce_spec_guards: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    if lower_price <= 0 or upper_price <= lower_price:
        errors.append("Lowest price must be > 0 and less than highest price.")
    if grid_count < 2 or grid_count > 1000:
        errors.append("Number of grids must be between 2 and 1000.")
    if contracts_per_grid < min_size:
        errors.append(f"Contracts per grid must be at least {min_size}.")
    if leverage < 1 or leverage > max_leverage:
        errors.append(f"Leverage must be between 1x and {max_leverage}x.")

    levels: list[float] = []
    min_margin = 0.0
    full_notional = 0.0
    shortfall = 0.0
    insufficient_funds = False
    min_pair_profit_pct: float | None = None
    liq_price: float | None = None
    liq_in_range = False
    if lower_price > 0 and upper_price > lower_price and 2 <= grid_count <= 1000:
        levels = linspace_levels(lower_price, upper_price, grid_count, tick_size, spacing_type=spacing_type)
        cost = calculate_full_range_cost(levels, contracts_per_grid, contract_value, max(1, leverage), direction=direction)
        min_margin = cost["min_required_margin"]
        full_notional = cost["full_range_notional"]
        if investment < min_margin:
            errors.append(
                f"Investment (${investment:.2f}) is below minimum required margin (${min_margin:.2f})."
            )
        # Spec §10: Reject grid if profit per pair after BOTH maker fees is <= 0
        if len(levels) >= 2:
            pair_pcts = [
                ((levels[i + 1] - levels[i]) - (levels[i + 1] + levels[i]) * maker_fee) / max(1e-12, levels[i]) * 100.0
                for i in range(len(levels) - 1)
            ]
            min_pair_profit_pct = round(min(pair_pcts), 4)
            if enforce_spec_guards and maker_fee > 0 and min_pair_profit_pct <= 0:
                errors.append(
                    f"Grid profit per pair after fees is {min_pair_profit_pct:.4f}% (<= 0). Reduce grid count or widen the price range."
                )
        # Spec §10: Reject setup if estimated liquidation price is inside grid range [L, U]
        ref_px = mark_price if mark_price > 0 else (lower_price + upper_price) / 2.0
        d = direction.lower()
        liq_price = estimate_liquidation_price(
            ref_px,
            max(1, leverage),
            "long" if d == "hedged" else d,
            maintenance_margin_pct=maintenance_margin_pct,
            extra_margin=extra_margin,
        )
        liq_in_range = bool(
            liq_price is not None
            and d in ("long", "short")
            and lower_price <= liq_price <= upper_price
        )
        if enforce_spec_guards and liq_in_range:
            errors.append(
                f"Estimated liquidation price (${liq_price:,.4f}) is inside the grid range [${lower_price:,.4f} – ${upper_price:,.4f}]. Lower leverage, add extra margin, or narrow the range."
            )
    if min_margin > available_balance or investment > available_balance:
        required = max(min_margin, investment)
        shortfall = max(0.0, required - available_balance)
        insufficient_funds = True
        if not allow_queue_insufficient:
            errors.append(
                f"Insufficient free balance (${available_balance:.2f} free, need ${required:.2f}, shortfall ${shortfall:.2f}). Locked margin from running bots cannot be reused."
            )

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "levels": levels,
        "min_margin": round(min_margin, 6),
        "full_range_notional": round(full_notional, 6),
        "shortfall": round(shortfall, 6),
        "insufficient_funds": insufficient_funds,
        "min_pair_profit_pct": min_pair_profit_pct,
        "liquidation_price": round(liq_price, 6) if liq_price is not None else None,
        "liquidation_in_range": liq_in_range,
        "step_size": round((upper_price - lower_price) / grid_count, 8) if grid_count > 0 and upper_price > lower_price else 0.0,
    }
