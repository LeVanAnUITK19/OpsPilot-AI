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

type Run = components['schemas']['PerformanceRun'];
type Target = components['schemas']['Target'];
type Profile = Run['config']['template'];
type Props = {
  environment: Environment;
  session: Session;
  timezone: string;
  admin: boolean;
  operator: boolean;
  approver: boolean;
};
const profiles: Profile[] = [
  'SMOKE',
  'LOAD',
  'CACHE_BENCHMARK',
  'BOUNDED_STRESS',
  'BOUNDED_SPIKE',
  'SHORT_SOAK',
];
const active = ['PENDING_APPROVAL', 'APPROVED', 'QUEUED', 'RUNNING'];
const measurements = [
  ['started_requests', 'Requests started'],
  ['completed_requests', 'Requests completed'],
  ['failed_requests', 'Requests failed'],
  ['limited_requests', 'Requests limited by runner'],
  ['requested_rps', 'Requested arrival rate'],
  ['throughput_rps', 'Measured requests per second'],
  ['error_rate', 'Error ratio'],
  ['p50_ms', 'P50 latency (ms)'],
  ['p95_ms', 'P95 latency (ms)'],
  ['p99_ms', 'P99 latency (ms)'],
  ['peak_vus', 'Peak sampled VUs'],
  ['dropped_iterations', 'Dropped iterations'],
  ['duration_seconds', 'Elapsed seconds'],
] as const;

function number(value: unknown) {
  return typeof value === 'number'
    ? value.toLocaleString(undefined, { maximumFractionDigits: 3 })
    : '—';
}

function record(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

function value(form: FormData, name: string) {
  return String(form.get(name) ?? '').trim();
}

function usable(target: Target) {
  return (
    target.active &&
    Boolean(
      target.verified_until && Date.parse(target.verified_until) > Date.now(),
    )
  );
}

export function Performance({
  id,
  create,
  ...props
}: Props & { id?: string; create: boolean }) {
  if (id) return <RunDetail id={id} {...props} />;
  return <Lab {...props} create={create} />;
}

function Lab({
  environment,
  session,
  timezone,
  admin,
  operator,
  create,
}: Props & { create: boolean }) {
  const [targetPage, setTargetPage] = useState(1);
  const [runPage, setRunPage] = useState(1);
  const [left, setLeft] = useState('');
  const [right, setRight] = useState('');
  const cache = useQueryClient();
  const key = ['performance', environment.id, session.user.id];
  const targets = useQuery({
    queryKey: [...key, 'targets', targetPage],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/performance/targets', {
          signal,
          params: {
            query: { environment_id: environment.id, page: targetPage },
          },
        }),
      ),
    retry: false,
  });
  const runs = useQuery({
    queryKey: [...key, 'runs', runPage],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/performance/runs', {
          signal,
          params: { query: { environment_id: environment.id, page: runPage } },
        }),
      ),
    enabled: !create && targets.isSuccess,
    refetchInterval: (query) =>
      query.state.data?.items.some((run) => active.includes(run.state))
        ? 3000
        : false,
    retry: false,
  });
  const comparison = useQuery({
    queryKey: [...key, 'compare', left, right],
    enabled: !create && Boolean(left && right && left !== right),
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/performance/compare', {
          signal,
          params: { query: { left, right } },
        }),
      ),
    retry: false,
  });
  const targetAction = useMutation({
    mutationFn: async ({
      action,
      target,
      fields,
    }: {
      action: 'register' | 'verify' | 'revoke';
      target?: Target;
      fields?: FormData;
    }) => {
      const header = csrf(session);
      if (action === 'register' && fields) {
        return unwrap(
          await api.POST('/performance/targets', {
            params: { header },
            body: {
              environment_id: environment.id,
              name: value(fields, 'name'),
              allowlist_ref: value(fields, 'reference'),
              canonical_origin: value(fields, 'origin'),
              path_template: value(fields, 'path'),
            },
          }),
        );
      }
      if (!target) throw new Error('Select a sandbox target.');
      const params = { header, path: { id: target.id } };
      if (action === 'verify')
        return unwrap(
          await api.POST('/performance/targets/{id}/verify', { params }),
        );
      return unwrap(
        await api.POST('/performance/targets/{id}/revoke', {
          params,
          body: {
            version: target.version,
            reason: value(fields ?? new FormData(), 'reason'),
          },
        }),
      );
    },
    onSuccess: () => cache.invalidateQueries({ queryKey: key }),
  });
  if (create) {
    return (
      <section className="panel field-stack">
        <a href="/performance">Back to Performance Lab</a>
        <h1>Request a sandbox run</h1>
        <Failure error={targets.error} />
        {operator && environment.stage === 'SANDBOX' && targets.data && (
          <RunRequest
            targets={targets.data.items.filter(usable)}
            session={session}
          />
        )}
      </section>
    );
  }
  return (
    <>
      <div className="page-heading">
        <h1>Performance Lab</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      {targets.isPending && <p role="status">Loading sandbox targets…</p>}
      <Failure error={targets.error ?? runs.error ?? targetAction.error} />
      {targets.isSuccess && (
        <div className="management-grid">
          <section
            className="panel field-stack"
            aria-label="Registered sandbox targets"
          >
            <h2>Sandbox targets</h2>
            {operator && targets.data.items.some(usable) && (
              <a href="/performance/new">Request a run</a>
            )}
            {targets.data.items.length === 0 && (
              <p>No targets registered in this environment.</p>
            )}
            {admin && environment.stage === 'SANDBOX' && (
              <form
                className="field-stack"
                onSubmit={(event) => {
                  event.preventDefault();
                  targetAction.mutate({
                    action: 'register',
                    fields: new FormData(event.currentTarget),
                  });
                }}
              >
                <label className="field">
                  Target name
                  <input name="name" required maxLength={100} />
                </label>
                <label className="field">
                  Allowlist reference
                  <input name="reference" required maxLength={63} />
                </label>
                <label className="field">
                  Approved TLS origin
                  <input name="origin" type="url" required />
                </label>
                <label className="field">
                  Approved read-only path
                  <input name="path" required maxLength={160} />
                </label>
                <Button disabled={targetAction.isPending} type="submit">
                  Register target
                </Button>
              </form>
            )}
            <ul className="management-list">
              {targets.data.items.map((target) => (
                <li key={target.id}>
                  <strong>{target.name}</strong>
                  <p>
                    {usable(target)
                      ? 'Verified until '
                      : 'Verification required'}
                    {usable(target) && target.verified_until && (
                      <Timestamp
                        value={target.verified_until}
                        timezone={timezone}
                      />
                    )}
                  </p>
                  {admin && (
                    <>
                      <Button
                        disabled={targetAction.isPending}
                        onClick={() =>
                          targetAction.mutate({ action: 'verify', target })
                        }
                      >
                        Verify ownership
                      </Button>
                      {target.active && (
                        <form
                          className="field-stack"
                          onSubmit={(event) => {
                            event.preventDefault();
                            targetAction.mutate({
                              action: 'revoke',
                              target,
                              fields: new FormData(event.currentTarget),
                            });
                          }}
                        >
                          <label className="field">
                            Revocation reason
                            <input name="reason" required maxLength={1000} />
                          </label>
                          <Button
                            type="submit"
                            disabled={targetAction.isPending}
                          >
                            Revoke target
                          </Button>
                        </form>
                      )}
                    </>
                  )}
                </li>
              ))}
            </ul>
            <PageControls
              page={targetPage}
              setPage={setTargetPage}
              size={targets.data.size}
              total={targets.data.total}
            />
          </section>
          <section
            className="panel field-stack"
            aria-label="Recorded performance runs"
          >
            <h2>Runs</h2>
            {runs.isPending && <p role="status">Loading runs…</p>}
            {runs.data?.items.length === 0 && <p>No performance runs yet.</p>}
            <ul className="management-list">
              {runs.data?.items.map((run) => (
                <li key={run.id}>
                  <a href={'/performance/' + run.id}>
                    {run.config.template} · {run.state}
                  </a>
                  <p>
                    <Timestamp value={run.created_at} timezone={timezone} /> ·
                    SLO {run.slo_result ?? 'Pending'}
                  </p>
                </li>
              ))}
            </ul>
            {runs.data && (
              <>
                <PageControls
                  page={runPage}
                  setPage={setRunPage}
                  size={runs.data.size}
                  total={runs.data.total}
                />
                <h2>Compare runs</h2>
                {(
                  [
                    [left, setLeft],
                    [right, setRight],
                  ] as const
                ).map(([id, setId], index) => (
                  <label className="field" key={index}>
                    {index ? 'Second run' : 'First run'}
                    <select
                      value={id}
                      onChange={(event) => setId(event.target.value)}
                    >
                      <option value="">Select a run</option>
                      {runs.data?.items.map((run) => (
                        <option key={run.id} value={run.id}>
                          {run.config.template} · {run.state} ·{' '}
                          {run.id.slice(0, 8)}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
                <Failure error={comparison.error} />
                {comparison.data && (
                  <>
                    <p>
                      {comparison.data.comparable
                        ? 'Comparable configuration'
                        : 'Different run conditions'}
                    </p>
                    <ul>
                      {comparison.data.differences.map((difference) => (
                        <li key={difference}>{difference}</li>
                      ))}
                    </ul>
                    <ul className="management-list">
                      {comparison.data.metrics.map((metric) => (
                        <li key={metric.source + metric.name}>
                          Run {metric.source.slice(0, 8)} ·{' '}
                          {metric.name.replaceAll('_', ' ')} ·{' '}
                          {number(metric.value)} {metric.unit}
                        </li>
                      ))}
                    </ul>
                  </>
                )}
              </>
            )}
          </section>
        </div>
      )}
    </>
  );
}

function RunRequest({
  targets,
  session,
}: {
  targets: Target[];
  session: Session;
}) {
  const [preview, setPreview] = useState<Run['config']>();
  const [key, setKey] = useState('');
  const submit = useMutation({
    mutationFn: async (body: Run['config']) =>
      unwrap(
        await api.POST('/performance/runs', {
          params: { header: { ...csrf(session), 'Idempotency-Key': key } },
          body,
        }),
      ),
    onSuccess: (run) => window.location.assign('/performance/' + run.id),
  });
  if (!targets.length)
    return <p>Verify a sandbox target before requesting a run.</p>;
  function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const template = profiles.find(
      (profile) => profile === value(form, 'template'),
    );
    if (!template) return;
    setPreview({
      target_id: value(form, 'target'),
      template,
      virtual_users: Number(value(form, 'vus')),
      duration_seconds: Number(value(form, 'duration')),
      thresholds: {
        p95_ms: Number(value(form, 'latency')),
        error_rate: Number(value(form, 'error')),
      },
    });
    setKey(crypto.randomUUID());
  }
  return (
    <>
      <form className="field-stack" onSubmit={prepare}>
        <label className="field">
          Verified sandbox target
          <select name="target" required>
            {targets.map((target) => (
              <option key={target.id} value={target.id}>
                {target.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          Fixed profile
          <select name="template">
            {profiles.map((profile) => (
              <option key={profile}>{profile}</option>
            ))}
          </select>
        </label>
        <label className="field">
          Virtual users
          <input
            name="vus"
            type="number"
            min={1}
            max={20}
            defaultValue={1}
            required
          />
        </label>
        <label className="field">
          Duration in seconds
          <input
            name="duration"
            type="number"
            min={10}
            max={120}
            defaultValue={10}
            required
          />
        </label>
        <label className="field">
          P95 threshold in milliseconds
          <input
            name="latency"
            type="number"
            min={1}
            max={10000}
            defaultValue={500}
            required
          />
        </label>
        <label className="field">
          Maximum error ratio
          <input
            name="error"
            type="number"
            min={0}
            max={1}
            step="any"
            defaultValue={0.01}
            required
          />
        </label>
        <Button type="submit">Review configuration</Button>
      </form>
      {preview && (
        <section className="field-stack" aria-label="Configuration preview">
          <p>
            {targets.find((target) => target.id === preview.target_id)?.name} ·{' '}
            {preview.template} · {preview.virtual_users} VUs ·{' '}
            {preview.duration_seconds}s
          </p>
          <p>
            P95 ≤ {preview.thresholds.p95_ms} ms · Error ratio ≤{' '}
            {preview.thresholds.error_rate}
          </p>
          <Button
            disabled={submit.isPending}
            onClick={() => submit.mutate(preview)}
          >
            Submit for approval
          </Button>
          <Failure error={submit.error} />
        </section>
      )}
    </>
  );
}

function RunDetail({
  id,
  environment,
  session,
  timezone,
  operator,
  approver,
}: Props & { id: string }) {
  const cache = useQueryClient();
  const key = ['performance', environment.id, session.user.id, id];
  const run = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/performance/runs/{id}', {
          signal,
          params: { path: { id } },
        }),
      ),
    retry: false,
    refetchInterval: (query) =>
      query.state.data && active.includes(query.state.data.state)
        ? 1500
        : false,
  });
  const row =
    !run.isError && run.data?.environment_id === environment.id
      ? run.data
      : undefined;
  const mutate = useMutation({
    mutationFn: async ({
      action,
      reason,
      snapshot,
    }: {
      action: 'APPROVE' | 'REJECT' | 'CANCEL';
      reason: string;
      snapshot: Run;
    }) => {
      const params = { path: { id }, header: csrf(session) };
      const fields = { version: snapshot.version, reason };
      if (action === 'CANCEL')
        return unwrap(
          await api.POST('/performance/runs/{id}/cancel', {
            params,
            body: fields,
          }),
        );
      return unwrap(
        await api.POST('/performance/runs/{id}/decision', {
          params,
          body: {
            ...fields,
            decision: action,
            payload_hash: snapshot.config_hash,
          },
        }),
      );
    },
    onSuccess: () => cache.invalidateQueries({ queryKey: key }),
  });
  const owns = row?.requester_id === session.user.id;
  const result = row?.result;
  const analyzed = record(result?.scaling);
  return (
    <section className="panel field-stack">
      <a href="/performance">Back to Performance Lab</a>
      <h1>Performance run</h1>
      {run.isPending && <p role="status">Loading run…</p>}
      <Failure error={run.error ?? mutate.error} />
      {run.isSuccess && !row && (
        <p>This run is unavailable in the selected environment.</p>
      )}
      {row && (
        <>
          <p>
            {row.config.template} · {row.state} · SLO{' '}
            {row.slo_result ?? 'Pending'}
          </p>
          <p>
            {row.config.virtual_users} requested VUs ·{' '}
            {row.config.duration_seconds}s · P95 ≤{' '}
            {row.config.thresholds.p95_ms} ms · Error ratio ≤{' '}
            {row.config.thresholds.error_rate}
          </p>
          <p>
            Approval expiry{' '}
            <Timestamp value={row.expires_at} timezone={timezone} />
          </p>
          <small>Configuration hash {row.config_hash}</small>
          {((approver && !owns && row.state === 'PENDING_APPROVAL') ||
            ((owns || approver) && active.includes(row.state))) && (
            <form
              className="field-stack"
              onSubmit={(event) => {
                event.preventDefault();
                const clicked = (event.nativeEvent as SubmitEvent).submitter;
                const action = clicked?.getAttribute('value');
                if (
                  action === 'APPROVE' ||
                  action === 'REJECT' ||
                  action === 'CANCEL'
                ) {
                  mutate.mutate({
                    action,
                    reason: value(new FormData(event.currentTarget), 'reason'),
                    snapshot: row,
                  });
                }
              }}
            >
              <label className="field">
                Reason
                <input name="reason" maxLength={1000} required />
              </label>
              {approver && !owns && row.state === 'PENDING_APPROVAL' && (
                <>
                  <Button
                    type="submit"
                    value="APPROVE"
                    disabled={mutate.isPending}
                  >
                    Approve run
                  </Button>
                  <Button
                    type="submit"
                    value="REJECT"
                    disabled={mutate.isPending}
                  >
                    Reject run
                  </Button>
                </>
              )}
              {(owns || approver) && (
                <Button
                  type="submit"
                  value="CANCEL"
                  disabled={mutate.isPending || row.cancel_requested}
                >
                  Cancel run
                </Button>
              )}
            </form>
          )}
          {row.cancel_requested && <p role="status">Cancellation requested.</p>}
          {result && (
            <>
              {result.partial === true && <p>Partial result</p>}
              {typeof result.reason === 'string' && (
                <p>{result.reason.replaceAll('_', ' ')}</p>
              )}
              <ul className="management-list">
                {measurements.map(([field, label]) => (
                  <li key={field}>
                    {label} · {number(result[field])}
                  </li>
                ))}
              </ul>
              {analyzed && (
                <ul className="management-list">
                  <li>
                    Peak ready replicas · {number(analyzed.peak_ready_replicas)}
                  </li>
                  <li>
                    Observed scale-out seconds ·{' '}
                    {number(analyzed.observed_scale_out_seconds)}
                  </li>
                  <li>
                    Observed stable seconds ·{' '}
                    {number(analyzed.observed_stable_seconds)}
                  </li>
                </ul>
              )}
              <ScalingTimeline
                rows={
                  Array.isArray(result.scaling_timeline)
                    ? result.scaling_timeline
                    : []
                }
                timezone={timezone}
              />
              {operator && !active.includes(row.state) && (
                <a href={'/chat?performance=' + row.id}>
                  Ask ChatOps about this result
                </a>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}

export function ScalingTimeline({
  rows,
  timezone,
}: {
  rows: unknown[];
  timezone: string;
}) {
  if (!rows.length) return <p>No aligned HPA samples for this window.</p>;
  return (
    <section className="field-stack">
      <h2>HPA timeline</h2>
      <ul className="management-list">
        {rows.map((row, index) => {
          const item = record(row);
          if (!item || typeof item.at !== 'string') return null;
          const conditions = Array.isArray(item.conditions)
            ? item.conditions.map(record).filter(Boolean)
            : [];
          return (
            <li key={index}>
              <Timestamp value={item.at} timezone={timezone} />
              <p>
                Desired {number(item.desired)} · Current {number(item.current)}{' '}
                · Ready {number(item.ready)}
              </p>
              <p>
                CPU utilization {number(item.cpu_utilization_percent)} · Memory
                utilization {number(item.memory_utilization_percent)}
              </p>
              {conditions.map((condition, i) => (
                <small key={i}>
                  {String(condition?.type)} {String(condition?.status)} ·{' '}
                </small>
              ))}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
