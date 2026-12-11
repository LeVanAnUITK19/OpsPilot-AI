import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { AppShell } from './app/AppShell';
import { Overview } from './features/overview/Overview';
import './styles/app.css';

const root = document.getElementById('root');
if (!root) throw new Error('The application root is missing.');

const queryClient = new QueryClient();

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <AppShell>
        <Overview />
      </AppShell>
    </QueryClientProvider>
  </StrictMode>,
);
