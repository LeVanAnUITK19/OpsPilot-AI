import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Failure } from '../../components/ui/RequestFeedback';
import { api, unwrap, type Session } from '../../lib/identity-api';
import { PageControls, Timestamp } from '../../components/ui/RecordControls';

export function Audit({
  workspaceId,
  session,
  timezone,
}: {
  workspaceId: string;
  session: Session;
  timezone: string;
}) {
  const [page, setPage] = useState(1);
  const [filter, setFilter] = useState('');
  const rows = useQuery({
    queryKey: ['audit', session.user.id, workspaceId, page],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/admin/audit-logs', {
          signal,
          params: { query: { workspace_id: workspaceId, page } },
        }),
      ),
    retry: false,
  });
  const match = filter.trim().toLowerCase();
  const visible = rows.isError
    ? undefined
    : rows.data?.items.filter((entry) =>
        [
          entry.operation,
          entry.result,
          entry.actor_id ?? 'system',
          entry.created_at,
        ].some((value) => value.toLowerCase().includes(match)),
      );
  return (
    <>
      <div className="page-heading">
        <h1>Audit</h1>
        <p>Read-only workspace activity</p>
      </div>
      <section className="panel field-stack">
        <label className="field">
          Filter this page by actor, operation, result or date
          <input
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          />
        </label>
        <Failure error={rows.error} />
        {rows.isPending && <p role="status">Loading audit entries…</p>}
        {visible?.length === 0 && <p>No audit entries match on this page.</p>}
        <ul className="management-list">
          {visible?.map((entry) => (
            <li key={entry.id}>
              <strong>
                {entry.operation} · {entry.result}
              </strong>
              <p>
                <Timestamp value={entry.created_at} timezone={timezone} /> ·{' '}
                {entry.actor_id ?? 'System'}
              </p>
              <p>
                {entry.resource_type} {entry.resource_id} · Request{' '}
                {entry.request_id}
              </p>
            </li>
          ))}
        </ul>
        {rows.data && (
          <PageControls
            page={page}
            setPage={setPage}
            size={rows.data.size}
            total={rows.data.total}
          />
        )}
      </section>
    </>
  );
}
