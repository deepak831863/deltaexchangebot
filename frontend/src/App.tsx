import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { AuthProvider, useAuth } from './context/AuthContext'
import { SettingsProvider } from './context/SettingsContext'
import { ToastProvider } from './context/ToastContext'
import { TopBar } from './components/TopBar'
import { RiskDisclaimer } from './components/RiskDisclaimer'
import { LoginPage } from './pages/LoginPage'
import { MarketsPage } from './pages/MarketsPage'
import { MyBotsPage } from './pages/MyBotsPage'
import { BotDetailsPage } from './pages/BotDetailsPage'
import { DeltaOrdersPage } from './pages/DeltaOrdersPage'
import { AiObserverPage } from './pages/AiObserverPage'
import { SettingsPage } from './pages/SettingsPage'

function AppShell() {
  const { loading, authenticated } = useAuth()

  if (loading) {
    return (
      <div className="min-h-screen bg-page flex items-center justify-center">
        <div className="flex items-center gap-3 text-txt-muted text-sm">
          <div className="w-8 h-8 rounded-lg bg-accent flex items-center justify-center text-white font-extrabold text-lg animate-pulse">
            Δ
          </div>
          <span>Loading Delta GridBot…</span>
        </div>
      </div>
    )
  }

  if (!authenticated) {
    return <LoginPage />
  }

  return (
    <SettingsProvider>
      <div className="min-h-screen bg-page text-txt-primary flex flex-col">
        <TopBar />
        <div className="flex-1 flex flex-col">
          <Routes>
            <Route path="/" element={<MarketsPage />} />
            <Route path="/bots" element={<MyBotsPage />} />
            <Route path="/bots/:id" element={<BotDetailsPage />} />
            <Route path="/delta" element={<DeltaOrdersPage />} />
            <Route path="/ai" element={<AiObserverPage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </div>
        <RiskDisclaimer />
      </div>
    </SettingsProvider>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <ToastProvider>
        <AuthProvider>
          <AppShell />
        </AuthProvider>
      </ToastProvider>
    </BrowserRouter>
  )
}
