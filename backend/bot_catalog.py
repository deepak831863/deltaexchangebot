"""Canonical definitions for the 4 Delta GridBot strategies."""

BOT_TYPES: list[dict] = [
    {
        "id": "futures_grid",
        "name": "Futures Grid Bot",
        "short_name": "Futures Grid",
        "description": "Places automated buy-low, sell-high limit orders within a set price band in Long, Short, or Neutral mode.",
        "accent": "orange",
        "supports_live": True,
        "directions": ["long", "short", "neutral"],
    },
    {
        "id": "cross_margin_grid",
        "name": "Cross Margin Futures Grids",
        "short_name": "Cross Margin",
        "description": "Lets you run multiple Long and Short grids simultaneously from one shared margin pool so unrealized gains on one side help buffer the other.",
        "accent": "blue",
        "supports_live": True,
        "directions": ["long", "short", "neutral"],
    },
    {
        "id": "futures_dca",
        "name": "Futures DCA Bot",
        "short_name": "Futures DCA",
        "description": "Enters an initial futures position and adds scaled \"safety orders\" as price moves against you to lower your average entry, exiting on a single bounce.",
        "accent": "green",
        "supports_live": True,
        "directions": ["long", "short"],
    },
    {
        "id": "futures_moon",
        "name": "Futures Moon",
        "short_name": "Futures Moon",
        "description": "A pre-configured, ultra-wide Long Futures Grid designed to capture multi-week or multi-month macro uptrends without frequently hitting the upper limit.",
        "accent": "purple",
        "supports_live": True,
        "directions": ["long"],
        "defaults": {
            "direction": "long",
            "spacing_type": "geometric",
            "lower_pct_offset": -30.0,
            "upper_pct_offset": 150.0,
            "grid_count": 60,
            "leverage": 2,
            "margin_mode": "isolated",
        },
    },
]

BOT_TYPE_MAP = {b["id"]: b for b in BOT_TYPES}
VALID_BOT_TYPES = set(BOT_TYPE_MAP.keys())
