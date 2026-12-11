import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Overview } from './Overview';

function renderOverview() {
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <Overview />
    </QueryClientProvider>,
  );
}

function ready() {
  return Response.json({ status: 'OK' });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('System status', () => {
  it('checks liveness and readiness and can refresh', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => ready());
    vi.stubGlobal('fetch', fetchMock);
    renderOverview();

    expect(screen.getAllByText('Checking…')).toHaveLength(2);
    expect(await screen.findAllByText('Operational')).toHaveLength(2);
    expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([
      '/api/v1/health/live',
      '/api/v1/health/ready',
    ]);

    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it('shows partial availability when a dependency is down', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockImplementation(async (path: string) =>
          path.endsWith('/live')
            ? ready()
            : new Response(null, { status: 503 }),
        ),
    );
    renderOverview();

    expect(await screen.findByText('Operational')).toBeTruthy();
    expect(
      within(screen.getAllByRole('listitem')[1]!).getByText('Unavailable'),
    ).toBeTruthy();
  });

  it('reports unknown on network errors and invalid payloads', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockRejectedValueOnce(new TypeError('offline'))
        .mockResolvedValueOnce(Response.json({ status: 'healthy' })),
    );
    renderOverview();

    expect(await screen.findAllByText('Unknown')).toHaveLength(2);
  });
});
