import {
  Activity,
  ChevronRight,
  Layers3,
  LayoutDashboard,
  Menu,
  Moon,
  Sun,
  X,
} from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import brandMark from '../../../../assets/brand/favicon.svg';
import { Button } from '../components/ui/Button';

function PrimaryNavigation({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav className="primary-nav" aria-label="Main navigation">
      <a
        className="nav-link"
        href="/overview"
        aria-current="page"
        onClick={onNavigate}
      >
        <LayoutDashboard size={20} aria-hidden="true" />
        Overview
      </a>
      <a className="nav-link" href="#system-status" onClick={onNavigate}>
        <Activity size={20} aria-hidden="true" />
        System status
      </a>
    </nav>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const drawer = useRef<HTMLDialogElement>(null);
  const [theme, setTheme] = useState(() =>
    localStorage.getItem('opspilot-theme') === 'light' ? 'light' : 'dark',
  );

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('opspilot-theme', theme);
  }, [theme]);

  const nextTheme = theme === 'dark' ? 'light' : 'dark';

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <header className="topbar">
        <Button
          className="menu-button"
          variant="ghost"
          aria-label="Open navigation"
          aria-haspopup="dialog"
          onClick={() => drawer.current?.showModal()}
        >
          <Menu size={20} aria-hidden="true" />
        </Button>
        <a
          className="wordmark"
          href="/overview"
          aria-label="OpsPilot AI overview"
        >
          <img src={brandMark} width="32" height="32" alt="" />
          <span>
            OpsPilot <strong>AI</strong>
          </span>
        </a>
        <div className="scope-bar" aria-label="Current workspace scope">
          <Layers3 size={16} aria-hidden="true" />
          <span>Workspace</span>
          <ChevronRight size={14} aria-hidden="true" />
          <span className="scope-value">No environment selected</span>
        </div>
        <Button
          variant="ghost"
          aria-label={`Switch to ${nextTheme} theme`}
          onClick={() => setTheme(nextTheme)}
        >
          {theme === 'dark' ? (
            <Sun size={19} aria-hidden="true" />
          ) : (
            <Moon size={19} aria-hidden="true" />
          )}
        </Button>
      </header>
      <aside className="sidebar">
        <PrimaryNavigation />
      </aside>
      <dialog
        ref={drawer}
        className="navigation-drawer"
        aria-labelledby="navigation-title"
      >
        <div className="drawer-heading">
          <h2 id="navigation-title">Navigation</h2>
          <Button
            variant="ghost"
            aria-label="Close navigation"
            onClick={() => drawer.current?.close()}
          >
            <X size={20} aria-hidden="true" />
          </Button>
        </div>
        <PrimaryNavigation onNavigate={() => drawer.current?.close()} />
      </dialog>
      <main className="main-content" id="main" tabIndex={-1}>
        {children}
      </main>
    </div>
  );
}
