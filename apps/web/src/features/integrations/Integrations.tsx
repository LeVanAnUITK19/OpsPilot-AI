import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Button } from '../../components/ui/Button';
import { Failure } from '../../components/ui/RequestFeedback';
import type { components } from '../../lib/identity.generated';
import {
  api,
  csrf,
  listAll,
  unwrap,
  type Environment,
  type Session,
} from '../../lib/identity-api';

type Integration = components['schemas']['Integration'];
type Kind = components['schemas']['IntegrationCreate']['kind'];
type Job = components['schemas']['Job'];
const kinds: Kind[] = [
  'KUBERNETES',
  'PROMETHEUS',
  'LOKI',
  'ALERTMANAGER',
  'REDIS',
  'CLOUDFLARE',
  'AWS',
  'GITHUB',
];

type Props = {
  session: Session;
  environment: Environment;
  admin: boolean;
  timezone: string;
};

function ConnectorForm({
  session,
  environment,
  current,
  onSaved,
}: {
  session: Session;
  environment: Environment;
  current?: Integration;
  onSaved: () => Promise<void>;
}) {
  const [kind, setKind] = useState(current?.kind ?? kinds[0]);
  const receiver = kind === 'ALERTMANAGER';
  const save = useMutation({
    gcTime: 0,
    mutationFn: async ({
      kind,
      name,
      endpoint,
      namespaces,
      alertNames,
      reference,
    }: {
      kind: Kind;
      name: string;
      endpoint: string;
      namespaces: string[];
      alertNames: string[];
      reference: string;
    }) => {
      const config = {
        namespace_allowlist: namespaces,
        ...(kind === 'ALERTMANAGER' && { alert_names: alertNames }),
      };
      const params = { header: csrf(session) };
      if (current) {
        return unwrap(
          await api.PATCH('/integrations/{id}', {
            params: { ...params, path: { id: current.id } },
            body: {
              version: current.version,
              endpoint: endpoint || null,
              config,
              ...(reference && { secret_ref: reference }),
            },
          }),
        );
      }
      return unwrap(
        await api.POST('/integrations', {
          params,
          body: {
            environment_id: environment.id,
            name,
            kind,
            endpoint: endpoint || null,
            config,
            secret_ref: reference || null,
          },
        }),
      );
    },
    onSuccess: onSaved,
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const kind =
      current?.kind ?? kinds.find((item) => item === fields.get('kind'));
    const provider = kinds.find((item) => item === kind);
    if (!provider) return;
    save.mutate({
      kind: provider,
      name: String(fields.get('name')),
      endpoint: String(fields.get('endpoint') ?? '').trim(),
      namespaces: String(fields.get('namespaces'))
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean),
      alertNames: String(fields.get('alertNames') ?? '')
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean),
      reference: String(fields.get('reference')).trim(),
    });
  }

  const namespaces = current?.config.namespace_allowlist;
  const alertNames = current?.config.alert_names;
  return (
    <form className="field-stack" onSubmit={submit}>
      {!current && (
        <>
          <label className="field">
            Connector name
            <input name="name" required maxLength={100} />
          </label>
          <label className="field">
            Provider
            <select
              name="kind"
              value={kind}
              onChange={(event) => {
                const selected = kinds.find(
                  (entry) => entry === event.target.value,
                );
                if (selected) setKind(selected);
              }}
            >
              {kinds.map((kind) => (
                <option key={kind}>{kind}</option>
              ))}
            </select>
          </label>
        </>
      )}
      {!receiver && (
        <label className="field">
          Approved endpoint
          <input
            name="endpoint"
            type="url"
            maxLength={500}
            defaultValue={current?.endpoint ?? ''}
          />
        </label>
      )}
      <label className="field">
        Allowed namespaces
        <input
          name="namespaces"
          required
          defaultValue={Array.isArray(namespaces) ? namespaces.join(', ') : ''}
        />
      </label>
      <p>Separate namespace names with commas.</p>
      {receiver && (
        <label className="field">
          Approved alert names for incident titles (optional)
          <input
            name="alertNames"
            defaultValue={
              Array.isArray(alertNames) ? alertNames.join(', ') : ''
            }
          />
        </label>
      )}
      <label className="field">
        Secret reference
        <input
          name="reference"
          maxLength={128}
          placeholder={
            receiver
              ? 'local-vault://alertmanager/…'
              : 'local-vault://scope/reference'
          }
          autoComplete="off"
          required={receiver && !current}
        />
      </label>
      <p>
        {current
          ? 'Leave the reference blank to keep the active credential.'
          : 'Use the reference provisioned by your operator.'}
      </p>
      <Failure error={save.error} />
      {save.isSuccess && <p role="status">Connector saved.</p>}
      <Button type="submit" disabled={save.isPending}>
        {current ? 'Verify and update' : 'Save connector'}
      </Button>
    </form>
  );
}

function waitForJob(job: Job | undefined) {
  return job && !['QUEUED', 'RUNNING'].includes(job.state) ? false : 2500;
}

export function Integrations({
  session,
  environment,
  admin,
  timezone,
  create,
}: Props & { create: boolean }) {
  const cache = useQueryClient();
  const [selected, setSelected] = useState('');
  const [jobId, setJobId] = useState('');
  const [editing, setEditing] = useState(false);
  const key = ['integrations', session.user.id, environment.id];
  const integrations = useQuery({
    queryKey: key,
    retry: false,
    refetchInterval: 30_000,
    queryFn: () =>
      listAll((page) =>
        api.GET('/integrations', {
          params: {
            query: { environment_id: environment.id, page, size: 100 },
          },
        }),
      ),
  });
  const rows = integrations.isError ? undefined : integrations.data;
  const current = rows?.find((item) => item.id === selected) ?? rows?.[0];
  const refresh = async () => {
    await cache.invalidateQueries({ queryKey: key });
  };
  const check = useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.POST('/integrations/{id}/test', {
          params: { header: csrf(session), path: { id } },
        }),
      ),
    onSuccess: refresh,
  });
  const revoke = useMutation({
    mutationFn: async (row: Integration) =>
      unwrap(
        await api.POST('/integrations/{id}/revoke', {
          params: { header: csrf(session), path: { id: row.id } },
          body: {
            version: row.version,
            reason: 'Revoked by a workspace administrator',
          },
        }),
      ),
    onSuccess: refresh,
  });
  const discover = useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.POST('/integrations/{id}/discover', {
          params: {
            header: {
              ...csrf(session),
              'Idempotency-Key': crypto.randomUUID(),
            },
            path: { id },
          },
        }),
      ),
    onSuccess: (result) => setJobId(result.id),
  });
  const job = useQuery({
    queryKey: ['discovery-job', environment.id, jobId],
    enabled: Boolean(jobId),
    retry: false,
    queryFn: async () =>
      unwrap(await api.GET('/jobs/{id}', { params: { path: { id: jobId } } })),
    refetchInterval: (query) =>
      query.state.error ? false : waitForJob(query.state.data),
  });

  if (create)
    return (
      <>
        <div className="page-heading">
          <h1>Add integration</h1>
          <p>
            {environment.name} · {environment.stage}
          </p>
        </div>
        <section className="panel field-stack">
          {admin ? (
            <ConnectorForm
              session={session}
              environment={environment}
              onSaved={refresh}
            />
          ) : (
            <p>Administrator access is required.</p>
          )}
          <a className="nav-link" href="/integrations">
            Back to integrations
          </a>
        </section>
      </>
    );

  return (
    <>
      <div className="page-heading">
        <h1>Integrations</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      <div className="management-grid">
        <section className="panel field-stack">
          <h2>Data sources</h2>
          {admin && (
            <a className="nav-link" href="/integrations/new">
              Add integration
            </a>
          )}
          <Failure error={integrations.error} />
          {integrations.isPending && <p role="status">Loading integrations…</p>}
          {rows?.length === 0 && (
            <p>No integrations are configured in this environment.</p>
          )}
          <ul className="management-list">
            {rows?.map((row) => (
              <li key={row.id}>
                <Button
                  variant="ghost"
                  aria-pressed={current?.id === row.id}
                  onClick={() => {
                    setSelected(row.id);
                    setEditing(false);
                    setJobId('');
                    check.reset();
                    revoke.reset();
                    discover.reset();
                  }}
                >
                  {row.name} <span className="stage-label">{row.state}</span>
                </Button>
              </li>
            ))}
          </ul>
        </section>
        {current && (
          <section className="panel field-stack">
            <h2>{current.name}</h2>
            <p>
              {current.kind} · {current.state}
            </p>
            <p>
              {current.checked_at
                ? `Checked ${new Date(current.checked_at).toLocaleString(undefined, { timeZone: timezone })}`
                : 'Waiting for a connection check.'}
            </p>
            {current.health_error && (
              <p role="status">{current.health_error}</p>
            )}
            {admin &&
              current.kind === 'ALERTMANAGER' &&
              current.state !== 'REVOKED' && (
                <p>
                  Receiver URL{' '}
                  <code>
                    {window.location.origin}/api/v1/webhooks/alertmanager/
                    {current.id}
                  </code>
                </p>
              )}
            {current.capabilities.length > 0 && (
              <p>{current.capabilities.join(', ')}</p>
            )}
            {current.capabilities.includes('aws.read') && (
              <a href="/chat?cloud=aws">Read AWS metrics in ChatOps</a>
            )}
            {current.capabilities.includes('github.deployments') && (
              <a href="/chat?cloud=github">Review deployments in ChatOps</a>
            )}
            {admin && current.state !== 'REVOKED' && (
              <>
                <div className="connector-actions">
                  <Button
                    disabled={check.isPending}
                    onClick={() => check.mutate(current.id)}
                  >
                    Test connection
                  </Button>
                  <Button onClick={() => setEditing(!editing)}>
                    {editing ? 'Close editor' : 'Edit connector'}
                  </Button>
                  {current.kind === 'KUBERNETES' && (
                    <Button
                      disabled={
                        discover.isPending ||
                        !current.capabilities.includes('k8s.resources')
                      }
                      onClick={() => discover.mutate(current.id)}
                    >
                      Discover resources
                    </Button>
                  )}
                  <Button
                    disabled={revoke.isPending}
                    onClick={() => {
                      if (
                        window.confirm(
                          `Revoke ${current.name} in ${environment.name}?`,
                        )
                      )
                        revoke.mutate(current);
                    }}
                  >
                    Revoke
                  </Button>
                </div>
                {editing && (
                  <ConnectorForm
                    key={`${current.id}-${current.version}`}
                    session={session}
                    environment={environment}
                    current={current}
                    onSaved={refresh}
                  />
                )}
              </>
            )}
            <Failure
              error={check.error ?? revoke.error ?? discover.error ?? job.error}
            />
            {check.data && (
              <ul>
                {check.data.checks.map((entry, index) => (
                  <li key={index}>
                    {String(entry.name)} · {String(entry.status)}
                    {entry.code ? ` · ${String(entry.code)}` : ''}
                  </li>
                ))}
              </ul>
            )}
            {jobId && (
              <p role="status">
                Discovery {job.data?.state ?? 'QUEUED'}
                {job.data?.error_code ? ` · ${job.data.error_code}` : ''}
              </p>
            )}
            {job.data?.state === 'SUCCEEDED' && (
              <a className="nav-link" href="/resources">
                View discovered resources
              </a>
            )}
          </section>
        )}
      </div>
    </>
  );
}
