import { ArrowDownRight, ArrowUpRight, PauseCircle, Layers, TrendingUp, TrendingDown, Minus, Repeat } from 'lucide-react'

interface GridMechanismCardProps {
  compact?: boolean
}

export function GridMechanismCard({ compact = false }: GridMechanismCardProps) {
  return (
    <section className={`bg-card border border-border rounded-2xl ${compact ? 'p-4 space-y-4' : 'p-5 sm:p-6 space-y-5'}`}>
      <div>
        <h2 className={`${compact ? 'text-sm' : 'text-lg'} font-extrabold text-txt-primary tracking-tight`}>
          How Grid Trading Works
        </h2>
        <p className="text-xs text-txt-muted mt-1 leading-relaxed">
          Matches Pionex&apos;s <span className="text-txt-primary font-semibold">Spot Grid &amp; Long Futures Grid</span> mechanism: at launch, your capital is <span className="text-accent font-semibold">partially split</span> based on the live market price — never 100% into the token upfront.
        </p>
      </div>

      {/* 1. Capital Split Visual Bar */}
      <div className="rounded-xl bg-page border border-border p-3.5 space-y-2.5">
        <div className="flex items-center justify-between text-[11px] font-semibold">
          <span className="text-loss">Upper Grids (Above Price) → SELL Orders</span>
          <span className="text-profit">Lower Grids (Below Price) → BUY Orders</span>
        </div>
        <div className="h-3 rounded-full overflow-hidden flex border border-border">
          <div className="w-1/2 bg-loss/70 flex items-center justify-center text-[9px] font-bold text-white">
            Buy at launch to place SELLs
          </div>
          <div className="w-1/2 bg-profit/70 flex items-center justify-center text-[9px] font-bold text-page">
            Reserve USDT for BUYs
          </div>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[11px] text-txt-muted">
          <p>
            <span className="text-txt-primary font-semibold">Upper Grids:</span> Buys just enough token at the current market price to place limit <span className="text-loss font-semibold">SELL</span> orders on every grid line above.
          </p>
          <p>
            <span className="text-txt-primary font-semibold">Lower Grids:</span> Keeps the remaining capital in quote currency (<span className="font-num text-txt-primary">USDT</span>) to place limit <span className="text-profit font-semibold">BUY</span> orders on every grid line below.
          </p>
        </div>
      </div>

      {/* 2. Step-by-Step Execution Loop */}
      <div className={`grid grid-cols-1 ${compact ? 'sm:grid-cols-3' : 'md:grid-cols-3'} gap-3 text-xs`}>
        <div className="rounded-xl bg-page border border-border p-3.5 space-y-1.5">
          <div className="flex items-center gap-1.5 text-profit font-bold">
            <ArrowUpRight className="w-4 h-4 shrink-0" />
            <span>Price Rises</span>
          </div>
          <p className="text-[11px] text-txt-muted leading-relaxed">
            Executes the limit <span className="text-loss font-semibold">SELL</span> at the next grid level, locks in the grid profit, and immediately places a new limit <span className="text-profit font-semibold">BUY</span> one level below.
          </p>
        </div>
        <div className="rounded-xl bg-page border border-border p-3.5 space-y-1.5">
          <div className="flex items-center gap-1.5 text-loss font-bold">
            <ArrowDownRight className="w-4 h-4 shrink-0" />
            <span>Price Drops</span>
          </div>
          <p className="text-[11px] text-txt-muted leading-relaxed">
            Executes the limit <span className="text-profit font-semibold">BUY</span> using reserved USDT, and immediately places a new limit <span className="text-loss font-semibold">SELL</span> one level above.
          </p>
        </div>
        <div className="rounded-xl bg-page border border-border p-3.5 space-y-1.5">
          <div className="flex items-center gap-1.5 text-accent font-bold">
            <PauseCircle className="w-4 h-4 shrink-0" />
            <span>Out-of-Range</span>
          </div>
          <p className="text-[11px] text-txt-muted leading-relaxed">
            Above <strong className="text-txt-primary">Upper Limit</strong>: 100% sold into USDT (pauses until re-entry). Below <strong className="text-txt-primary">Lower Limit</strong>: 100% USDT spent buying token (waits for rebound).
          </p>
        </div>
      </div>

      {/* 3. Concrete Example */}
      <div className="rounded-xl bg-[#1C1D22] border border-accent/25 p-3.5 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-bold text-accent">Quick Example</span>
          <span className="font-num text-[11px] text-txt-muted">
            1,000 USDT · $10–$20 · 10 grids ($1 step) · Launch $15
          </span>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-[11px] leading-relaxed">
          <div className="rounded-lg bg-page border border-border p-2.5">
            <span className="font-bold text-txt-primary block mb-0.5">At Launch ($15)</span>
            <span className="text-txt-muted">
              Buys <strong className="font-num text-txt-primary">~$500</strong> of token at $15 for 5 SELL orders (<span className="font-num text-loss">$16, $17, $18, $19, $20</span>). Holds <strong className="font-num text-txt-primary">~$500 USDT</strong> for 5 BUY orders (<span className="font-num text-profit">$14, $13, $12, $11, $10</span>).
            </span>
          </div>
          <div className="rounded-lg bg-page border border-border p-2.5">
            <span className="font-bold text-txt-primary block mb-0.5">On Move to $16</span>
            <span className="text-txt-muted">
              Sells 1 grid portion at <span className="font-num text-loss">$16</span> (locking profit) and immediately places a new BUY order at <span className="font-num text-profit">$15</span>.
            </span>
          </div>
        </div>
      </div>

      {/* 4. Mode Variations */}
      {!compact && (
        <div className="space-y-2">
          <h3 className="text-xs font-bold uppercase tracking-wider text-txt-muted flex items-center gap-1.5">
            <Layers className="w-3.5 h-3.5 text-accent" />
            Bot Mode Variations
          </h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5 text-[11px]">
            <div className="rounded-xl bg-page border border-border p-3 space-y-1">
              <div className="flex items-center gap-1.5 font-bold text-profit">
                <TrendingUp className="w-3.5 h-3.5" />
                <span>Long Futures Grid</span>
              </div>
              <p className="text-txt-muted leading-snug">
                Same partial-buy split mechanics as Spot Grid, using leveraged long contracts.
              </p>
            </div>
            <div className="rounded-xl bg-page border border-border p-3 space-y-1">
              <div className="flex items-center gap-1.5 font-bold text-loss">
                <TrendingDown className="w-3.5 h-3.5" />
                <span>Short Futures Grid</span>
              </div>
              <p className="text-txt-muted leading-snug">
                Opens an initial short position for lower grid buy-backs and reserves margin for upper short entries.
              </p>
            </div>
            <div className="rounded-xl bg-page border border-border p-3 space-y-1">
              <div className="flex items-center gap-1.5 font-bold text-accent">
                <Minus className="w-3.5 h-3.5" />
                <span>Neutral Futures Grid</span>
              </div>
              <p className="text-txt-muted leading-snug">
                Opens <strong className="text-txt-primary">ZERO</strong> position at launch; places short orders above current price and long orders below.
              </p>
            </div>
            <div className="rounded-xl bg-page border border-border p-3 space-y-1">
              <div className="flex items-center gap-1.5 font-bold text-[#B695F8]">
                <Repeat className="w-3.5 h-3.5" />
                <span>DCA (Martingale) Bot</span>
              </div>
              <p className="text-txt-muted leading-snug">
                Does not sell at multiple levels; buys progressively on dips and sells the entire position at one Take-Profit target.
              </p>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}
