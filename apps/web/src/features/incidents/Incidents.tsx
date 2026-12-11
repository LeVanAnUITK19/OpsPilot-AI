import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Button } from '../../components/ui/Button';
import { PageControls, Timestamp } from '../../components/ui/RecordControls';
import { StartInvestigation } from '../agents/Investigation';
import { IncidentRemediation } from '../remediation/Remediation';
import { Failure } from '../../components/ui/RequestFeedback';
import type { components } from '../../lib/identity.generated';
import {
  api,
  csrf,
  unwrap,
  type Environment,
  type Session,
} from '../../lib/identity-api';

type Incident = components['schemas']['Incident'];
type Severity = Incident['severity'];
type Status = Incident['status'];
type Disposition = components['schemas']['Close']['disposition'];

const severities: Severity[] = ['SEV1', 'SEV2', 'SEV3', 'SEV4'];
const statuses: Status[] = [
  'OPEN',
  'INVESTIGATING',
  'TRIAGED',
  'WAITING_APPROVAL',
  'REMEDIATING',
  'VERIFYING',
  'RESOLVED',
  'CLOSED',
];

type Props = {
  environment: Environment;
  session: Session;
  timezone: string;
  canWrite: boolean;
};

function IncidentForm({ environment, session }: Props) {
  const initialEnd = new Date();
  const [windowEnd] = useState(() => initialEnd.toISOString().slice(0, 16));
  const [windowStart] = useState(() =>
    new Date(initialEnd.getTime() - 15 * 60_000).toISOString().slice(0, 16),
  );
  const [validation, setValidation] = useState('');
  const [requestKey, setRequestKey] = useState<{ body: string; key: string }>();
  const resources = useQuery({
    queryKey: ['incident-resources', session.user.id, environment.id],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/resources', {
          signal,
          params: { query: { environment_id: environment.id, size: 100 } },
        }),
      ),
    retry: false,
  });
  const save = useMutation({
    mutationFn: async ({
      payload,
      key,
    }: {
      payload: components['schemas']['IncidentCreate'];
      key: string;
    }) =>
      unwrap(
        await api.POST('/incidents', {
          params: { header: { ...csrf(session), 'Idempotency-Key': key } },
          body: payload,
        }),
      ),
    onSuccess: (row) => window.location.assign('/incidents/' + row.id),
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const start = new Date(String(fields.get('start')) + 'Z');
    const end = new Date(String(fields.get('end')) + 'Z');
    if (!(start.getTime() < end.getTime())) {
      setValidation('Enter a start time before the end time.');
      return;
    }
    const severity = severities.find((item) => item === fields.get('severity'));
    if (!severity) return;
    setValidation('');
    const payload = {
      environment_id: environment.id,
      resource_id: String(fields.get('resource') ?? '') || null,
      title: String(fields.get('title')).trim(),
      severity,
      window: { start: start.toISOString(), end: end.toISOString() },
    };
    const body = JSON.stringify(payload);
    const key =
      requestKey?.body === body ? requestKey.key : crypto.randomUUID();
    setRequestKey({ body, key });
    save.mutate({ payload, key });
  }

  return (
    <form className="field-stack" onSubmit={submit}>
      <h2>Create incident</h2>
      <label className="field">
        Title
        <input name="title" required maxLength={200} />
      </label>
      <label className="field">
        Severity
        <select name="severity" defaultValue="SEV3">
          {severities.map((item) => (
            <option key={item}>{item}</option>
          ))}
        </select>
      </label>
      <label className="field">
        Resource (optional)
        <select name="resource" disabled={!resources.data}>
          <option value="">No resource</option>
          {resources.data?.items.map((item) => (
            <option key={item.id} value={item.id}>
              {item.namespace}/{item.name} · {item.kind}
            </option>
          ))}
        </select>
      </label>
      <Failure error={resources.error} />
      <label className="field">
        Start (UTC)
        <input
          name="start"
          type="datetime-local"
          defaultValue={windowStart}
          required
        />
      </label>
      <label className="field">
        End (UTC)
        <input
          name="end"
          type="datetime-local"
          defaultValue={windowEnd}
          required
        />
      </label>
      {validation && <p role="alert">{validation}</p>}
      <Failure error={save.error} />
      <Button type="submit" disabled={save.isPending}>
        Create incident
      </Button>
    </form>
  );
}

export function Incidents(props: Props) {
  const { environment, session, timezone, canWrite } = props;
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState<Status>();
  const [severity, setSeverity] = useState<Severity>();
  const [resource, setResource] = useState('');
  const [from, setFrom] = useState('');
  const [creating, setCreating] = useState(false);
  const incidents = useQuery({
    queryKey: [
      'incidents',
      session.user.id,
      environment.id,
      page,
      status,
      severity,
    ],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/incidents', {
          signal,
          params: {
            query: { environment_id: environment.id, status, severity, page },
          },
        }),
      ),
    refetchInterval: 15_000,
    retry: false,
  });
  const data = incidents.isError ? undefined : incidents.data;
  const rows = data?.items.filter(
    (row) =>
      (!resource || row.resource_id === resource.trim()) &&
      (!from || row.created_at.slice(0, 10) >= from),
  );

  return (
    <>
      <div className="page-heading">
        <h1>Incidents</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      <section className="panel field-stack">
        <div className="connector-actions">
          <label className="field">
            Status
            <select
              value={status ?? ''}
              onChange={(event) => {
                setStatus(statuses.find((item) => item === event.target.value));
                setPage(1);
              }}
            >
              <option value="">All statuses</option>
              {statuses.map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <label className="field">
            Severity
            <select
              value={severity ?? ''}
              onChange={(event) => {
                setSeverity(
                  severities.find((item) => item === event.target.value),
                );
                setPage(1);
              }}
            >
              <option value="">All severities</option>
              {severities.map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <label className="field">
            Resource ID on this page
            <input
              value={resource}
              onChange={(event) => setResource(event.target.value)}
            />
          </label>
          <label className="field">
            Created on or after (UTC, this page)
            <input
              type="date"
              value={from}
              onChange={(event) => setFrom(event.target.value)}
            />
          </label>
          {canWrite && (
            <Button onClick={() => setCreating(!creating)}>
              {creating ? 'Hide form' : 'New incident'}
            </Button>
          )}
        </div>
        {canWrite && creating && <IncidentForm {...props} />}
        {incidents.isPending && <p role="status">Loading incidents…</p>}
        <Failure error={incidents.error} />
        {rows?.length === 0 && (
          <p>
            {data?.total
              ? 'No incidents match on this page.'
              : 'No incidents match the selected filters.'}
          </p>
        )}
        {rows && rows.length > 0 && (
          <ul className="management-list">
            {rows.map((row) => (
              <li key={row.id}>
                <a href={'/incidents/' + row.id}>{row.title}</a>
                <p>
                  {row.severity} · {row.status} ·{' '}
                  <Timestamp value={row.created_at} timezone={timezone} />
                </p>
              </li>
            ))}
          </ul>
        )}
        {data && (
          <PageControls
            page={page}
            size={data.size}
            total={data.total}
            setPage={setPage}
          />
        )}
      </section>
    </>
  );
}

function IncidentActions({
  row,
  session,
  onChanged,
}: {
  row: Incident;
  session: Session;
  onChanged: () => Promise<void>;
}) {
  const [action, setAction] = useState<'edit' | 'close'>();
  const edit = useMutation({
    mutationFn: async (fields: FormData) => {
      const severity = severities.find(
        (item) => item === fields.get('severity'),
      );
      return unwrap(
        await api.PATCH('/incidents/{id}', {
          params: { path: { id: row.id }, header: csrf(session) },
          body: {
            version: row.version,
            title: String(fields.get('title')).trim(),
            severity,
          },
        }),
      );
    },
    onSuccess: async () => {
      setAction(undefined);
      await onChanged();
    },
  });
  const close = useMutation({
    mutationFn: async (fields: FormData) => {
      const disposition: Disposition =
        row.status === 'RESOLVED'
          ? 'RECOVERED'
          : fields.get('disposition') === 'FALSE_POSITIVE'
            ? 'FALSE_POSITIVE'
            : 'CANCELLED';
      return unwrap(
        await api.POST('/incidents/{id}/close', {
          params: { path: { id: row.id }, header: csrf(session) },
          body: {
            version: row.version,
            reason: String(fields.get('reason')).trim(),
            disposition,
          },
        }),
      );
    },
    onSuccess: async () => {
      setAction(undefined);
      await onChanged();
    },
  });
  const closable = ['OPEN', 'TRIAGED', 'RESOLVED'].includes(row.status);
  return (
    <div className="field-stack">
      <div className="connector-actions">
        <Button
          onClick={() => setAction(action === 'edit' ? undefined : 'edit')}
        >
          Edit incident
        </Button>
        {closable && (
          <Button
            onClick={() => setAction(action === 'close' ? undefined : 'close')}
          >
            Close incident
          </Button>
        )}
      </div>
      {action === 'edit' && (
        <form
          className="field-stack"
          onSubmit={(event) => {
            event.preventDefault();
            edit.mutate(new FormData(event.currentTarget));
          }}
        >
          <label className="field">
            Title
            <input
              name="title"
              defaultValue={row.title}
              maxLength={200}
              required
            />
          </label>
          <label className="field">
            Severity
            <select name="severity" defaultValue={row.severity}>
              {severities.map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <Button type="submit" disabled={edit.isPending}>
            Save changes
          </Button>
          <Failure error={edit.error} />
        </form>
      )}
      {action === 'close' && closable && (
        <form
          className="field-stack"
          onSubmit={(event) => {
            event.preventDefault();
            close.mutate(new FormData(event.currentTarget));
          }}
        >
          {row.status !== 'RESOLVED' && (
            <label className="field">
              Disposition
              <select name="disposition">
                <option value="FALSE_POSITIVE">False positive</option>
                <option value="CANCELLED">Cancelled</option>
              </select>
            </label>
          )}
          <label className="field">
            Reason
            <input name="reason" maxLength={1000} required />
          </label>
          <Button type="submit" disabled={close.isPending}>
            Confirm close
          </Button>
          <Failure error={close.error} />
        </form>
      )}
    </div>
  );
}

const eventLabels: Record<string, string> = {
  INVESTIGATION_QUEUED: 'Investigation queued',
  INVESTIGATION_SUCCEEDED: 'Investigation finished',
  INVESTIGATION_FAILED: 'Investigation failed',
  INVESTIGATION_CANCELLED: 'Investigation cancelled',
  INCIDENT_OPENED: 'Incident opened',
  INCIDENT_UPDATED: 'Incident updated',
  INCIDENT_CLOSED: 'Incident closed',
  ALERT_RESOLVED: 'Alert resolved',
  ALERT_FIRING: 'Alert firing',
};

export function IncidentDetail({
  environment,
  session,
  timezone,
  canWrite,
  id,
}: Props & { id: string }) {
  const cache = useQueryClient();
  const [page, setPage] = useState(1);
  const key = ['incident-detail', session.user.id, environment.id, id];
  const incident = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/incidents/{id}', { signal, params: { path: { id } } }),
      ),
    retry: false,
  });
  const row =
    !incident.isError && incident.data?.environment_id === environment.id
      ? incident.data
      : undefined;
  const timeline = useQuery({
    queryKey: [...key, 'timeline', page],
    enabled: Boolean(row),
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/incidents/{id}/timeline', {
          signal,
          params: { path: { id }, query: { page } },
        }),
      ),
    refetchInterval: 10_000,
    retry: false,
  });

  return (
    <>
      <div className="page-heading">
        <h1>Incident detail</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      <section className="panel field-stack">
        <a href="/incidents">Back to incidents</a>
        <Failure error={incident.error} />
        {incident.isPending && <p role="status">Loading incident…</p>}
        {incident.data && !row && !incident.isError && (
          <p>This incident is outside the selected environment.</p>
        )}
        {row && (
          <>
            <h2>{row.title}</h2>
            <p>
              {row.severity} · {row.status}
            </p>
            <p>
              <Timestamp value={row.window.start} timezone={timezone} /> –{' '}
              <Timestamp value={row.window.end} timezone={timezone} />
            </p>
            {row.resource_id && <p>Resource {row.resource_id}</p>}
            {row.close_reason && <p>Closure reason: {row.close_reason}</p>}
            {canWrite && row.status !== 'CLOSED' && (
              <IncidentActions
                key={row.version}
                row={row}
                session={session}
                onChanged={async () => {
                  await cache.invalidateQueries({ queryKey: key });
                }}
              />
            )}
            {canWrite && ['OPEN', 'TRIAGED'].includes(row.status) && (
              <StartInvestigation incident={row} session={session} />
            )}
            <IncidentRemediation
              incident={row}
              session={session}
              canWrite={canWrite}
              sandbox={environment.stage === 'SANDBOX'}
              recentRun={
                timeline.data?.items.findLast(
                  (event) =>
                    event.event_type === 'INVESTIGATION_SUCCEEDED' &&
                    typeof event.payload.investigation_id === 'string',
                )?.payload.investigation_id as string | undefined
              }
            />
            <h2>Timeline</h2>
            <Failure error={timeline.error} />
            {timeline.isPending && <p role="status">Loading timeline…</p>}
            {!timeline.isError && timeline.data && (
              <>
                {timeline.data.items.length === 0 ? (
                  <p>No events on this page.</p>
                ) : (
                  <ol>
                    {timeline.data.items.map((event) => (
                      <li key={event.id}>
                        {eventLabels[event.event_type] ?? event.event_type} ·{' '}
                        <Timestamp
                          value={event.created_at}
                          timezone={timezone}
                        />
                        {typeof event.payload.disposition === 'string' &&
                          ' · ' + event.payload.disposition}
                        {typeof event.payload.action_id === 'string' && (
                          <p>
                            <a href={'/approvals/' + event.payload.action_id}>
                              View proposal
                            </a>
                          </p>
                        )}
                        {typeof event.payload.verification_id === 'string' && (
                          <p>
                            <a
                              href={
                                '/verifications/' +
                                event.payload.verification_id
                              }
                            >
                              View verification
                            </a>
                          </p>
                        )}
                        {typeof event.payload.investigation_id === 'string' && (
                          <p>
                            <a
                              href={
                                '/investigations/' +
                                event.payload.investigation_id
                              }
                            >
                              View investigation
                            </a>
                          </p>
                        )}
                      </li>
                    ))}
                  </ol>
                )}
                <PageControls
                  page={page}
                  size={timeline.data.size}
                  total={timeline.data.total}
                  setPage={setPage}
                />
              </>
            )}
          </>
        )}
      </section>
    </>
  );
}
