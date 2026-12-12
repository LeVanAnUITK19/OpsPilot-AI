import {
  Activity,
  Database,
  ShieldAlert,
  BookOpen,
  Gauge,
  ChartNoAxesCombined,
  Folders,
  ClipboardList,
  Siren,
  Layers3,
  LayoutDashboard,
  Menu,
  MessageSquare,
  Moon,
  Plug,
  Server,
  ShieldCheck,
  Sun,
  Users,
  X,
} from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import brandMark from '../../../../assets/brand/favicon.svg';
import { Button } from '../components/ui/Button';
import type { Scope } from './scope';

function PrimaryNavigation({
  admin,
  onboarding,
  onNavigate,
}: {
  admin: boolean;
  onboarding: boolean;
  onNavigate?: () => void;
}) {
  const links = [
    { href: '/overview', label: 'Overview', icon: LayoutDashboard },
    { href: '/overview#system-status', label: 'System status', icon: Activity },
    { href: '/projects', label: 'Projects', icon: Folders },
    { href: '/environments', label: 'Environments', icon: Layers3 },
    { href: '/integrations', label: 'Integrations', icon: Plug },
    { href: '/resources', label: 'Resources', icon: Server },
    { href: '/incidents', label: 'Incidents', icon: Siren },
    { href: '/chat', label: 'ChatOps', icon: MessageSquare },
    { href: '/approvals', label: 'Approvals', icon: ShieldCheck },
    { href: '/cache', label: 'Cache analytics', icon: Database },
    { href: '/security', label: 'Security Center', icon: ShieldAlert },
    { href: '/runbooks', label: 'Runbooks', icon: BookOpen },
    { href: '/performance', label: 'Performance Lab', icon: Gauge },
    {
      href: '/scaling',
      label: 'Scaling evaluation',
      icon: ChartNoAxesCombined,
    },
    ...(onboarding
      ? [{ href: '/onboarding', label: 'Set up workspace', icon: Folders }]
      : []),
    ...(admin
      ? [
          { href: '/audit', label: 'Audit', icon: ClipboardList },
          { href: '/settings/team', label: 'Members & access', icon: Users },
        ]
      : []),
  ];

  const path =
    window.location.pathname === '/' ? '/overview' : window.location.pathname;
  return (
    <nav className="primary-nav" aria-label="Main navigation">
      {links.map(({ href, label, icon: Icon }) => (
        <a
          className="nav-link"
          href={href}
          key={href}
          aria-current={href === path ? 'page' : undefined}
          onClick={onNavigate}
        >
          <Icon size={20} aria-hidden="true" />
          {label}
        </a>
      ))}
    </nav>
  );
}

function ScopeBar({ scope }: { scope: Scope }) {
  return (
    <div className="scope-bar" aria-label="Current workspace scope">
      <select
        aria-label="Workspace"
        value={scope.workspaceId}
        onChange={(event) => scope.selectWorkspace(event.target.value)}
        disabled={!scope.workspaces.data?.length}
      >
        {!scope.workspace && <option value="">Workspace</option>}
        {scope.workspaces.data?.map((item) => (
          <option key={item.id} value={item.id}>
            {item.name}
          </option>
        ))}
      </select>
      <select
        aria-label="Project"
        value={scope.projectId}
        onChange={(event) => scope.selectProject(event.target.value)}
        disabled={!scope.projects.data?.length}
      >
        {!scope.project && <option value="">No project</option>}
        {scope.projects.data?.map((item) => (
          <option key={item.id} value={item.id}>
            {item.name}
          </option>
        ))}
      </select>
      <select
        aria-label="Environment"
        value={scope.environment?.id ?? ''}
        onChange={(event) => scope.selectEnvironment(event.target.value)}
        disabled={!scope.environments.data?.length}
      >
        {!scope.environment && <option value="">No environment</option>}
        {scope.environments.data?.map((item) => (
          <option key={item.id} value={item.id}>
            {item.name} · {item.stage}
          </option>
        ))}
      </select>
    </div>
  );
}

export function AppShell({
  children,
  scope,
  signingOut,
  onSignOut,
}: {
  children: ReactNode;
  scope: Scope;
  signingOut: boolean;
  onSignOut: () => void;
}) {
  const drawer = useRef<HTMLDialogElement>(null);
  const [theme, setTheme] = useState(() =>
    localStorage.getItem('opspilot-theme') === 'light' ? 'light' : 'dark',
  );

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('opspilot-theme', theme);
  }, [theme]);

  const nextTheme = theme === 'dark' ? 'light' : 'dark';
  const onboarding = scope.admin && scope.projects.data?.length === 0;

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
        <ScopeBar scope={scope} />
        <div className="session-actions">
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
          <Button variant="ghost" disabled={signingOut} onClick={onSignOut}>
            Sign out
          </Button>
        </div>
      </header>
      <aside className="sidebar">
        <PrimaryNavigation admin={scope.admin} onboarding={onboarding} />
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
        <PrimaryNavigation
          admin={scope.admin}
          onboarding={onboarding}
          onNavigate={() => drawer.current?.close()}
        />
      </dialog>
      <main className="main-content" id="main" tabIndex={-1}>
        {children}
      </main>
    </div>
  );
}
