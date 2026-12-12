import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Button } from '../../components/ui/Button';
import { PageControls, Timestamp } from '../../components/ui/RecordControls';
import { Failure } from '../../components/ui/RequestFeedback';
import type { components } from '../../lib/identity.generated';
import {
  api,
  csrf,
  unwrap,
  type Environment,
  type Session,
} from '../../lib/identity-api';

type Action = components['schemas']['Action'];
type Incident = components['schemas']['Incident'];
type Profile = components['schemas']['VerificationCreate']['profile'];
type ScopeProps = {
  environment: Environment;
  session: Session;
  timezone: string;
};

function ProfileField() {
  return (
    <label className="field">
      Verification profile
      <select name="profile">
        <option value="WORKLOAD_READINESS">Workload readiness</option>
        <option value="HTTP_SERVICE_RECOVERY">HTTP service recovery</option>
      </select>
    </label>
  );
}

function selectedProfile(fields: FormData): Profile {
  return fields.get('profile') === 'HTTP_SERVICE_RECOVERY'
    ? 'HTTP_SERVICE_RECOVERY'
    : 'WORKLOAD_READINESS';
}

export function IncidentRemediation({
  incident,
  session,
  recentRun,
  canWrite,
  sandbox,
}: {
  incident: Incident;
  session: Session;
  recentRun?: string;
  canWrite: boolean;
  sandbox: boolean;
}) {
  const [mode, setMode] = useState<'proposal' | 'verification'>();
  const [attempt, setAttempt] = useState<{ key: string; hash: string }>();
  const evidence = useQuery({
    queryKey: [
      'proposal-evidence',
      session.user.id,
      incident.environment_id,
      recentRun,
    ],
    enabled: Boolean(recentRun && mode === 'proposal'),
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/investigations/{id}/evidence', {
          signal,
          params: { path: { id: recentRun ?? '' }, query: { size: 100 } },
        }),
      ),
    retry: false,
  });
  const send = useMutation({
    mutationFn: async ({ fields, key }: { fields: FormData; key: string }) => {
      const path = { id: incident.id };
      const params = {
        path,
        header: { ...csrf(session), 'Idempotency-Key': key },
      };
      if (mode === 'proposal' && incident.resource_id) {
        const result = unwrap(
          await api.POST('/incidents/{id}/actions', {
            params,
            body: {
              resource_id: incident.resource_id,
              action_type: 'restart_deployment',
              reason: String(fields.get('reason')),
              expected_outcome: String(fields.get('expected')),
              verification_profile: selectedProfile(fields),
              evidence_ids: fields.getAll('evidence').map(String),
            },
          }),
        );
        return '/approvals/' + result.id;
      }
      const result = unwrap(
        await api.POST('/incidents/{id}/verifications', {
          params,
          body: { profile: selectedProfile(fields) },
        }),
      );
      return '/verifications/' + result.id;
    },
    onSuccess: (href) => window.location.assign(href),
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    if (mode === 'proposal' && !fields.getAll('evidence').length) return;
    const hash = JSON.stringify([mode, ...fields.entries()]);
    const key = attempt?.hash === hash ? attempt.key : crypto.randomUUID();
    setAttempt({ key, hash });
    send.mutate({ fields, key });
  }
  const triaged =
    canWrite && incident.status === 'TRIAGED' && incident.resource_id;
  return (
    <section className="field-stack">
      <a href={'/reports/' + incident.id}>View incident report</a>
      {triaged && (
        <div className="connector-actions">
          {sandbox && recentRun && (
            <Button
              onClick={() =>
                setMode(mode === 'proposal' ? undefined : 'proposal')
              }
            >
              Propose sandbox restart
            </Button>
          )}
          <Button
            onClick={() =>
              setMode(mode === 'verification' ? undefined : 'verification')
            }
          >
            Verify recovery
          </Button>
        </div>
      )}
      {triaged && mode && (
        <form className="field-stack" onSubmit={submit}>
          <ProfileField />
          {mode === 'proposal' && (
            <>
              <label className="field">
                Reason
                <textarea required maxLength={1000} name="reason" />
              </label>
              <label className="field">
                Expected outcome
                <textarea required maxLength={1000} name="expected" />
              </label>
              <label className="field">
                Supporting evidence
                <select multiple required name="evidence">
                  {evidence.data?.items
                    .filter((row) =>
                      ['OK', 'TRUNCATED'].includes(String(row.content.status)),
                    )
                    .map((row) => (
                      <option key={row.id} value={row.id}>
                        {row.source} · {row.summary}
                      </option>
                    ))}
                </select>
              </label>
              {evidence.isPending && <p role="status">Loading evidence…</p>}
              <Failure error={evidence.error} />
            </>
          )}
          <Failure error={send.error} />
          <Button type="submit" disabled={send.isPending}>
            {mode === 'proposal' ? 'Submit proposal' : 'Queue verification'}
          </Button>
        </form>
      )}
    </section>
  );
}

export function Approvals({
  environment,
  session,
  timezone,
  id,
  approver,
  admin,
}: ScopeProps & {
  id?: string;
  approver: boolean;
  admin: boolean;
}) {
  const cache = useQueryClient();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState('');
  const key = ['actions', session.user.id, environment.id];
  const actions = useQuery({
    queryKey: [...key, 'list', page, status],
    enabled: !id,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/actions', {
          signal,
          params: {
            query: {
              environment_id: environment.id,
              page,
              status: status || undefined,
            },
          },
        }),
      ),
    retry: false,
    refetchInterval: 5000,
  });
  const detail = useQuery({
    queryKey: [...key, id],
    enabled: Boolean(id),
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/actions/{id}', {
          signal,
          params: { path: { id: id ?? '' } },
        }),
      ),
    retry: false,
    refetchInterval: 3000,
  });
  const row =
    !detail.isError && detail.data?.environment_id === environment.id
      ? detail.data
      : undefined;
  const [decision, setDecision] = useState<
    'APPROVE' | 'REJECT' | 'CANCEL' | 'RECONCILE'
  >();
  const save = useMutation({
    mutationFn: async ({ row, reason }: { row: Action; reason: string }) => {
      const params = { path: { id: row.id }, header: csrf(session) };
      const body = { reason, version: row.version };
      if (decision === 'APPROVE' || decision === 'REJECT') {
        return unwrap(
          await api.POST('/actions/{id}/decision', {
            params,
            body: { ...body, decision, payload_hash: row.payload_hash },
          }),
        );
      }
      if (decision === 'CANCEL')
        return unwrap(await api.POST('/actions/{id}/cancel', { params, body }));
      return unwrap(
        await api.POST('/actions/{id}/reconcile', { params, body }),
      );
    },
    onSuccess: async () => {
      setDecision(undefined);
      await cache.invalidateQueries({ queryKey: key });
    },
  });
  const owned = session.user.id === row?.proposer_id;
  return (
    <>
      <div className="page-heading">
        <h1>Approvals</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      {!id ? (
        <section className="panel field-stack">
          {admin && environment.stage === 'SANDBOX' && (
            <a href="/settings/remediation">Configure sandbox policy</a>
          )}
          <label className="field">
            Status
            <select
              value={status}
              onChange={(event) => {
                setStatus(event.target.value);
                setPage(1);
              }}
            >
              <option value="">All proposals</option>
              {[
                'PENDING',
                'APPROVED',
                'EXECUTING',
                'SUCCEEDED',
                'FAILED',
                'UNKNOWN',
                'REJECTED',
                'EXPIRED',
                'CANCELLED',
              ].map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <Failure error={actions.error} />
          {actions.isPending && <p role="status">Loading proposals…</p>}
          {!actions.isError && actions.data && (
            <>
              {actions.data.items.length === 0 && (
                <p>No proposals match this scope.</p>
              )}
              <ul className="management-list">
                {actions.data.items.map((entry) => (
                  <li key={entry.id}>
                    <a href={'/approvals/' + entry.id}>
                      {String(entry.payload.target_namespace)}/
                      {String(entry.payload.target_name)}
                    </a>
                    <p>
                      {entry.status} ·{' '}
                      <Timestamp value={entry.created_at} timezone={timezone} />
                    </p>
                  </li>
                ))}
              </ul>
              <PageControls
                page={page}
                setPage={setPage}
                total={actions.data.total}
                size={actions.data.size}
              />
            </>
          )}
        </section>
      ) : (
        <section className="panel field-stack">
          <a href="/approvals">Back to approvals</a>
          <Failure error={detail.error ?? save.error} />
          {detail.isPending && <p role="status">Loading proposal…</p>}
          {detail.data && !row && !detail.isError && (
            <p>Select the proposal's environment to review it.</p>
          )}
          {row && (
            <>
              <h2>
                {String(row.payload.target_namespace)}/
                {String(row.payload.target_name)}
              </h2>
              <p role="status">{row.status}</p>
              <p>
                Policy revision {row.policy_version} · Expires{' '}
                <Timestamp value={row.expires_at} timezone={timezone} />
              </p>
              <p>
                Approved payload hash <code>{row.payload_hash}</code>
              </p>
              <pre className="evidence-content">
                {JSON.stringify(row.payload, null, 2)}
              </pre>
              {Array.isArray(row.payload.evidence_ids) && (
                <ul>
                  {row.payload.evidence_ids
                    .filter((item) => typeof item === 'string')
                    .map((ref) => (
                      <li key={ref}>
                        <a href={'/evidence/' + ref}>
                          Evidence {ref.slice(0, 8)}
                        </a>
                      </li>
                    ))}
                </ul>
              )}
              {row.decision && (
                <p>
                  {String(row.decision.decision)} ·{' '}
                  {String(row.decision.reason)}
                </p>
              )}
              {row.execution && (
                <pre className="evidence-content">
                  {JSON.stringify(row.execution, null, 2)}
                </pre>
              )}
              <a href={'/incidents/' + row.incident_id}>View incident</a>
              <div className="connector-actions">
                {row.status === 'PENDING' && owned && (
                  <Button onClick={() => setDecision('CANCEL')}>
                    Cancel proposal
                  </Button>
                )}
                {row.status === 'PENDING' &&
                  !owned &&
                  approver &&
                  new Date(row.expires_at).getTime() > detail.dataUpdatedAt && (
                    <>
                      <Button onClick={() => setDecision('APPROVE')}>
                        Approve restart
                      </Button>
                      <Button onClick={() => setDecision('REJECT')}>
                        Reject restart
                      </Button>
                    </>
                  )}
                {row.status === 'UNKNOWN' &&
                  !row.execution?.reconciled_at &&
                  !owned &&
                  approver && (
                    <Button onClick={() => setDecision('RECONCILE')}>
                      Reconcile observed result
                    </Button>
                  )}
              </div>
              {decision && (
                <form
                  className="field-stack"
                  onSubmit={(event: FormEvent<HTMLFormElement>) => {
                    event.preventDefault();
                    save.mutate({
                      row,
                      reason: String(
                        new FormData(event.currentTarget).get('reason'),
                      ),
                    });
                  }}
                >
                  <label className="field">
                    Reason
                    <textarea name="reason" required maxLength={1000} />
                  </label>
                  <div className="connector-actions">
                    <Button type="submit" disabled={save.isPending}>
                      Confirm {decision.toLowerCase()}
                    </Button>
                    <Button onClick={() => setDecision(undefined)}>Back</Button>
                  </div>
                </form>
              )}
            </>
          )}
        </section>
      )}
    </>
  );
}

export function SandboxPolicy({ session, environment, timezone }: ScopeProps) {
  const cache = useQueryClient();
  const key = ['sandbox-policy', session.user.id, environment.id];
  const resources = useQuery({
    queryKey: [...key, 'deployments'],
    retry: false,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/resources', {
          signal,
          params: {
            query: {
              environment_id: environment.id,
              kind: 'Deployment',
              size: 100,
            },
          },
        }),
      ),
  });
  const versions = useQuery({
    queryKey: key,
    retry: false,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/admin/policies', {
          signal,
          params: { query: { environment_id: environment.id } },
        }),
      ),
  });
  const latest = versions.data?.items.find((item) => item.active);
  const configured = latest?.config.remediation as
    { allowed_resource_ids?: string[]; enabled?: boolean } | undefined;
  const save = useMutation({
    mutationFn: async ({ enabled, ids }: { enabled: boolean; ids: string[] }) =>
      unwrap(
        await api.POST('/admin/policies', {
          params: { header: csrf(session) },
          body: {
            environment_id: environment.id,
            config: {
              remediation: {
                enabled,
                allowed_resource_ids: ids,
                allowed_actions: ['restart_deployment'],
              },
            },
          },
        }),
      ),
    onSuccess: () => cache.invalidateQueries({ queryKey: key }),
  });
  return (
    <>
      <div className="page-heading">
        <h1>Sandbox remediation policy</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      <section className="panel field-stack">
        <a href="/approvals">Back to approvals</a>
        <Failure error={versions.error ?? resources.error ?? save.error} />
        {(versions.isPending || resources.isPending) && (
          <p role="status">Loading sandbox policy…</p>
        )}
        {latest && (
          <p>
            Revision {latest.version} ·{' '}
            <Timestamp value={latest.created_at} timezone={timezone} />
          </p>
        )}
        {versions.data && resources.data && (
          <form
            className="field-stack"
            key={latest?.id}
            onSubmit={(event: FormEvent<HTMLFormElement>) => {
              event.preventDefault();
              const fields = new FormData(event.currentTarget);
              save.mutate({
                enabled: fields.has('enabled'),
                ids: fields.getAll('resource').map(String),
              });
            }}
          >
            <label>
              <input
                type="checkbox"
                name="enabled"
                defaultChecked={configured?.enabled}
              />{' '}
              Enable sandbox restart
            </label>
            <label className="field">
              Allowed deployments
              <select
                name="resource"
                multiple
                defaultValue={configured?.allowed_resource_ids ?? []}
              >
                {resources.data.items
                  .filter((item) => !item.stale)
                  .map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.namespace}/{item.name}
                    </option>
                  ))}
              </select>
            </label>
            <Button type="submit" disabled={save.isPending}>
              Activate new policy revision
            </Button>
          </form>
        )}
      </section>
    </>
  );
}

export function Recovery({
  environment,
  session,
  timezone,
  id,
}: ScopeProps & { id: string }) {
  const verification = useQuery({
    queryKey: ['verification', session.user.id, environment.id, id],
    retry: false,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/verifications/{id}', {
          signal,
          params: { path: { id } },
        }),
      ),
    refetchInterval: (q) =>
      !q.state.error &&
      ['PENDING', 'RUNNING'].includes(q.state.data?.state ?? '')
        ? 3000
        : false,
  });
  const row =
    !verification.isError &&
    verification.data?.environment_id === environment.id
      ? verification.data
      : undefined;
  return (
    <>
      <div className="page-heading">
        <h1>Recovery verification</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      <section className="panel field-stack">
        <Failure error={verification.error} />
        {verification.isPending && <p role="status">Loading verification…</p>}
        {verification.data && !row && !verification.isError && (
          <p>Select the verification's environment.</p>
        )}
        {row && (
          <>
            <a href={'/incidents/' + row.incident_id}>View incident</a>
            <p role="status">
              {row.profile} · {row.state}
            </p>
            {row.checks.length === 0 ? (
              <p>Waiting for verification windows.</p>
            ) : (
              row.checks.map((check, i) => (
                <div key={i}>
                  <p>
                    {String(check.status)} ·{' '}
                    {String(check.source ?? 'Verification worker')}
                    {typeof check.observed_at === 'string' && (
                      <>
                        {' '}
                        ·{' '}
                        <Timestamp
                          value={check.observed_at}
                          timezone={timezone}
                        />
                      </>
                    )}
                  </p>
                  <pre className="evidence-content">
                    {JSON.stringify(check, null, 2)}
                  </pre>
                </div>
              ))
            )}
          </>
        )}
      </section>
    </>
  );
}

export function IncidentReport({
  environment,
  session,
  id,
}: ScopeProps & { id: string }) {
  const report = useQuery({
    queryKey: ['incident-report', session.user.id, environment.id, id],
    retry: false,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/incidents/{id}/report', {
          signal,
          params: { path: { id } },
        }),
      ),
  });
  const data =
    !report.isError &&
    report.data?.report_json.environment_id === environment.id
      ? report.data
      : undefined;
  function download(content: string, extension: string) {
    const href = URL.createObjectURL(
      new Blob([content], { type: 'text/plain' }),
    );
    const element = document.createElement('a');
    element.href = href;
    element.download = 'incident-' + id + '.' + extension;
    element.click();
    window.setTimeout(() => URL.revokeObjectURL(href), 1000);
  }
  return (
    <>
      <div className="page-heading">
        <h1>Incident report</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      <section className="panel field-stack">
        <Failure error={report.error} />
        {report.isPending && <p role="status">Loading incident report…</p>}
        {report.data && !data && !report.isError && (
          <p>Select the report's environment.</p>
        )}
        {data && (
          <>
            <a href={'/incidents/' + id}>View incident</a>
            <p>Revision {data.revision}</p>
            <div className="connector-actions">
              <Button onClick={() => download(data.markdown, 'md')}>
                Download Markdown
              </Button>
              <Button
                onClick={() =>
                  download(JSON.stringify(data.report_json, null, 2), 'json')
                }
              >
                Download JSON
              </Button>
            </div>
            <pre className="evidence-content">{data.markdown}</pre>
          </>
        )}
      </section>
    </>
  );
}
