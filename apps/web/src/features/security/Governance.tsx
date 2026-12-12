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

type Props = {
  environment: Environment;
  session: Session;
  timezone: string;
  permitted: boolean;
};
type SecurityEvent = components['schemas']['SecurityEvent'];
type Review = components['schemas']['SecurityReview']['classification'];
const decisions: Review[] = ['INCONCLUSIVE', 'SUSPECTED', 'BENIGN'];
const classifications = ['PROVIDER_CONFIRMED', ...decisions] as const;

function display(value: unknown) {
  if (typeof value === 'number') return value.toLocaleString();
  return typeof value === 'string' ? value.replaceAll('_', ' ') : 'Unavailable';
}

export function SecurityCenter({
  environment,
  session,
  timezone,
  permitted,
}: Props) {
  const [page, setPage] = useState(1);
  const [filter, setFilter] = useState('');
  const cache = useQueryClient();
  const key = ['security-events', session.user.id, environment.id];
  const query = useQuery({
    queryKey: [...key, page],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/security/events', {
          signal,
          params: { query: { environment_id: environment.id, page } },
        }),
      ),
    retry: false,
  });
  const review = useMutation({
    mutationFn: async ({
      event,
      classification,
      reason,
    }: {
      event: SecurityEvent;
      classification: Review;
      reason: string;
    }) =>
      unwrap(
        await api.POST('/security/events/{id}/review', {
          params: { path: { id: event.id }, header: csrf(session) },
          body: { classification, reason },
        }),
      ),
    onSuccess: () => cache.invalidateQueries({ queryKey: key }),
  });
  const events = query.isError ? undefined : query.data?.items;
  const filtered = events?.filter(
    (event) => !filter || event.classification === filter,
  );
  const actionCounts = new Map<string, number>();
  for (const event of filtered ?? []) {
    const waf = event.metadata.waf;
    if (!Array.isArray(waf)) continue;
    for (const item of waf) {
      if (typeof item?.action !== 'string' || typeof item?.matches !== 'number')
        continue;
      const source = event.synthetic ? 'Synthetic · ' : 'Cloudflare · ';
      const action = source + item.action;
      actionCounts.set(action, (actionCounts.get(action) ?? 0) + item.matches);
    }
  }

  return (
    <>
      <div className="page-heading">
        <h1>Security Center</h1>
        <p>{environment.name}</p>
      </div>
      <section className="panel field-stack">
        {query.isPending && <p role="status">Loading security observations…</p>}
        <Failure error={query.error ?? review.error} />
        {events && (
          <>
            <div className="connector-actions">
              <label className="field">
                Classification on this page
                <select
                  value={filter}
                  onChange={(event) => setFilter(event.target.value)}
                >
                  <option value="">All observations</option>
                  {classifications.map((item) => (
                    <option key={item} value={item}>
                      {display(item)}
                    </option>
                  ))}
                </select>
              </label>
              {permitted && (
                <a href="/chat?security=recent">
                  Review recent signals in ChatOps
                </a>
              )}
            </div>
            {events.length === 0 && (
              <p>
                No defensive observations are available for this environment.
                Source status is shown in{' '}
                <a href="/integrations">Integrations</a>.
              </p>
            )}
            {events.length > 0 && !filtered?.length && (
              <p>
                No observations on this page match the selected classification.
              </p>
            )}
            {actionCounts.size > 0 && (
              <section aria-label="WAF match totals">
                <h2>WAF matches on this page</h2>
                <ul>
                  {[...actionCounts].map(([name, count]) => (
                    <li key={name}>
                      {display(name)} · {display(count)}
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <ul className="management-list">
              {filtered?.map((event) => (
                <li key={event.id}>
                  <strong>{display(event.classification)}</strong>
                  <p>
                    {event.synthetic
                      ? 'Synthetic replay'
                      : display(event.metadata.source)}{' '}
                    ·{' '}
                    <Timestamp value={event.observed_at} timezone={timezone} />
                  </p>
                  <p>
                    Requests {display(event.metadata.requests)} · Matches{' '}
                    {display(event.metadata.matches)} · Action{' '}
                    {display(event.metadata.action)}
                  </p>
                  <p>
                    Equivalent windows{' '}
                    {display(event.metadata.baseline_samples)} · Median requests{' '}
                    {display(event.metadata.baseline_requests)} ·{' '}
                    {display(event.metadata.basis)}
                  </p>
                  {Array.isArray(event.metadata.waf) &&
                    event.metadata.waf.length > 0 && (
                      <details>
                        <summary>WAF sources and rules</summary>
                        <ul>
                          {event.metadata.waf.map((match, index) => (
                            <li key={index}>
                              {display(match.source)} · {display(match.action)}{' '}
                              · {display(match.matches)} matches
                              {typeof match.rule === 'string' && (
                                <>
                                  {' '}
                                  · Rule <code>{match.rule}</code>
                                </>
                              )}
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}
                  {permitted &&
                    event.classification !== 'PROVIDER_CONFIRMED' && (
                      <form
                        className="field-stack"
                        onSubmit={(change) => {
                          change.preventDefault();
                          const fields = new FormData(change.currentTarget);
                          const classification = decisions.find(
                            (item) => item === fields.get('classification'),
                          );
                          if (classification)
                            review.mutate({
                              event,
                              classification,
                              reason: String(fields.get('reason')).trim(),
                            });
                        }}
                      >
                        <label className="field">
                          Review classification
                          <select
                            name="classification"
                            defaultValue={event.classification}
                          >
                            {decisions.map((item) => (
                              <option key={item} value={item}>
                                {display(item)}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className="field">
                          Review reason
                          <input name="reason" maxLength={1000} required />
                        </label>
                        <Button type="submit" disabled={review.isPending}>
                          Save review
                        </Button>
                      </form>
                    )}
                </li>
              ))}
            </ul>
            {query.data && (
              <PageControls
                page={page}
                setPage={setPage}
                size={query.data.size}
                total={query.data.total}
              />
            )}
          </>
        )}
      </section>
    </>
  );
}

export function Runbooks({
  environment,
  session,
  timezone,
  permitted,
  canAsk,
}: Props & { canAsk: boolean }) {
  const [page, setPage] = useState(1);
  const [filter, setFilter] = useState('');
  const cache = useQueryClient();
  const key = ['runbooks', session.user.id, environment.id];
  const query = useQuery({
    queryKey: [...key, page],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/runbooks', {
          signal,
          params: { query: { environment_id: environment.id, page } },
        }),
      ),
    retry: false,
  });
  const save = useMutation({
    mutationFn: async ({ title, body }: { title: string; body: string }) =>
      unwrap(
        await api.POST('/runbooks', {
          params: { header: csrf(session) },
          body: { environment_id: environment.id, title, redacted_text: body },
        }),
      ),
    onSuccess: () => cache.invalidateQueries({ queryKey: key }),
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    save.mutate({
      title: String(form.get('title')).trim(),
      body: String(form.get('body')).trim(),
    });
  }
  const books = query.isError ? undefined : query.data?.items;
  const visible = books?.filter((row) =>
    row.title.toLowerCase().includes(filter.toLowerCase()),
  );

  return (
    <>
      <div className="page-heading">
        <h1>Runbooks</h1>
        <p>{environment.name}</p>
      </div>
      <section className="panel field-stack">
        {query.isPending && <p role="status">Loading runbook revisions…</p>}
        <Failure error={query.error ?? save.error} />
        {books && (
          <>
            {permitted && (
              <form className="field-stack" onSubmit={submit}>
                <h2>Publish a revision</h2>
                <label className="field">
                  Runbook title
                  <input name="title" maxLength={100} required />
                </label>
                <label className="field">
                  Redacted text
                  <textarea name="body" maxLength={200000} rows={5} required />
                </label>
                <Button type="submit" disabled={save.isPending}>
                  Save revision
                </Button>
                {save.data && (
                  <p role="status">Saved revision {save.data.revision}.</p>
                )}
              </form>
            )}
            <label className="field">
              Filter titles on this page
              <input
                value={filter}
                onChange={(event) => setFilter(event.target.value)}
              />
            </label>
            {canAsk && filter.trim() && (
              <a
                href={
                  '/chat?runbook=' +
                  encodeURIComponent(filter.trim().slice(0, 100))
                }
              >
                Search the environment catalog in ChatOps
              </a>
            )}
            {!visible?.length && <p>No runbook revisions match.</p>}
            <ul className="management-list">
              {visible?.map((book) => (
                <li key={book.id}>
                  <strong>{book.title}</strong>
                  <p>
                    Revision {book.revision} ·{' '}
                    <Timestamp value={book.created_at} timezone={timezone} />
                  </p>
                  <small>Checksum {book.checksum}</small>
                  {canAsk && (
                    <p>
                      <a
                        href={'/chat?runbook=' + encodeURIComponent(book.title)}
                      >
                        Find cited excerpts
                      </a>
                    </p>
                  )}
                </li>
              ))}
            </ul>
            {query.data && (
              <PageControls
                page={page}
                setPage={setPage}
                size={query.data.size}
                total={query.data.total}
              />
            )}
          </>
        )}
      </section>
    </>
  );
}
