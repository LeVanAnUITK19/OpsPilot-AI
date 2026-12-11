import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Failure } from '../../components/ui/RequestFeedback';
import { api, unwrap, type Environment } from '../../lib/identity-api';
import { Timestamp } from '../../components/ui/RecordControls';

const metricNames: Record<string, string> = {
  services_with_scrape_data: 'Services with scrape data',
  cpu_usage: 'CPU usage',
  memory_usage: 'Memory usage',
  http_error_rate: 'HTTP error rate',
  http_latency_p95: 'HTTP latency p95',
};

export function DashboardSummary({
  environment,
  timezone,
  userId,
}: {
  environment: Environment;
  timezone: string;
  userId: string;
}) {
  const [source, setSource] = useState('');
  const summary = useQuery({
    queryKey: ['dashboard', userId, environment.id],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/dashboard', {
          signal,
          params: { query: { environment_id: environment.id } },
        }),
      ),
    refetchInterval: 30_000,
    retry: false,
  });
  const recent = useQuery({
    queryKey: ['recent-incidents', userId, environment.id],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/incidents', {
          signal,
          params: { query: { environment_id: environment.id, size: 5 } },
        }),
      ),
    refetchInterval: 30_000,
    retry: false,
  });
  const data = summary.isError ? undefined : summary.data;
  const sources = Array.from(
    new Set(
      data?.metrics
        .filter((metric) => metric.name !== 'services_with_scrape_data')
        .map((metric) => metric.source),
    ),
  );
  const selectedSource = sources.includes(source) ? source : sources[0];
  const active = Object.entries(data?.incident_counts ?? {}).reduce(
    (sum, [status, value]) =>
      !['CLOSED', 'RESOLVED'].includes(status) && typeof value === 'number'
        ? sum + value
        : sum,
    0,
  );
  return (
    <div className="management-grid dashboard-summary">
      <section
        className="panel field-stack"
        aria-labelledby="environment-health"
      >
        <h2 id="environment-health">Service health</h2>
        <Failure error={summary.error} />
        {summary.isPending && <p role="status">Loading health summary…</p>}
        {data && (
          <>
            <dl className="dashboard-counts">
              {Object.entries({
                healthy: 'Healthy',
                unhealthy: 'Unhealthy',
                unknown: 'Unknown',
                stale: 'Stale',
              }).map(([key, label]) => (
                <div key={key}>
                  <dt>{label}</dt>
                  <dd>{String(data.resource_counts[key] ?? 'Unavailable')}</dd>
                </div>
              ))}
            </dl>
            <p>
              Kubernetes inventory and verified Prometheus scrape status ·{' '}
              <Timestamp value={data.generated_at} timezone={timezone} />
            </p>
            <h3>Telemetry</h3>
            {sources.length > 0 && (
              <label className="field">
                Service telemetry source
                <select
                  value={selectedSource}
                  onChange={(event) => setSource(event.target.value)}
                >
                  {sources.map((entry) => (
                    <option key={entry}>{entry}</option>
                  ))}
                </select>
              </label>
            )}
            {data.metrics
              .filter(
                (metric) =>
                  metric.name === 'services_with_scrape_data' ||
                  metric.source === selectedSource,
              )
              .map((metric) => (
                <div key={metric.name}>
                  <strong>{metricNames[metric.name] ?? metric.name}</strong>
                  <p>
                    {metric.value === null
                      ? metric.status
                      : metric.unit === 'ratio'
                        ? new Intl.NumberFormat(undefined, {
                            style: 'percent',
                            maximumFractionDigits: 2,
                          }).format(metric.value)
                        : new Intl.NumberFormat(undefined, {
                            maximumFractionDigits: 3,
                          }).format(metric.value) +
                          ' ' +
                          metric.unit}{' '}
                    · {metric.source}
                    {metric.observed_at && (
                      <>
                        {' '}
                        ·{' '}
                        <Timestamp
                          value={metric.observed_at}
                          timezone={timezone}
                        />
                      </>
                    )}
                  </p>
                </div>
              ))}
            {sources.length === 0 && (
              <p>
                No verified Prometheus service telemetry in this environment.
              </p>
            )}
          </>
        )}
      </section>
      <section className="panel field-stack" aria-labelledby="recent-incidents">
        <h2 id="recent-incidents">Recent incidents</h2>
        {data && (
          <p>
            {active} active · PostgreSQL incident records ·{' '}
            <Timestamp value={data.generated_at} timezone={timezone} />
          </p>
        )}
        <Failure error={recent.error} />
        {recent.isPending && <p role="status">Loading recent incidents…</p>}
        {!recent.isError &&
          recent.data &&
          (recent.data.items.length ? (
            <ul className="management-list">
              {recent.data.items.map((item) => (
                <li key={item.id}>
                  <a href={'/incidents/' + item.id}>{item.title}</a>
                  <p>
                    {item.severity} · {item.status} ·{' '}
                    <Timestamp value={item.created_at} timezone={timezone} />
                  </p>
                </li>
              ))}
            </ul>
          ) : (
            <p>No incidents in this environment.</p>
          ))}
        <a href="/incidents">View all incidents</a>
      </section>
    </div>
  );
}
