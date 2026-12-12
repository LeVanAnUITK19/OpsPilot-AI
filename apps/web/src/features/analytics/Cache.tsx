import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Button } from '../../components/ui/Button';
import { Timestamp } from '../../components/ui/RecordControls';
import { Failure } from '../../components/ui/RequestFeedback';
import type { components } from '../../lib/identity.generated';
import { api, unwrap, type Environment } from '../../lib/identity-api';

type Layer = components['schemas']['CacheAnalytics']['layer'];
type Metric = components['schemas']['Metric'];

const metricLabels: Record<string, string> = {
  hits: 'Hits',
  misses: 'Misses',
  memory: 'Memory used',
  evictions: 'Evictions',
  expirations: 'Expirations',
  redis_latency_p95: 'Redis p95 latency',
  origin_latency_p95: 'Origin p95 latency',
  db_queries: 'DB queries',
  origin_requests: 'Visitor requests with an origin response',
  origin_bytes: 'Origin response bytes',
};

const statusLabels: Record<Metric['status'], string> = {
  OK: 'Observed',
  EMPTY: 'No data',
  STALE: 'Stale or incomplete',
  UNAVAILABLE: 'Unavailable',
  DENIED: 'Access denied',
};

function valueLabel(value: number | null, unit: string) {
  if (value === null) return '—';
  if (unit === 'ratio') {
    return new Intl.NumberFormat(undefined, {
      style: 'percent',
      maximumFractionDigits: 1,
    }).format(value);
  }
  return (
    new Intl.NumberFormat(undefined, { maximumFractionDigits: 3 }).format(
      value,
    ) +
    ' ' +
    unit
  );
}

export function CacheAnalytics({
  environment,
  userId,
  timezone,
  canOperate,
}: {
  environment: Environment;
  userId: string;
  timezone: string;
  canOperate: boolean;
}) {
  const [layer, setLayer] = useState<Layer>('REDIS');
  const [minutes, setMinutes] = useState(15);
  const [end, refresh] = useState(() => Date.now());
  const query = useQuery({
    queryKey: ['cache-analytics', userId, environment.id, layer, minutes, end],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/analytics/cache', {
          signal,
          params: {
            query: {
              environment_id: environment.id,
              layer,
              start: new Date(end - minutes * 60_000).toISOString(),
              end: new Date(end).toISOString(),
            },
          },
        }),
      ),
    retry: false,
    refetchOnWindowFocus: false,
  });
  const data = query.isError ? undefined : query.data;
  const samples = data?.metrics.filter(
    (row) => row.name === 'hit_ratio_sample' && row.value !== null,
  );
  const rows = data?.metrics.filter(
    (row) => row.name !== 'hit_ratio' && !row.name.endsWith('_sample'),
  );
  const ratio = data?.metrics.find((row) => row.name === 'hit_ratio');

  return (
    <>
      <div className="page-heading">
        <h1>Cache analytics</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      <section className="panel field-stack" aria-label="Cache telemetry">
        <div className="connector-actions">
          <label className="field">
            Layer
            <select
              value={layer}
              onChange={(event) =>
                setLayer(event.target.value === 'CDN' ? 'CDN' : 'REDIS')
              }
            >
              <option value="REDIS">Redis</option>
              <option value="CDN">Cloudflare CDN</option>
            </select>
          </label>
          <label className="field">
            Window
            <select
              value={minutes}
              onChange={(event) => {
                setMinutes(Number(event.target.value));
                refresh(Date.now());
              }}
            >
              <option value={15}>Last 15 minutes</option>
              <option value={60}>Last hour</option>
              <option value={360}>Last 6 hours</option>
            </select>
          </label>
          <Button
            disabled={query.isFetching}
            onClick={() => refresh(Date.now())}
          >
            Refresh
          </Button>
        </div>
        {query.isPending && <p role="status">Loading cache telemetry…</p>}
        <Failure error={query.error} />
        {data && (
          <>
            <p>
              <Timestamp value={data.window.start} timezone={timezone} /> to{' '}
              <Timestamp value={data.window.end} timezone={timezone} />
            </p>
            <h2>Hit ratio</h2>
            <p>
              <strong>{valueLabel(data.hit_ratio, 'ratio')}</strong> ·{' '}
              {ratio ? statusLabels[ratio.status] : 'Unavailable'}
            </p>
            {ratio && <p>{ratio.source}</p>}
            {canOperate && data.metrics.some((row) => row.status === 'OK') && (
              <a href={'/chat?cache=' + layer}>
                Ask ChatOps about recent {layer === 'CDN' ? 'CDN' : 'Redis'}{' '}
                signals
              </a>
            )}
            {samples && samples.length > 0 && (
              <section aria-label="Redis hit ratio trend">
                <h2>Hit ratio trend</h2>
                <ul className="management-list">
                  {samples.map((row) => (
                    <li key={row.observed_at}>
                      {row.observed_at && (
                        <Timestamp
                          value={row.observed_at}
                          timezone={timezone}
                        />
                      )}{' '}
                      · {valueLabel(row.value, row.unit)}
                      <progress
                        aria-label="Hit ratio for this interval"
                        max={1}
                        value={row.value ?? 0}
                      />
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {rows && rows.length > 0 && (
              <ul className="management-list">
                {rows.map((row) => (
                  <li key={row.name}>
                    <strong>
                      {metricLabels[row.name] ??
                        row.name.replace('cache_status_', '').toUpperCase()}
                    </strong>
                    <p>
                      {valueLabel(row.value, row.unit)} ·{' '}
                      {statusLabels[row.status]}
                    </p>
                    <small>
                      {row.source}
                      {row.observed_at && (
                        <>
                          {' '}
                          ·{' '}
                          <Timestamp
                            value={row.observed_at}
                            timezone={timezone}
                          />
                        </>
                      )}
                    </small>
                  </li>
                ))}
              </ul>
            )}
            <ul>
              {data.limitations.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          </>
        )}
      </section>
    </>
  );
}
