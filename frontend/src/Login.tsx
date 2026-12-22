import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faWheatAwn } from '@fortawesome/free-solid-svg-icons';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useState } from 'react';
import { request } from './api';
import { Alert } from './Components/ui';

export function Login({ setup }: { setup: boolean }) {
  const client = useQueryClient();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const submit = useMutation({
    mutationFn: () => request('POST', setup ? 'auth/setup' : 'auth/login', { username, password }),
    onSuccess: () => client.invalidateQueries(),
  });
  return (
    <main className="login">
      <form
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          submit.mutate();
        }}
      >
        <h1>
          <FontAwesomeIcon icon={faWheatAwn} /> Harvestarr
        </h1>
        {setup && <p>Create the login for this Harvestarr.</p>}
        <label className="field">
          <span>Username</span>
          <input
            required
            autoFocus
            autoComplete="username"
            value={username}
            onChange={(event) => setUsername(event.target.value)}
          />
        </label>
        <label className="field">
          <span>Password</span>
          <input
            required
            type="password"
            minLength={setup ? 8 : undefined}
            autoComplete={setup ? 'new-password' : 'current-password'}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          {setup && <small>At least 8 characters</small>}
        </label>
        {submit.error && <Alert tone="danger">{submit.error.message}</Alert>}
        <button type="submit" className="button button-primary" disabled={submit.isPending}>
          {setup ? 'Create Login' : 'Log In'}
        </button>
      </form>
    </main>
  );
}
