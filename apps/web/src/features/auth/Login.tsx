import { useMutation } from '@tanstack/react-query';
import type { FormEvent } from 'react';
import mark from '../../../../../assets/brand/favicon.svg';
import { Button } from '../../components/ui/Button';
import { Failure } from '../../components/ui/RequestFeedback';
import { api, unwrap } from '../../lib/identity-api';

export function Login() {
  const login = useMutation({
    mutationFn: async (body: { email: string; password: string }) => {
      unwrap(await api.POST('/auth/login', { body }));
    },
    onSuccess: () => {
      window.location.replace(
        window.location.pathname === '/login'
          ? '/overview'
          : window.location.pathname,
      );
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    login.mutate({
      email: String(form.get('email')),
      password: String(form.get('password')),
    });
  }

  return (
    <main className="login-screen">
      <section className="panel login-panel" aria-labelledby="login-title">
        <div className="login-wordmark">
          <img src={mark} width="36" height="36" alt="" />
          OpsPilot AI
        </div>
        <h1 id="login-title">Sign in</h1>
        <p>Use the account created by your workspace administrator.</p>
        <form className="field-stack" onSubmit={submit}>
          <label className="field">
            Email
            <input name="email" type="email" autoComplete="username" required />
          </label>
          <label className="field">
            Password
            <input
              name="password"
              type="password"
              autoComplete="current-password"
              maxLength={256}
              required
            />
          </label>
          <Failure error={login.error} />
          <Button type="submit" disabled={login.isPending}>
            {login.isPending ? 'Signing in…' : 'Sign in'}
          </Button>
        </form>
      </section>
    </main>
  );
}
