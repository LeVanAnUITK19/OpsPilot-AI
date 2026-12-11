import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Button } from '../../components/ui/Button';
import { Failure } from '../../components/ui/RequestFeedback';
import {
  api,
  csrf,
  listAll,
  unwrap,
  type Environment,
  type Session,
} from '../../lib/identity-api';

export function Resources({
  session,
  environment,
  admin,
  timezone,
}: {
  session: Session;
  environment: Environment;
  admin: boolean;
  timezone: string;
}) {
  const query = useQueryClient();
  const environmentId = environment.id;
  const actor = session.user.id;
  const [selected, setSelected] = useState('');
  const [filter, setFilter] = useState('');
  const resources = useQuery({
    queryKey: ['resources', actor, environmentId],
    retry: false,
    queryFn: () =>
      listAll((page) =>
        api.GET('/resources', {
          params: { query: { environment_id: environmentId, page, size: 100 } },
        }),
      ),
  });
  const sources = useQuery({
    queryKey: ['integrations', actor, environmentId],
    retry: false,
    queryFn: () =>
      listAll((page) =>
        api.GET('/integrations', {
          params: { query: { environment_id: environmentId, page, size: 100 } },
        }),
      ),
  });
  const mappings = useQuery({
    queryKey: ['mappings', actor, environmentId],
    retry: false,
    queryFn: () =>
      listAll((page) =>
        api.GET('/service-mappings', {
          params: { query: { environment_id: environmentId, page, size: 100 } },
        }),
      ),
  });
  const visible = resources.isError
    ? []
    : (resources.data?.filter((item) =>
        `${item.kind} ${item.namespace} ${item.name}`
          .toLowerCase()
          .includes(filter.trim().toLowerCase()),
      ) ?? []);
  const resource = visible.find((item) => item.id === selected) ?? visible[0];
  const options = sources.isError
    ? []
    : (sources.data?.filter(
        (item) =>
          ['PROMETHEUS', 'LOKI'].includes(item.kind) &&
          item.capabilities.length > 0 &&
          (item.state === 'CONNECTED' || item.state === 'DEGRADED'),
      ) ?? []);
  const saves = useMutation({
    mutationFn: async (data: {
      resourceId: string;
      namespace: string;
      source: string;
      service: string;
    }) =>
      unwrap(
        await api.PUT('/service-mappings', {
          params: { header: csrf(session) },
          body: {
            source_integration_id: data.source,
            resource_id: data.resourceId,
            selectors: { namespace: data.namespace, service: data.service },
          },
        }),
      ),
    onSuccess: () =>
      query.invalidateQueries({ queryKey: ['mappings', actor, environmentId] }),
  });

  function confirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!resource) return;
    const fields = new FormData(event.currentTarget);
    saves.mutate({
      resourceId: resource.id,
      namespace: resource.namespace,
      source: String(fields.get('source')),
      service: String(fields.get('service')).trim(),
    });
  }

  return (
    <>
      <div className="page-heading">
        <h1>Resources</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      <div className="management-grid">
        <section className="panel field-stack">
          <h2>Discovered resources</h2>
          <label className="field">
            Filter resources
            <input
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              type="search"
            />
          </label>
          <Failure error={resources.error} />
          {resources.isPending && <p role="status">Loading resources…</p>}
          {resources.data && visible.length === 0 && (
            <p>No resources match this view.</p>
          )}
          <ul className="management-list">
            {visible.map((item) => (
              <li key={item.id}>
                <Button
                  variant="ghost"
                  aria-pressed={resource?.id === item.id}
                  onClick={() => {
                    setSelected(item.id);
                    saves.reset();
                  }}
                >
                  {item.name}{' '}
                  <span className="stage-label">
                    {item.kind} · {item.namespace}
                    {item.stale && ' · Stale'}
                  </span>
                </Button>
              </li>
            ))}
          </ul>
        </section>
        {resource && (
          <section key={resource.id} className="panel field-stack">
            <h2>{resource.name}</h2>
            <p>
              {resource.kind} · {resource.namespace}
            </p>
            <p>
              Last observed{' '}
              {new Date(resource.last_seen_at).toLocaleString(undefined, {
                timeZone: timezone,
              })}
            </p>
            {Object.entries(resource.labels).map(([key, value]) => (
              <p key={key}>
                {key} = {String(value)}
              </p>
            ))}
            <h3>Service mapping</h3>
            <Failure error={mappings.error ?? sources.error} />
            {!mappings.isError &&
              mappings.data
                ?.filter((item) => item.resource_id === resource.id)
                .map((item) => (
                  <p key={item.id}>
                    {sources.data?.find(
                      (source) => source.id === item.source_integration_id,
                    )?.name ?? 'Source'}{' '}
                    · {String(item.selectors.service ?? '')} ·{' '}
                    {item.verified_at ? 'Verified' : 'Awaiting observed series'}
                  </p>
                ))}
            {admin && !resource.stale && options.length > 0 && (
              <form className="field-stack" onSubmit={confirm}>
                <label className="field">
                  Source
                  <select name="source" required>
                    {options.map((source) => (
                      <option key={source.id} value={source.id}>
                        {source.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  Observed service label
                  <input name="service" maxLength={128} required />
                </label>
                <Failure error={saves.error} />
                <Button type="submit" disabled={saves.isPending}>
                  Confirm mapping
                </Button>
              </form>
            )}
          </section>
        )}
      </div>
    </>
  );
}
