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
) -> float | None:
    if entry_price <= 0 or leverage < 1:
        return None
    mm = max(0.0, maintenance_margin_pct) / 100.0
    d = direction.lower()
    if d == "short":
        return entry_price * (1.0 + (1.0 / leverage) - mm)
    # For long & neutral show conservative downside liquidation
    return max(0.0, entry_price * (1.0 - (1.0 / leverage) + mm))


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
        return cid.startswith(f"g{lg}{short8}")
    return (
        cid.startswith(f"g{short8}")
        or cid.startswith(f"gD{short7}")
        or cid.startswith(f"gL{short8}")
        or cid.startswith(f"gS{short8}")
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
    if lower_price > 0 and upper_price > lower_price and 2 <= grid_count <= 1000:
        levels = linspace_levels(lower_price, upper_price, grid_count, tick_size, spacing_type=spacing_type)
        cost = calculate_full_range_cost(levels, contracts_per_grid, contract_value, max(1, leverage), direction=direction)
        min_margin = cost["min_required_margin"]
        full_notional = cost["full_range_notional"]
        if investment < min_margin:
            errors.append(
                f"Investment (${investment:.2f}) is below minimum required margin (${min_margin:.2f})."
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
        "step_size": round((upper_price - lower_price) / grid_count, 8) if grid_count > 0 and upper_price > lower_price else 0.0,
    }
