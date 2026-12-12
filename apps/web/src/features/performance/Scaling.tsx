import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Button } from '../../components/ui/Button';
import { Timestamp } from '../../components/ui/RecordControls';
import { Failure } from '../../components/ui/RequestFeedback';
import { api, unwrap, type Environment } from '../../lib/identity-api';
import { ScalingTimeline } from './Performance';

export function Scaling({
  environment,
  userId,
  timezone,
}: {
  environment: Environment;
  userId: string;
  timezone: string;
}) {
  const [end, setEnd] = useState(() => Date.now());
  const [minutes, setMinutes] = useState(60);
  const query = useQuery({
    queryKey: ['scaling', userId, environment.id, minutes, end],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/analytics/scaling', {
          signal,
          params: {
            query: {
              environment_id: environment.id,
              start: new Date(end - minutes * 60_000).toISOString(),
              end: new Date(end).toISOString(),
            },
          },
        }),
      ),
    retry: false,
  });
  return (
    <>
      <div className="page-heading">
        <h1>Scaling evaluation</h1>
        <p>{environment.name}</p>
      </div>
      <section className="panel field-stack">
        <div className="connector-actions">
          <label className="field">
            Observation window
            <select
              value={minutes}
              onChange={(event) => {
                setMinutes(Number(event.target.value));
                setEnd(Date.now());
              }}
            >
              <option value={30}>Last 30 minutes</option>
              <option value={60}>Last hour</option>
              <option value={360}>Last 6 hours</option>
            </select>
          </label>
          <Button
            onClick={() => setEnd(Date.now())}
            disabled={query.isFetching}
          >
            Refresh
          </Button>
        </div>
        {query.isPending && <p role="status">Loading scaling observations…</p>}
        <Failure error={query.error} />
        {query.data && !query.isError && (
          <>
            <ScalingTimeline rows={query.data.timeline} timezone={timezone} />
            {query.data.metrics.length > 0 && (
              <ul className="management-list">
                {query.data.metrics.map((metric) => (
                  <li key={metric.source + metric.name}>
                    <a href={'/performance/' + metric.source}>
                      Run {metric.source.slice(0, 8)}
                    </a>
                    <p>
                      {metric.name.replaceAll('_', ' ')} ·{' '}
                      {metric.value?.toLocaleString() ?? 'Unavailable'}{' '}
                      {metric.unit}
                    </p>
                    {metric.observed_at && (
                      <Timestamp
                        value={metric.observed_at}
                        timezone={timezone}
                      />
                    )}
                  </li>
                ))}
              </ul>
            )}
            <ul>
              {query.data.limitations.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </>
        )}
      </section>
    </>
  );
}
