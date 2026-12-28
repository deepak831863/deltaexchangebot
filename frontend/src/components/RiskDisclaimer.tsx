import { AlertTriangle } from 'lucide-react'

export function RiskDisclaimer() {
  return (
    <footer className="max-w-[1440px] mx-auto px-4 sm:px-6 pb-8 pt-6 mt-auto w-full">
      <div className="rounded-xl border border-border bg-card px-4 py-3.5 flex items-start gap-3">
        <AlertTriangle className="w-4 h-4 text-accent shrink-0 mt-0.5" />
        <p className="text-xs text-txt-muted leading-relaxed">
          <span className="text-txt-primary font-semibold">Risk Disclaimer:</span>{' '}
          Trading leveraged perpetual futures carries substantial risk and can result in total loss of your invested margin.
          Grid bots execute automated orders within your chosen range and do not guarantee profits. Always test strategies in Paper
          or Testnet mode first, verify position sizes and stop-loss levels, and never risk funds you cannot afford to lose.
        </p>
      </div>
    </footer>
  )
}
