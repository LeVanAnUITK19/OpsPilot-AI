import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Button } from '../../components/ui/Button';
import { Failure } from '../../components/ui/RequestFeedback';
import type { components } from '../../lib/identity.generated';
import {
  api,
  csrf,
  unwrap,
  type Environment,
  type Session,
} from '../../lib/identity-api';
import { PageControls, Timestamp } from '../../components/ui/RecordControls';
import {
  AssessmentModel,
  localModel,
  modelLabel,
  type Model,
} from './AssessmentModel';

export type Evidence = components['schemas']['Evidence'];

export function pending(state?: string) {
  return state === 'QUEUED' || state === 'RUNNING';
}

export function EvidenceCard({
  node,
  timezone,
}: {
  node: Evidence;
  timezone: string;
}) {
  return (
    <details className="field-stack">
      <summary>
        {node.source} · {String(node.content.status ?? 'Observed')} ·{' '}
        {node.summary}
      </summary>
      <p>
        <Timestamp value={node.observed_at} timezone={timezone} />
        {node.truncated && ' · Bounded result'}
      </p>
      <pre className="evidence-content">
        {JSON.stringify(node.content, null, 2)}
      </pre>
      <p>
        Content SHA-256 <code>{node.content_hash}</code>
      </p>
    </details>
  );
}

export function StartInvestigation({
  incident,
  session,
}: {
  incident: components['schemas']['Incident'];
  session: Session;
}) {
  const [open, setOpen] = useState(false);
  const [model, setModel] = useState<Model>(localModel);
  const [validation, setValidation] = useState('');
  const [submission, setSubmission] = useState<{
    key: string;
    fingerprint: string;
  }>();
  const run = useMutation({
    mutationFn: async ({
      body,
      key,
    }: {
      body: components['schemas']['InvestigationCreate'];
      key: string;
    }) =>
      unwrap(
        await api.POST('/incidents/{id}/investigations', {
          params: {
            path: { id: incident.id },
            header: { ...csrf(session), 'Idempotency-Key': key },
          },
          body,
        }),
      ),
    onSuccess: (job) => window.location.assign('/investigations/' + job.id),
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const from = String(fields.get('start') ?? '');
    const to = String(fields.get('end') ?? '');
    const start = new Date(from + 'Z');
    const end = new Date(to + 'Z');
    if ((from || to) && !(start.getTime() < end.getTime())) {
      setValidation('Choose both times and use a start that precedes the end.');
      return;
    }
    setValidation('');
    const body = {
      question: String(fields.get('question') ?? '').trim(),
      model,
      ...(from &&
        to && {
          window: { start: start.toISOString(), end: end.toISOString() },
        }),
    };
    const fingerprint = JSON.stringify(body);
    const key =
      submission?.fingerprint === fingerprint
        ? submission.key
        : crypto.randomUUID();
    setSubmission({ key, fingerprint });
    run.mutate({ body, key });
  }
  return (
    <div className="field-stack">
      <Button onClick={() => setOpen(!open)}>
        {open ? 'Hide investigation form' : 'Start investigation'}
      </Button>
      {open && (
        <form className="field-stack" onSubmit={submit}>
          <AssessmentModel
            session={session}
            value={model}
            onChange={setModel}
          />
          <label className="field">
            Question (optional)
            <textarea name="question" rows={3} maxLength={1000} />
          </label>
          <p>
            The incident window is used by default. The maximum window is one
            hour.
          </p>
          <label className="field">
            Custom start (UTC)
            <input name="start" type="datetime-local" />
          </label>
          <label className="field">
            Custom end (UTC)
            <input name="end" type="datetime-local" />
          </label>
          {validation && <p role="alert">{validation}</p>}
          <Failure error={run.error} />
          <Button type="submit" disabled={run.isPending}>
            Queue investigation
          </Button>
        </form>
      )}
    </div>
  );
}

export function Investigation({
  id,
  environment,
  session,
  timezone,
  canOperate,
}: {
  id: string;
  environment: Environment;
  session: Session;
  timezone: string;
  canOperate: boolean;
}) {
  const [page, setPage] = useState(1);
  const cache = useQueryClient();
  const key = ['investigation', session.user.id, environment.id, id];
  const run = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/investigations/{id}', {
          signal,
          params: { path: { id } },
        }),
      ),
    refetchInterval: (query) =>
      !query.state.error && pending(query.state.data?.state) ? 2500 : false,
    retry: false,
  });
  const row =
    !run.isError && run.data?.environment_id === environment.id
      ? run.data
      : undefined;
  const evidence = useQuery({
    queryKey: [...key, 'evidence', page, row?.state],
    enabled: Boolean(row),
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/investigations/{id}/evidence', {
          signal,
          params: { path: { id }, query: { page } },
        }),
      ),
    refetchInterval: pending(row?.state) ? 2500 : false,
    retry: false,
  });
  const cancel = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST('/investigations/{id}/cancel', {
          params: { path: { id }, header: csrf(session) },
        }),
      ),
    onSuccess: () => cache.invalidateQueries({ queryKey: key }),
  });
  const rca = row?.rca;
  return (
    <>
      <div className="page-heading">
        <h1>Investigation</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      <section className="panel field-stack">
        {run.isPending && <p role="status">Loading investigation…</p>}
        <Failure error={run.error} />
        {run.data && !row && !run.isError && (
          <p>This investigation belongs to a different environment.</p>
        )}
        {row && (
          <>
            <a href={'/incidents/' + row.incident_id}>View incident</a>
            <p role="status">
              {row.state}
              {row.cancel_requested && pending(row.state)
                ? ' · Cancellation requested'
                : ''}
            </p>
            {row.error_code && <p>{row.error_code}</p>}
            {canOperate && pending(row.state) && !row.cancel_requested && (
              <Button
                disabled={cancel.isPending}
                onClick={() => cancel.mutate()}
              >
                Request cancellation
              </Button>
            )}
            <Failure error={cancel.error} />
            {rca && (
              <>
                <h2>Root cause assessment</h2>
                {row.assessment_model && (
                  <p>Assessment model · {modelLabel(row.assessment_model)}</p>
                )}
                <p>
                  <strong>{rca.status}</strong> · {rca.summary}
                </p>
                <p>{rca.impact}</p>
                {rca.hypotheses.map((hypothesis, index) => (
                  <div className="field-stack" key={index}>
                    <p>
                      {hypothesis.statement} · {hypothesis.confidence}{' '}
                      confidence
                    </p>
                    <ul>
                      {hypothesis.supporting_evidence_ids.map((ref) => (
                        <li key={ref}>
                          <a href={'/evidence/' + ref}>
                            Supporting evidence {ref.slice(0, 8)}
                          </a>
                        </li>
                      ))}
                      {hypothesis.contradicting_evidence_ids.map((ref) => (
                        <li key={ref}>
                          <a href={'/evidence/' + ref}>
                            Contradicting evidence {ref.slice(0, 8)}
                          </a>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
                {rca.missing_evidence.length > 0 && (
                  <>
                    <h3>Missing evidence</h3>
                    <ul>
                      {rca.missing_evidence.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  </>
                )}
                {rca.recommendations.length > 0 && (
                  <>
                    <h3>Recommendations</h3>
                    <ul>
                      {rca.recommendations.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  </>
                )}
              </>
            )}
            <h2>Evidence</h2>
            {evidence.isPending && <p role="status">Loading evidence…</p>}
            <Failure error={evidence.error} />
            {!evidence.isError && evidence.data && (
              <>
                {evidence.data.items.length === 0 && (
                  <p>No evidence recorded.</p>
                )}
                {evidence.data.items.map((node) => (
                  <EvidenceCard key={node.id} node={node} timezone={timezone} />
                ))}
                <PageControls
                  page={page}
                  setPage={setPage}
                  size={evidence.data.size}
                  total={evidence.data.total}
                />
              </>
            )}
          </>
        )}
      </section>
    </>
  );
}

export function EvidenceDetail({
  id,
  environment,
  session,
  timezone,
}: {
  id: string;
  environment: Environment;
  session: Session;
  timezone: string;
}) {
  const evidence = useQuery({
    queryKey: ['evidence', session.user.id, environment.id, id],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/evidence/{id}', { signal, params: { path: { id } } }),
      ),
    retry: false,
  });
  const data =
    !evidence.isError && evidence.data?.environment_id === environment.id
      ? evidence.data
      : undefined;
  return (
    <>
      <div className="page-heading">
        <h1>Evidence</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      <section className="panel field-stack">
        {evidence.isPending && <p role="status">Loading evidence…</p>}
        <Failure error={evidence.error} />
        {evidence.data && !data && !evidence.isError && (
          <p>This evidence belongs to a different environment.</p>
        )}
        {data && <EvidenceCard node={data} timezone={timezone} />}
      </section>
    </>
  );
}
