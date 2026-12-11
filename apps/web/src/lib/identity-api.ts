import createClient from 'openapi-fetch';
import type { components, paths } from './identity.generated';

export type Session = components['schemas']['Session'];
export type User = components['schemas']['User'];
export type Environment = components['schemas']['Environment'];
export type Role = components['schemas']['UserCreate']['role'];
export type Stage = Environment['stage'];
export const roles: Role[] = ['VIEWER', 'OPERATOR', 'APPROVER', 'ADMIN'];
export const stages: Stage[] = ['DEV', 'STAGING', 'SANDBOX', 'PRODUCTION'];

export const api = createClient<paths>({
  baseUrl: '/api/v1',
  credentials: 'same-origin',
});

export class RequestError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly requestId: string | null,
  ) {
    super(message);
  }
}

type Result<T> = {
  data?: T;
  error?: components['schemas']['Error'];
  response: Response;
};

export function unwrap<T>({ data, error, response }: Result<T>): T {
  if (!response.ok) {
    throw new RequestError(
      response.status,
      error?.error?.message ?? 'The request could not be completed.',
      error?.error?.request_id ?? response.headers.get('X-Request-ID'),
    );
  }
  return data as T;
}

export async function listAll<T>(
  read: (page: number) => Promise<Result<{ items: T[]; total: number }>>,
) {
  const items: T[] = [];
  for (let page = 1; ; page += 1) {
    const batch = unwrap(await read(page));
    items.push(...batch.items);
    if (batch.items.length === 0 || items.length >= batch.total) return items;
  }
}

export const csrf = (session: Session) => ({
  'X-CSRF-Token': session.csrf_token,
});

export function membership(user: User, workspaceId: string) {
  return user.memberships.find((item) => item.workspace_id === workspaceId);
}
