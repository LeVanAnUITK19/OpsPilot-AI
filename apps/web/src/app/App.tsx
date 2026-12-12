import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Failure } from '../components/ui/RequestFeedback';
import { Chat } from '../features/agents/Chat';
import { CacheAnalytics } from '../features/analytics/Cache';
import {
  EvidenceDetail,
  Investigation,
} from '../features/agents/Investigation';
import { Login } from '../features/auth/Login';
import { Audit } from '../features/incidents/Audit';
import { IncidentDetail, Incidents } from '../features/incidents/Incidents';
import { Integrations } from '../features/integrations/Integrations';
import { Resources } from '../features/integrations/Resources';
import { Overview } from '../features/overview/Overview';
import { Performance } from '../features/performance/Performance';
import { Scaling } from '../features/performance/Scaling';
import { Runbooks, SecurityCenter } from '../features/security/Governance';
import {
  Approvals,
  IncidentReport,
  Recovery,
  SandboxPolicy,
} from '../features/remediation/Remediation';
import { Projects } from '../features/tenancy/Projects';
import { Team } from '../features/tenancy/Team';
import {
  api,
  csrf,
  membership,
  RequestError,
  unwrap,
  type Session,
} from '../lib/identity-api';
import { AppShell } from './AppShell';
import { useScope } from './scope';

function SignedIn({ session }: { session: Session }) {
  const scope = useScope(session);
  const [timezone, setTimezone] = useState(() => {
    const preferred = localStorage.getItem('opspilot-timezone');
    const fallback = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return preferred &&
      (preferred === 'UTC' ||
        Intl.supportedValuesOf('timeZone').includes(preferred))
      ? preferred
      : fallback;
  });
  const logout = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST('/auth/logout', { params: { header: csrf(session) } }),
      ),
    onSuccess: () => window.location.replace('/login'),
    onError: (error) => {
      if (error instanceof RequestError && error.status === 401)
        window.location.replace('/login');
    },
  });

  const path = window.location.pathname;
  const incidentId = /^\/incidents\/([0-9a-f-]{36})$/i.exec(path)?.[1];
  const agentPage = /^\/(investigations|evidence)\/([0-9a-f-]{36})$/i.exec(
    path,
  );
  const agentId = agentPage?.[2];
  const membershipRecord = membership(session.user, scope.workspaceId);
  const role = membershipRecord?.role;
  const remediationPage =
    /^\/(approvals|verifications|reports)\/([0-9a-f-]{36})$/i.exec(path);
  const remediationId = remediationPage?.[2];
  const perfId = /^\/performance\/([0-9a-f-]{36})$/i.exec(path)?.[1];
  let content;
  switch (path) {
    case '/security':
    case '/runbooks': {
      const environment = scope.environment;
      const operator = Boolean(role && role !== 'VIEWER');
      content = !environment ? (
        <div className="panel">
          <p>Select an environment in the top bar.</p>
        </div>
      ) : path === '/security' ? (
        <SecurityCenter
          key={environment.id}
          environment={environment}
          session={session}
          timezone={timezone}
          permitted={operator}
        />
      ) : (
        <Runbooks
          key={environment.id}
          environment={environment}
          session={session}
          timezone={timezone}
          permitted={scope.admin}
          canAsk={operator}
        />
      );
      break;
    }
    case '/performance':
    case '/performance/new':
    case perfId ? path : undefined:
    case '/scaling': {
      const environment = scope.environment;
      if (!environment) {
        content = (
          <div className="panel">
            <p>Select an environment in the top bar.</p>
          </div>
        );
      } else if (path === '/scaling') {
        content = (
          <Scaling
            key={environment.id}
            environment={environment}
            userId={session.user.id}
            timezone={timezone}
          />
        );
      } else {
        content = (
          <Performance
            key={environment.id + (perfId ?? '')}
            id={perfId}
            create={path === '/performance/new'}
            environment={environment}
            session={session}
            timezone={timezone}
            admin={scope.admin}
            operator={Boolean(role && role !== 'VIEWER')}
            approver={
              role === 'APPROVER' ||
              (scope.admin && Boolean(membershipRecord?.can_approve))
            }
          />
        );
      }
      break;
    }
    case '/cache': {
      content = scope.environment ? (
        <CacheAnalytics
          key={scope.environment.id}
          environment={scope.environment}
          userId={session.user.id}
          timezone={timezone}
          canOperate={Boolean(role && role !== 'VIEWER')}
        />
      ) : (
        <div className="panel">
          <p>Select an environment in the top bar.</p>
        </div>
      );
      break;
    }
    case '/approvals':
    case '/settings/remediation':
    case remediationPage ? path : undefined: {
      const environment = scope.environment;
      if (!environment) {
        content = (
          <div className="panel">
            <p>Select an environment in the top bar.</p>
          </div>
        );
        break;
      }
      const props = { environment, session, timezone };
      const key = environment.id + (remediationId ?? '');
      if (path === '/settings/remediation') {
        content =
          scope.admin && environment.stage === 'SANDBOX' ? (
            <SandboxPolicy key={key} {...props} />
          ) : (
            <div className="panel">
              <p>Sandbox administrator access is required.</p>
            </div>
          );
      } else if (remediationId && remediationPage?.[1] === 'verifications') {
        content = <Recovery key={key} id={remediationId} {...props} />;
      } else if (remediationId && remediationPage?.[1] === 'reports') {
        content = <IncidentReport key={key} id={remediationId} {...props} />;
      } else {
        content = (
          <Approvals
            key={key}
            id={remediationId}
            {...props}
            admin={scope.admin}
            approver={
              role === 'APPROVER' ||
              (scope.admin && Boolean(membershipRecord?.can_approve))
            }
          />
        );
      }
      break;
    }
    case '/chat':
    case agentPage ? path : undefined: {
      const environment = scope.environment;
      if (!environment) {
        content = (
          <div className="panel">
            <p>Select an environment in the top bar.</p>
          </div>
        );
        break;
      }
      const props = {
        environment,
        session,
        timezone,
        canOperate: Boolean(role && role !== 'VIEWER'),
      };
      content = agentId ? (
        agentPage?.[1] === 'investigations' ? (
          <Investigation
            key={environment.id + agentId}
            id={agentId}
            {...props}
          />
        ) : (
          <EvidenceDetail
            key={environment.id + agentId}
            id={agentId}
            {...props}
          />
        )
      ) : (
        <Chat key={environment.id} {...props} />
      );
      break;
    }
    case '/audit':
      content = scope.admin ? (
        <Audit
          key={scope.workspaceId}
          workspaceId={scope.workspaceId}
          session={session}
          timezone={timezone}
        />
      ) : (
        <div className="panel">
          <h1>Audit</h1>
          <p>Administrator access is required.</p>
        </div>
      );
      break;
    case '/incidents':
    case incidentId ? path : undefined: {
      const environment = scope.environment;
      if (!environment) {
        content = (
          <div className="panel">
            <h1>Incidents</h1>
            <p>Select an environment in the top bar.</p>
          </div>
        );
        break;
      }
      const props = {
        environment,
        session,
        timezone,
        canWrite: Boolean(role && role !== 'VIEWER'),
      };
      content = incidentId ? (
        <IncidentDetail key={environment.id} id={incidentId} {...props} />
      ) : (
        <Incidents key={environment.id} {...props} />
      );
      break;
    }
    case '/integrations':
    case '/integrations/new':
    case '/resources': {
      const environment = scope.environment;
      content = !environment ? (
        <div className="panel">
          <h1>{path === '/resources' ? 'Resources' : 'Integrations'}</h1>
          <p>Select an environment in the top bar.</p>
        </div>
      ) : path === '/resources' ? (
        <Resources
          key={environment.id}
          environment={environment}
          session={session}
          admin={scope.admin}
          timezone={timezone}
        />
      ) : (
        <Integrations
          key={environment.id}
          environment={environment}
          session={session}
          admin={scope.admin}
          timezone={timezone}
          create={path === '/integrations/new'}
        />
      );
      break;
    }
    case '/projects':
    case '/environments':
    case '/onboarding':
      content = (
        <Projects
          session={session}
          scope={scope}
          mode={path.slice(1) as 'projects' | 'environments' | 'onboarding'}
        />
      );
      break;
    case '/settings/team':
      content = scope.admin ? (
        <Team key={scope.workspaceId} scope={scope} session={session} />
      ) : (
        <div className="panel">
          <h1>Members &amp; access</h1>
          <p>
            {scope.workspaces.isPending
              ? 'Loading workspace…'
              : 'Administrator access is required.'}
          </p>
        </div>
      );
      break;
    default:
      content = (
        <Overview
          environment={scope.environment}
          userId={session.user.id}
          timezone={timezone}
          onTimezoneChange={(value) => {
            setTimezone(value);
            localStorage.setItem('opspilot-timezone', value);
          }}
        />
      );
  }

  return (
    <AppShell
      scope={scope}
      signingOut={logout.isPending}
      onSignOut={() => logout.mutate()}
    >
      <Failure
        error={
          scope.workspaces.error ??
          scope.projects.error ??
          scope.environments.error ??
          logout.error
        }
      />
      {content}
    </AppShell>
  );
}

export function App() {
  const session = useQuery({
    queryKey: ['session'],
    queryFn: async () => unwrap(await api.GET('/auth/me')),
    retry: false,
  });

  if (session.isPending)
    return (
      <main className="login-screen">
        <p role="status">Checking your session…</p>
      </main>
    );
  if (session.error instanceof RequestError && session.error.status === 401)
    return <Login />;
  if (session.error || !session.data) {
    return (
      <main className="login-screen">
        <div className="panel">
          <h1>Sign-in is temporarily unavailable</h1>
          <Failure error={session.error} />
          <button type="button" onClick={() => void session.refetch()}>
            Try again
          </button>
        </div>
      </main>
    );
  }

  return <SignedIn key={session.data.user.id} session={session.data} />;
}
