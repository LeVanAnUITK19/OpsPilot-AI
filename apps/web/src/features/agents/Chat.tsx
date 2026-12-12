import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Button } from '../../components/ui/Button';
import { Failure } from '../../components/ui/RequestFeedback';
import {
  api,
  csrf,
  unwrap,
  type Environment,
  type Session,
} from '../../lib/identity-api';
import { PageControls, Timestamp } from '../../components/ui/RecordControls';
import { pending } from './Investigation';
import { AssessmentModel, localModel, type Model } from './AssessmentModel';

const reference =
  /^Evidence ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i;

export function Chat({
  environment,
  session,
  timezone,
  canOperate,
}: {
  environment: Environment;
  session: Session;
  timezone: string;
  canOperate: boolean;
}) {
  const [selected, setSelected] = useState<string>();
  const [page, setPage] = useState(1);
  const [conversationPage, setConversationPage] = useState(1);
  const cache = useQueryClient();
  const key = ['chat', session.user.id, environment.id];
  const sessions = useQuery({
    queryKey: [...key, 'sessions', conversationPage],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/chat/sessions', {
          signal,
          params: {
            query: { environment_id: environment.id, page: conversationPage },
          },
        }),
      ),
    retry: false,
  });
  const rows = sessions.isError ? undefined : sessions.data?.items;
  const selectedId =
    rows?.find((row) => row.id === selected)?.id ?? rows?.[0]?.id;
  const create = useMutation({
    mutationFn: async (title: string) =>
      unwrap(
        await api.POST('/chat/sessions', {
          params: { header: csrf(session) },
          body: { environment_id: environment.id, title },
        }),
      ),
    onSuccess: async (row) => {
      setConversationPage(1);
      setSelected(row.id);
      setPage(1);
      await cache.invalidateQueries({ queryKey: [...key, 'sessions'] });
    },
  });
  const messagesKey = [...key, 'messages', selectedId];
  const messages = useQuery({
    queryKey: [...messagesKey, page],
    enabled: Boolean(selectedId),
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/chat/sessions/{id}/messages', {
          signal,
          params: { path: { id: selectedId ?? '' }, query: { page } },
        }),
      ),
    refetchInterval: (query) =>
      query.state.error
        ? false
        : query.state.data?.items.some((item) => pending(item.state))
          ? 2500
          : false,
    retry: false,
  });
  const cancel = useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.POST('/chat/messages/{id}/cancel', {
          params: { path: { id }, header: csrf(session) },
        }),
      ),
    onSuccess: () => cache.invalidateQueries({ queryKey: messagesKey }),
  });

  return (
    <>
      <div className="page-heading">
        <h1>ChatOps</h1>
        <p>
          {environment.name} · {environment.stage}
        </p>
      </div>
      <div className="management-grid">
        <section className="panel field-stack">
          <h2>Conversations</h2>
          {canOperate && (
            <form
              className="field-stack"
              onSubmit={(event: FormEvent<HTMLFormElement>) => {
                event.preventDefault();
                create.mutate(
                  String(new FormData(event.currentTarget).get('title')).trim(),
                );
              }}
            >
              <label className="field">
                Conversation title
                <input name="title" required maxLength={100} />
              </label>
              <Button type="submit" disabled={create.isPending}>
                New conversation
              </Button>
            </form>
          )}
          {sessions.isPending && <p role="status">Loading conversations…</p>}
          <Failure error={sessions.error ?? create.error} />
          {rows?.length === 0 && <p>No conversations in this environment.</p>}
          {rows?.map((row) => (
            <Button
              key={row.id}
              variant="ghost"
              aria-pressed={row.id === selectedId}
              onClick={() => {
                setSelected(row.id);
                setPage(1);
              }}
            >
              {row.title}
            </Button>
          ))}
          {sessions.data && (
            <PageControls
              page={conversationPage}
              setPage={setConversationPage}
              size={sessions.data.size}
              total={sessions.data.total}
            />
          )}
        </section>
        {selectedId && (
          <section className="panel field-stack">
            <h2>Messages</h2>
            <Failure error={messages.error ?? cancel.error} />
            {messages.isPending && <p role="status">Loading messages…</p>}
            {messages.data?.items.length === 0 && <p>No messages yet.</p>}
            {!messages.isError && messages.data && (
              <>
                <ol className="management-list">
                  {[...messages.data.items].reverse().map((message) => (
                    <li key={message.id}>
                      <strong>
                        {message.role === 'USER' ? 'You' : 'Assistant'} ·{' '}
                        {message.state}
                      </strong>
                      <p>
                        <Timestamp
                          value={message.created_at}
                          timezone={timezone}
                        />
                      </p>
                      {message.text.split('\n').map((line, index) => {
                        const id =
                          message.role === 'ASSISTANT'
                            ? reference.exec(line)?.[1]
                            : undefined;
                        return id ? (
                          <p key={index}>
                            <a href={'/evidence/' + id}>
                              View evidence {id.slice(0, 8)}
                            </a>
                          </p>
                        ) : (
                          <p key={index}>{line}</p>
                        );
                      })}
                      {pending(message.state) &&
                        canOperate &&
                        !message.cancel_requested && (
                          <Button
                            disabled={cancel.isPending}
                            onClick={() => cancel.mutate(message.id)}
                          >
                            Cancel reply
                          </Button>
                        )}
                      {message.cancel_requested && pending(message.state) && (
                        <p>Cancellation requested.</p>
                      )}
                    </li>
                  ))}
                </ol>
                <PageControls
                  page={page}
                  setPage={setPage}
                  size={messages.data.size}
                  total={messages.data.total}
                />
              </>
            )}
            {canOperate && (
              <Question
                key={selectedId}
                session={session}
                environment={environment}
                id={selectedId}
                onSent={async () => {
                  setPage(1);
                  await cache.invalidateQueries({ queryKey: messagesKey });
                }}
              />
            )}
          </section>
        )}
      </div>
    </>
  );
}

function Question({
  session,
  environment,
  id,
  onSent,
}: {
  session: Session;
  environment: Environment;
  id: string;
  onSent: () => Promise<void>;
}) {
  const [text, setText] = useState(() => {
    const params = new URLSearchParams(window.location.search);
    const runbook = params.get('runbook');
    if (runbook)
      return 'Runbook: ' + runbook.slice(0, 100).replace(/[\r\n]/g, ' ');
    if (params.get('security') === 'recent')
      return 'Security events in the last hour';
    if (params.get('cloud') === 'aws') return 'AWS CPU usage';
    if (params.get('cloud') === 'github') return 'GitHub deployments';
    const run = params.get('performance');
    if (run && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(run)) {
      return 'Performance run: ' + run;
    }
    const topic = params.get('cache');
    if (topic === 'CDN')
      return 'What does the recent CDN cache telemetry show?';
    if (topic === 'REDIS')
      return 'Compare the recent Redis cache hit ratio, origin latency and DB queries.';
    return '';
  });
  const [resource, setResource] = useState('');
  const [model, setModel] = useState<Model>(localModel);
  const [attempt, setAttempt] = useState<{
    key: string;
    fingerprint: string;
  }>();
  const resources = useQuery({
    queryKey: ['chat-resources', session.user.id, environment.id],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET('/resources', {
          signal,
          params: { query: { environment_id: environment.id, size: 100 } },
        }),
      ),
    retry: false,
  });
  const send = useMutation({
    mutationFn: async ({
      key,
      question,
      selected,
    }: {
      key: string;
      question: string;
      selected: Model;
    }) =>
      unwrap(
        await api.POST('/chat/sessions/{id}/messages', {
          params: {
            path: { id },
            header: { ...csrf(session), 'Idempotency-Key': key },
          },
          body: { text: question, model: selected },
        }),
      ),
    onSuccess: async () => {
      setText('');
      setAttempt(undefined);
      await onSent();
    },
  });
  return (
    <form
      className="field-stack"
      onSubmit={(event) => {
        event.preventDefault();
        const question =
          text.trim() + (resource ? '\nResource: ' + resource : '');
        if (!text.trim()) return;
        const fingerprint = JSON.stringify([question, model]);
        const key =
          attempt?.fingerprint === fingerprint
            ? attempt.key
            : crypto.randomUUID();
        setAttempt({ key, fingerprint });
        send.mutate({ question, key, selected: model });
      }}
    >
      <label className="field">
        Discovered resource
        <select
          value={resource}
          onChange={(event) => setResource(event.target.value)}
          disabled={!resources.data}
        >
          <option value="">Select a resource for telemetry</option>
          {resources.data?.items
            .filter((item) => !item.stale)
            .map((item) => (
              <option key={item.id} value={item.id}>
                {item.namespace}/{item.name} · {item.kind}
              </option>
            ))}
        </select>
      </label>
      <Failure error={resources.error} />
      <AssessmentModel session={session} value={model} onChange={setModel} />
      <label className="field">
        Question
        <textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          maxLength={3900}
          required
          rows={4}
        />
      </label>
      <Failure error={send.error} />
      <Button type="submit" disabled={send.isPending}>
        Send question
      </Button>
    </form>
  );
}
