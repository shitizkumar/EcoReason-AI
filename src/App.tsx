import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import { ChevronDown, Leaf, Menu } from 'lucide-react'
import { request } from './api/client'
import type { ApiRecord, Farm } from './types'
import { pages } from './navigation'

const Workspace = lazy(() => import('./features/Workspace'))

function readPage() {
  const id = location.hash.replace(/^#\/?/, '')
  return pages.some((page) => page.id === id) ? id : 'overview'
}

export default function App() {
  const [page, setPage] = useState(readPage)
  const [farms, setFarms] = useState<Farm[]>([])
  const [farmId, setFarmId] = useState(localStorage.getItem('ecoreason.selectedFarm') || '')
  const [records, setRecords] = useState<ApiRecord[]>([])
  const [language, setLanguage] = useState<'en' | 'hi'>('en')
  const [menuOpen, setMenuOpen] = useState(false)
  const active = useMemo(() => pages.find((item) => item.id === page)!, [page])

  const loadFarms = useCallback(async () => {
    try {
      const result = await request<{ items: Farm[] }>('/api/v1/farms?limit=100')
      setFarms(result.items)
      const stored = localStorage.getItem('ecoreason.selectedFarm') || ''
      if (!result.items.some((farm) => farm.id === stored)) {
        const next = result.items[0]?.id || ''
        setFarmId(next)
        if (next) localStorage.setItem('ecoreason.selectedFarm', next)
      }
    } catch { /* Workspace shows API failures on active requests. */ }
  }, [])

  useEffect(() => { void loadFarms() }, [loadFarms])
  useEffect(() => {
    const sync = () => setPage(readPage())
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [])

  const navigate = (id: string) => {
    location.hash = `/${id}`
    setPage(id)
    setMenuOpen(false)
  }
  const addRecord = (record: ApiRecord) => setRecords((current) => [record, ...current].slice(0, 40))
  const selectedFarm = farms.find((farm) => farm.id === farmId) || null

  return <div className="app-shell">
    {menuOpen && <button className="mobile-scrim" aria-label="Close navigation" onClick={() => setMenuOpen(false)} />}
    <aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''}`}>
      <a className="brand" href="#/overview" onClick={() => navigate('overview')}>
        <span className="brand-mark"><Leaf size={21} strokeWidth={2.2} /></span>
        <span><strong>ecoreason</strong><small>AGRICULTURAL INTELLIGENCE</small></span>
      </a>
      <div className="farm-switcher">
        <span className="farm-avatar">{selectedFarm?.name.slice(0, 1).toUpperCase() || 'F'}</span>
        <label><small>ACTIVE FARM</small><select aria-label="Active farm" value={farmId} onChange={(event) => {
          setFarmId(event.target.value)
          if (event.target.value) localStorage.setItem('ecoreason.selectedFarm', event.target.value)
          else localStorage.removeItem('ecoreason.selectedFarm')
        }}><option value="">Choose a farm</option>{farms.map((farm) => <option key={farm.id} value={farm.id}>{farm.name}</option>)}</select></label>
        <ChevronDown size={15} />
      </div>
      <nav aria-label="Main navigation">
        {['Workspace', 'Field intelligence', 'Planning', 'System'].map((group) => <div className="nav-group" key={group}>
          <p>{group}</p>
          {pages.filter((item) => item.group === group).map((item) => {
            const Icon = item.icon
            return <button key={item.id} className={`nav-link ${page === item.id ? 'nav-active' : ''}`} onClick={() => navigate(item.id)}>
              <Icon size={17} strokeWidth={1.8} /><span>{language === 'hi' ? item.hi : item.label}</span>
              {item.id === 'copilot' && <i className="nav-dot" />}
            </button>
          })}
        </div>)}
      </nav>
      <div className="sidebar-footer"><span className="online-dot" /> Local workspace <small>v2.0 · Access controls pending</small></div>
    </aside>

    <div className="main-column">
      <header className="topbar">
        <button className="icon-button mobile-menu" aria-label="Open navigation" onClick={() => setMenuOpen(true)}><Menu size={20} /></button>
        <div className="breadcrumbs"><span>EcoReason</span><b>/</b><strong>{language === 'hi' ? active.hi : active.label}</strong></div>
        <div className="top-actions">
          <span className="local-badge"><i /> LOCAL MODE</span>
          <button className="language-button" onClick={() => setLanguage(language === 'en' ? 'hi' : 'en')} aria-label="Change language">{language === 'en' ? 'हिंदी' : 'English'}</button>
          <div className="profile-chip"><span>ER</span><strong>Farm workspace</strong></div>
        </div>
      </header>
      <main id="main-content" className="content-area">
        <Suspense fallback={<div className="loading-page"><span className="spinner" /> Preparing workspace…</div>}>
          <Workspace page={page} farms={farms} farm={selectedFarm} language={language} records={records}
            onRecord={addRecord} onFarmCreated={async (id) => { if(id){setFarmId(id);localStorage.setItem('ecoreason.selectedFarm',id)} await loadFarms(); navigate('farms') }} />
        </Suspense>
      </main>
      <footer className="app-footer"><span>Field tools for better-informed decisions.</span><span>Transparent screening indicators · Provider sharing requires consent</span></footer>
    </div>
  </div>
}
