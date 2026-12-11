import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api, listAll, membership, type Session } from '../lib/identity-api';

type Selection = { workspace: string; project: string; environment: string };

export function useScope(session: Session) {
  const key = `opspilot-scope-${session.user.id}`;
  const [selection, setSelection] = useState<Selection>(() => {
    const saved = localStorage.getItem(key);
    const [workspace = '', project = '', environment = ''] =
      saved?.split('/') ?? [];
    return { workspace, project, environment };
  });

  const workspaces = useQuery({
    queryKey: ['workspaces', session.user.id],
    retry: false,
    queryFn: () =>
      listAll((page) =>
        api.GET('/workspaces', { params: { query: { page, size: 100 } } }),
      ),
  });
  const workspaceOptions = workspaces.isError ? undefined : workspaces.data;
  const workspace =
    workspaceOptions?.find((item) => item.id === selection.workspace) ??
    workspaceOptions?.[0];
  const workspaceId = workspace?.id ?? '';
  const projects = useQuery({
    queryKey: ['projects', session.user.id, workspaceId],
    enabled: Boolean(workspaceId),
    retry: false,
    queryFn: () =>
      listAll((page) =>
        api.GET('/projects', {
          params: { query: { workspace_id: workspaceId, page, size: 100 } },
        }),
      ),
  });
  const projectOptions = projects.isError ? undefined : projects.data;
  const project =
    projectOptions?.find((item) => item.id === selection.project) ??
    projectOptions?.[0];
  const projectId = project?.id ?? '';
  const environments = useQuery({
    queryKey: ['environments', session.user.id, projectId],
    enabled: Boolean(projectId),
    retry: false,
    queryFn: () =>
      listAll((page) =>
        api.GET('/environments', {
          params: { query: { project_id: projectId, page, size: 100 } },
        }),
      ),
  });
  const environmentOptions = environments.isError
    ? undefined
    : environments.data;
  const environment =
    environmentOptions?.find((item) => item.id === selection.environment) ??
    environmentOptions?.[0];

  const save = (next: Selection) => {
    setSelection(next);
    localStorage.setItem(
      key,
      [next.workspace, next.project, next.environment].join('/'),
    );
  };

  return {
    workspace,
    project,
    environment,
    workspaceId,
    projectId,
    workspaces: { ...workspaces, data: workspaceOptions },
    projects: { ...projects, data: projectOptions },
    environments: { ...environments, data: environmentOptions },
    admin: membership(session.user, workspaceId)?.role === 'ADMIN',
    selectWorkspace: (id: string) =>
      save({ workspace: id, project: '', environment: '' }),
    selectProject: (id: string) =>
      save({ workspace: workspaceId, project: id, environment: '' }),
    selectEnvironment: (id: string) =>
      save({ workspace: workspaceId, project: projectId, environment: id }),
  };
}

export type Scope = ReturnType<typeof useScope>;
