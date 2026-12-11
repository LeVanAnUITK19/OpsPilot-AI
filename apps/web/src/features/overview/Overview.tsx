import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  CircleAlert,
  CircleCheck,
  CircleHelp,
  Database,
  Layers3,
  RefreshCw,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { Button } from '../../components/ui/Button';
import type { Environment } from '../../lib/identity-api';
import { DashboardSummary } from './DashboardSummary';
import { fetchHealth, type ServiceStatus } from './health';

const statusDisplay = {
  ready: { label: 'Operational', icon: CircleCheck },
  unavailable: { label: 'Unavailable', icon: CircleAlert },
  unknown: { label: 'Unknown', icon: CircleHelp },
  checking: { label: 'Checking…', icon: RefreshCw },
};

function StatusRow({
  title,
  description,
  icon,
  status,
}: {
  title: string;
  description: string;
  icon: ReactNode;
  status: ServiceStatus | 'checking';
}) {
  const { icon: StatusIcon, label } = statusDisplay[status];
  return (
    <li className="status-row">
      <span className="service-icon">{icon}</span>
      <div className="service-description">
        <h3>{title}</h3>
        <p>{description}</p>
      </div>
      <span className="status-pill" data-status={status}>
        <StatusIcon size={16} aria-hidden="true" />
        {label}
      </span>
    </li>
  );
}

export function Overview({
  environment,
  timezone,
  userId,
  onTimezoneChange,
}: {
  environment?: Environment;
  timezone?: string;
  userId?: string;
  onTimezoneChange?: (timezone: string) => void;
} = {}) {
  const health = useQuery({
    queryKey: ['application-health'],
    queryFn: ({ signal }) => fetchHealth(signal),
    retry: false,
  });
  const checkedAt = health.dataUpdatedAt
    ? new Date(health.dataUpdatedAt)
    : null;

  return (
    <>
      <div className="page-heading">
        <h1>Overview</h1>
        <p>
          {environment
            ? `${environment.name} · ${environment.stage}`
            : 'Select an environment to see monitored services and incidents.'}
        </p>
      </div>
      {environment && userId && (
        <DashboardSummary
          key={environment.id}
          environment={environment}
          userId={userId}
          timezone={timezone ?? 'UTC'}
        />
      )}
      <div className="overview-grid">
        <section
          className="panel status-panel"
          id="system-status"
          aria-labelledby="status-title"
          tabIndex={-1}
        >
          <div className="panel-heading">
            <div>
              <h2 id="status-title">System status</h2>
              <p>Live health checks from the OpsPilot API.</p>
            </div>
            <Button
              disabled={health.isFetching}
              onClick={() => void health.refetch()}
            >
              <RefreshCw size={16} aria-hidden="true" />
              Refresh
            </Button>
          </div>
          <ul
            className="status-list"
            aria-live="polite"
            aria-busy={health.isFetching}
          >
            <StatusRow
              title="API process"
              description="Responds to health requests"
              icon={<Activity size={20} aria-hidden="true" />}
              status={
                health.data?.live ?? (health.isPending ? 'checking' : 'unknown')
              }
            />
            <StatusRow
              title="Service readiness"
              description="Requires PostgreSQL and Redis"
              icon={<Database size={20} aria-hidden="true" />}
              status={
                health.data?.ready ??
                (health.isPending ? 'checking' : 'unknown')
              }
            />
          </ul>
          {checkedAt && (
            <p className="checked-at">
              Last checked{' '}
              <time dateTime={checkedAt.toISOString()}>
                {checkedAt.toLocaleTimeString(undefined, {
                  timeZone: timezone,
                  timeZoneName: 'short',
                })}
              </time>
            </p>
          )}
        </section>
        <section
          className="panel environment-panel"
          aria-labelledby="environment-title"
        >
          <span className="service-icon">
            <Layers3 size={24} aria-hidden="true" />
          </span>
          <h2 id="environment-title">Environments</h2>
          {environment ? (
            <p>
              {environment.name} · {environment.stage}
              {environment.stage === 'PRODUCTION' && ' · Read-only operations'}
            </p>
          ) : (
            <p>No environment is selected.</p>
          )}
          {onTimezoneChange && (
            <label className="field timezone-field">
              Display time zone
              <select
                value={timezone}
                onChange={(event) => onTimezoneChange(event.target.value)}
              >
                {Array.from(
                  new Set([
                    'UTC',
                    timezone ?? 'UTC',
                    ...Intl.supportedValuesOf('timeZone'),
                  ]),
                ).map((zone) => (
                  <option key={zone}>{zone}</option>
                ))}
              </select>
            </label>
          )}
        </section>
      </div>
    </>
  );
}
