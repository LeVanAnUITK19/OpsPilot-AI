import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import type { Scope } from '../../app/scope';
import { Button } from '../../components/ui/Button';
import { Failure } from '../../components/ui/RequestFeedback';
import {
  api,
  csrf,
  listAll,
  membership,
  roles,
  unwrap,
  type Role,
  type Session,
  type User,
} from '../../lib/identity-api';

function MemberEditor({
  user,
  session,
  scope,
  refresh,
}: {
  user: User;
  session: Session;
  scope: Scope;
  refresh: () => Promise<void>;
}) {
  const access = membership(user, scope.workspaceId);
  const grantIds = Array.isArray(access?.environment_ids)
    ? access.environment_ids
    : [];
  const environmentId = scope.environment?.id;
  const hasGrant = environmentId ? grantIds.includes(environmentId) : false;

  const update = useMutation({
    mutationFn: async (changes: {
      active: boolean;
      role: Role;
      can_approve: boolean;
    }) =>
      unwrap(
        await api.PATCH('/admin/users/{id}', {
          params: { path: { id: user.id }, header: csrf(session) },
          body: { workspace_id: scope.workspaceId, ...changes },
        }),
      ),
    onSuccess: refresh,
  });
  const grant = useMutation({
    mutationFn: async (environmentId: string) =>
      unwrap(
        await api.PUT('/admin/environment-grants', {
          params: { header: csrf(session) },
          body: {
            user_id: user.id,
            environment_id: environmentId,
            enabled: !hasGrant,
          },
        }),
      ),
    onSuccess: refresh,
  });

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const role = roles.find((option) => option === fields.get('role'));
    if (!role) return;
    const active = fields.has('active');
    if (
      user.active &&
      !active &&
      !window.confirm(`Disable ${user.email} and revoke their sessions?`)
    )
      return;
    update.mutate({ role, active, can_approve: fields.has('approval') });
  }

  return (
    <>
      <form className="field-stack" onSubmit={save}>
        <label className="field">
          Workspace role
          <select
            name="role"
            defaultValue={
              typeof access?.role === 'string' ? access.role : 'VIEWER'
            }
          >
            {roles.map((role) => (
              <option key={role}>{role}</option>
            ))}
          </select>
        </label>
        <label>
          <input type="checkbox" name="active" defaultChecked={user.active} />{' '}
          Active account
        </label>
        <label>
          <input
            type="checkbox"
            name="approval"
            defaultChecked={access?.can_approve === true}
          />{' '}
          Independent approval eligibility
        </label>
        <Failure error={update.error} />
        <Button type="submit" disabled={update.isPending}>
          Save member
        </Button>
      </form>
      <div className="grant-editor field-stack">
        <h3>Environment access</h3>
        <p>
          {scope.environment?.name ?? 'Select an environment in the top bar.'}
        </p>
        {access?.role === 'ADMIN' ? (
          <p>Administrators have workspace-wide access.</p>
        ) : (
          environmentId && (
            <>
              <p>
                {hasGrant ? 'Explicit access granted.' : 'No explicit access.'}
              </p>
              <Button
                disabled={grant.isPending || (!hasGrant && !user.active)}
                onClick={() => grant.mutate(environmentId)}
              >
                {hasGrant ? 'Revoke access' : 'Grant access'}
              </Button>
            </>
          )
        )}
        <Failure error={grant.error} />
      </div>
    </>
  );
}

export function Team({ scope, session }: { scope: Scope; session: Session }) {
  const [selected, setSelected] = useState('');
  const query = useQueryClient();
  const key = ['team', session.user.id, scope.workspaceId] as const;
  const members = useQuery({
    queryKey: key,
    retry: false,
    queryFn: () =>
      listAll((page) =>
        api.GET('/admin/users', {
          params: {
            query: { workspace_id: scope.workspaceId, page, size: 100 },
          },
        }),
      ),
  });
  const users = members.isError ? undefined : members.data;
  const member = users?.find((user) => user.id === selected) ?? users?.[0];
  const refresh = async () => {
    await query.invalidateQueries({ queryKey: key });
    await query.invalidateQueries({ queryKey: ['session'] });
  };
  const create = useMutation({
    gcTime: 0,
    mutationFn: async (body: {
      email: string;
      password: string;
      role: Role;
      can_approve: boolean;
    }) =>
      unwrap(
        await api.POST('/admin/users', {
          params: { header: csrf(session) },
          body: { workspace_id: scope.workspaceId, ...body },
        }),
      ),
    onSuccess: async (result) => {
      await refresh();
      setSelected(result.id);
    },
  });

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const role = roles.find((option) => option === fields.get('role'));
    if (!role) return;
    try {
      await create.mutateAsync({
        email: String(fields.get('email')),
        password: String(fields.get('password')),
        role,
        can_approve: fields.has('approval'),
      });
      form.reset();
      create.reset();
    } catch {
      // The mutation exposes the API error below the form.
    }
  }

  const activeMembership = member && membership(member, scope.workspaceId);
  return (
    <>
      <div className="page-heading">
        <h1>Members &amp; access</h1>
        <p>{scope.workspace?.name}</p>
      </div>
      <div className="management-grid">
        <section className="panel field-stack" aria-label="Manage member">
          <h2>Workspace members</h2>
          <Failure error={members.error} />
          {members.isPending && <p role="status">Loading members…</p>}
          {member && (
            <>
              <label className="field">
                Member
                <select
                  value={member.id}
                  onChange={(event) => setSelected(event.target.value)}
                >
                  {users?.map((user) => (
                    <option key={user.id} value={user.id}>
                      {user.email}
                    </option>
                  ))}
                </select>
              </label>
              <MemberEditor
                key={`${member.id}:${member.active}:${activeMembership?.role}:${activeMembership?.can_approve}`}
                user={member}
                session={session}
                scope={scope}
                refresh={refresh}
              />
            </>
          )}
        </section>
        <section className="panel field-stack" aria-labelledby="add-member">
          <h2 id="add-member">Create member</h2>
          <form className="field-stack" onSubmit={(event) => void add(event)}>
            <label className="field">
              New member email
              <input name="email" type="email" required />
            </label>
            <label className="field">
              Temporary password
              <input
                name="password"
                type="password"
                autoComplete="new-password"
                minLength={12}
                maxLength={256}
                required
              />
            </label>
            <label className="field">
              New member role
              <select name="role" defaultValue="VIEWER">
                {roles.map((role) => (
                  <option key={role}>{role}</option>
                ))}
              </select>
            </label>
            <label>
              <input type="checkbox" name="approval" /> Independent approval
              eligibility
            </label>
            <Failure error={create.error} />
            <Button type="submit" disabled={create.isPending}>
              Create member
            </Button>
          </form>
        </section>
      </div>
    </>
  );
}
