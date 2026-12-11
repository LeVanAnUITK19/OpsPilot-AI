import { useMutation, useQueryClient } from '@tanstack/react-query';
import type { FormEvent } from 'react';
import type { Scope } from '../../app/scope';
import { Button } from '../../components/ui/Button';
import { Failure } from '../../components/ui/RequestFeedback';
import {
  api,
  csrf,
  stages,
  unwrap,
  type Session,
  type Stage,
} from '../../lib/identity-api';

export function Projects({
  scope,
  session,
  mode,
}: {
  scope: Scope;
  session: Session;
  mode: 'projects' | 'environments' | 'onboarding';
}) {
  const query = useQueryClient();
  const createProject = useMutation({
    mutationFn: async (name: string) =>
      unwrap(
        await api.POST('/projects', {
          params: { header: csrf(session) },
          body: { workspace_id: scope.workspaceId, name },
        }),
      ),
    onSuccess: async (project) => {
      await query.invalidateQueries({
        queryKey: ['projects', session.user.id, project.workspace_id],
      });
      scope.selectProject(project.id);
    },
  });
  const createEnvironment = useMutation({
    mutationFn: async ({ name, stage }: { name: string; stage: Stage }) =>
      unwrap(
        await api.POST('/environments', {
          params: { header: csrf(session) },
          body: { project_id: scope.projectId, name, stage },
        }),
      ),
    onSuccess: async (environment) => {
      await query.invalidateQueries({
        queryKey: ['environments', session.user.id, environment.project_id],
      });
      scope.selectEnvironment(environment.id);
    },
  });

  async function submitProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    try {
      await createProject.mutateAsync(String(new FormData(form).get('name')));
      form.reset();
    } catch {
      // The mutation exposes the API error below the form.
    }
  }

  async function submitEnvironment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const stage = stages.find((option) => option === fields.get('stage'));
    if (!stage) return;

    try {
      await createEnvironment.mutateAsync({
        name: String(fields.get('name')),
        stage,
      });
      form.reset();
    } catch {
      // The mutation exposes the API error below the form.
    }
  }

  const title = {
    projects: 'Projects',
    environments: 'Environments',
    onboarding: 'Set up your workspace',
  }[mode];

  return (
    <>
      <div className="page-heading">
        <h1>{title}</h1>
        {scope.workspace && <p>{scope.workspace.name}</p>}
      </div>
      <div className="management-grid">
        {mode !== 'environments' && (
          <section
            className="panel field-stack"
            aria-label="Workspace projects"
          >
            <h2>Workspace projects</h2>
            <Failure error={scope.workspaces.error ?? scope.projects.error} />
            {scope.workspaceId && scope.projects.isPending && (
              <p role="status">Loading projects…</p>
            )}
            {scope.projects.data?.length === 0 && (
              <p>No projects are available in your workspace.</p>
            )}
            <ul className="management-list">
              {scope.projects.data?.map((project) => (
                <li key={project.id}>
                  <Button
                    variant="ghost"
                    aria-pressed={scope.projectId === project.id}
                    onClick={() => scope.selectProject(project.id)}
                  >
                    {project.name}
                    {project.archived && ' (archived)'}
                  </Button>
                </li>
              ))}
            </ul>
            {scope.admin && (
              <form
                className="field-stack"
                onSubmit={(event) => void submitProject(event)}
              >
                <label className="field">
                  Project name
                  <input name="name" required maxLength={100} />
                </label>
                <Failure error={createProject.error} />
                <Button type="submit" disabled={createProject.isPending}>
                  Create project
                </Button>
              </form>
            )}
          </section>
        )}
        <section
          className="panel field-stack"
          aria-label="Project environments"
        >
          <h2>Project environments</h2>
          {scope.project ? (
            <p>{scope.project.name}</p>
          ) : (
            <p>Select a project to view its environments.</p>
          )}
          <Failure error={scope.environments.error} />
          {scope.projectId && scope.environments.isPending && (
            <p role="status">Loading environments…</p>
          )}
          {scope.environments.data?.length === 0 && (
            <p>No environments are available in this project.</p>
          )}
          <ul className="management-list">
            {scope.environments.data?.map((environment) => (
              <li key={environment.id}>
                <Button
                  variant="ghost"
                  aria-pressed={scope.environment?.id === environment.id}
                  onClick={() => scope.selectEnvironment(environment.id)}
                >
                  {environment.name}{' '}
                  <span className="stage-label">{environment.stage}</span>
                </Button>
                {environment.stage === 'PRODUCTION' && (
                  <span className="stage-label">Read-only operations</span>
                )}
                {environment.archived && (
                  <span className="stage-label">Archived</span>
                )}
              </li>
            ))}
          </ul>
          {scope.admin && scope.project && !scope.project.archived && (
            <form
              className="field-stack"
              onSubmit={(event) => void submitEnvironment(event)}
            >
              <label className="field">
                Environment name
                <input name="name" required maxLength={100} />
              </label>
              <label className="field">
                Stage
                <select name="stage" defaultValue="SANDBOX">
                  {stages.map((stage) => (
                    <option key={stage}>{stage}</option>
                  ))}
                </select>
              </label>
              <Failure error={createEnvironment.error} />
              <Button type="submit" disabled={createEnvironment.isPending}>
                Create environment
              </Button>
            </form>
          )}
        </section>
      </div>
    </>
  );
}
