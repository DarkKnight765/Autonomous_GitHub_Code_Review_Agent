import { lazy, StrictMode, Suspense, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { setNonce } from 'get-nonce'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { LoaderCircle } from 'lucide-react'
import { api, Logo, type Session } from './shared'
import { Button } from '@/components/ui/button'
import { Landing } from './Landing'
import './index.css'

// Radix sheets inject a scrollbar stylesheet when they open.
const nonce = document.querySelector<HTMLElement>('meta[property="csp-nonce"]')?.nonce
if (nonce) setNonce(nonce)
const Workspace = lazy(() => import('./Workspace'))
const client = new QueryClient({
  defaultOptions: { queries: { retry: false, staleTime: 20000 }, mutations: { retry: false } },
})
try {
  document.documentElement.classList.toggle('dark', localStorage.getItem('agcra-theme') !== 'light')
} catch {
  /* default to dark */
}

function App() {
  const [route, setRoute] = useState(location.hash)
  const mode = route.split('/')[0]
  const demo = mode === '#demo'
  const workspace = demo || mode === '#dashboard'
  const session = useQuery({
    queryKey: ['session'],
    queryFn: () => api<Session>('/api/session'),
    enabled: !demo,
  })
  useEffect(() => {
    function update() {
      setRoute(location.hash)
    }
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  useEffect(() => {
    document.title = workspace
      ? (demo ? 'Demo' : 'Workspace') + ' · AGCRA'
      : 'AGCRA · Autonomous GitHub Code Review'
    const section = document.getElementById(route.substring(1))
    if (section) section.scrollIntoView()
    else window.scrollTo(0, 0)
  }, [route, workspace, demo])
  if (route === '#access')
    return (
      <main className="center-screen flex-col text-center">
        <Logo />
        <h1 className="mt-4 text-xl text-foreground font-semibold">
          Workspace sign-in unsuccessful
        </h1>
        <p className="max-w-md">
          Only the GitHub App owner can access this workspace. If your sign-in expired, try again or
          explore the public demo.
        </p>
        <div className="flex gap-3 mt-3">
          <Button asChild>
            <a href="#demo">Explore demo</a>
          </Button>
          <Button asChild variant="outline">
            <a href="/auth/login">Try again</a>
          </Button>
        </div>
      </main>
    )
  if (!workspace) return <Landing session={session.data} />
  return (
    <Suspense
      fallback={
        <div className="center-screen" role="status">
          <LoaderCircle className="animate-spin" />
          Loading workspace
        </div>
      }
    >
      <Workspace key={mode} route={route} demo={demo} />
    </Suspense>
  )
}
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
)
