import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faPlus } from '@fortawesome/free-solid-svg-icons';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useState } from 'react';
import {
  type Notification,
  type NotificationKind,
  request,
  useNotifications,
  useStatus,
} from '../api';
import { Alert, Label, Loading, Modal, PageContent } from '../Components/ui';

const KINDS: Record<NotificationKind, { label: string; placeholder: string; hint: string }> = {
  discord: {
    label: 'Discord',
    placeholder: 'https://discord.com/api/webhooks/…',
    hint: 'In the channel’s settings, under Integrations > Webhooks',
  },
  ntfy: {
    label: 'ntfy',
    placeholder: 'https://ntfy.sh/my-topic',
    hint: 'On ntfy.sh, anyone who knows the topic can read it, so choose one that can’t be guessed',
  },
  pushover: {
    label: 'Pushover',
    placeholder: '',
    hint: '',
  },
  webhook: {
    label: 'Webhook',
    placeholder: 'https://example.com/hook',
    hint: 'Receives a POST with event, title and message as JSON',
  },
};

const EVENTS = [
  {
    key: 'onMissing',
    label: 'Missing',
    hint: 'Movies and episodes still missing a day after their release, once each',
  },
  { key: 'onImport', label: 'Imported', hint: 'Videos from a stream that are now in your library' },
  {
    key: 'onProblem',
    label: 'Problems',
    hint: 'Failed downloads, videos that need your decision, and applications that can’t be read',
  },
] as const;

export function Notifications() {
  const { data, error } = useNotifications();
  const { data: status } = useStatus();
  const [editing, setEditing] = useState<Notification | 'new' | null>(null);
  const locked = status?.demo ?? true;
  return (
    <PageContent title="Notifications">
      <h2 className="section-title">Notifications</h2>
      <p className="muted">
        What Sonarr and Radarr can&apos;t tell you. For what they grab and import, use their own
        notifications. Messages contain titles from your library.
      </p>
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!data && !error && <Loading />}
      <div className="cards">
        {data?.map((item) => (
          <button
            key={item.id}
            type="button"
            className="card"
            disabled={locked}
            onClick={() => setEditing(item)}
          >
            <strong>{item.name}</strong>
            <span className="muted">{item.host}</span>
            <span>
              {EVENTS.filter(({ key }) => item[key]).map(({ key, label }) => (
                <Label key={key} tone="success">
                  {label}
                </Label>
              ))}
              {!item.enabled && <Label>Disabled</Label>}
              {item.lastError && <Label tone="danger">Last Message Lost</Label>}
            </span>
          </button>
        ))}
        {!locked && (
          <button
            type="button"
            className="card card-add"
            aria-label="Add notification"
            onClick={() => setEditing('new')}
          >
            <FontAwesomeIcon icon={faPlus} size="2x" />
          </button>
        )}
      </div>
      {editing && (
        <Editor saved={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />
      )}
    </PageContent>
  );
}

function Editor({ saved, onClose }: { saved: Notification | null; onClose: () => void }) {
  const client = useQueryClient();
  const [form, setForm] = useState({
    kind: saved?.kind ?? ('discord' as NotificationKind),
    name: saved?.name ?? 'Discord',
    enabled: saved?.enabled ?? true,
    onMissing: saved?.onMissing ?? true,
    onImport: saved?.onImport ?? true,
    onProblem: saved?.onProblem ?? true,
  });
  const [url, setUrl] = useState('');
  const [token, setToken] = useState('');
  const [userKey, setUserKey] = useState('');
  const [dropToken, setDropToken] = useState(false);
  const set = (changes: Partial<typeof form>) => setForm({ ...form, ...changes });
  const pushover = form.kind === 'pushover';
  // What is stored for Pushover is of no use to another type, and the other way around.
  const kept = saved && pushover === (saved.kind === 'pushover') ? saved : null;
  const optionalToken = form.kind === 'ntfy' || form.kind === 'webhook';
  const body = {
    ...form,
    url: pushover ? undefined : url || undefined,
    token: form.kind === 'discord' || (optionalToken && dropToken) ? '' : token || undefined,
    userKey: pushover ? userKey || undefined : undefined,
  };
  const done = async () => {
    await client.invalidateQueries({ queryKey: ['notifications'] });
    await client.invalidateQueries({ queryKey: ['health'] });
    onClose();
  };
  const test = useMutation({
    mutationFn: () => request('POST', 'notification/test', { ...body, id: saved?.id }),
  });
  const save = useMutation({
    mutationFn: () =>
      saved
        ? request('PUT', `notification/${saved.id}`, body)
        : request('POST', 'notification', body),
    onSuccess: done,
  });
  const remove = useMutation({
    mutationFn: () => request('DELETE', `notification/${saved!.id}`),
    onSuccess: done,
  });
  const problem = save.error ?? test.error ?? remove.error;
  const kind = KINDS[form.kind];
  return (
    <Modal
      title={saved ? `Edit ${saved.name}` : 'Add Notification'}
      onClose={onClose}
      footer={
        <>
          {saved && (
            <button
              type="button"
              className="button button-danger push-left"
              onClick={() => remove.mutate()}
              disabled={remove.isPending}
            >
              Delete
            </button>
          )}
          <button
            type="button"
            className="button"
            onClick={() => test.mutate()}
            disabled={test.isPending || !(kept || (pushover ? token && userKey : url))}
          >
            {test.isPending ? 'Sending…' : 'Send Test'}
          </button>
          <button type="button" className="button" onClick={onClose}>
            Cancel
          </button>
          <button
            type="submit"
            form="notification"
            className="button button-primary"
            disabled={save.isPending}
          >
            Save
          </button>
        </>
      }
    >
      <form
        id="notification"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <label className="field">
          <span>Type</span>
          <select
            value={form.kind}
            onChange={(event) => {
              const next = event.target.value as NotificationKind;
              // Follow along, unless the user chose a name.
              set({ kind: next, name: form.name === kind.label ? KINDS[next].label : form.name });
            }}
          >
            {Object.entries(KINDS).map(([value, { label }]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Name</span>
          <input
            required
            maxLength={100}
            value={form.name}
            onChange={(event) => set({ name: event.target.value })}
          />
        </label>
        {pushover ? (
          <>
            <label className="field">
              <span>User Key</span>
              <input
                type="password"
                autoComplete="off"
                required={!kept}
                placeholder={kept ? 'Unchanged' : ''}
                value={userKey}
                onChange={(event) => setUserKey(event.target.value.trim())}
              />
              <small>On your Pushover page after you log in. A group key works too</small>
            </label>
            <label className="field">
              <span>Application Token</span>
              <input
                type="password"
                autoComplete="off"
                required={!kept}
                placeholder={kept ? 'Unchanged' : ''}
                value={token}
                onChange={(event) => setToken(event.target.value.trim())}
              />
              <small>Create an application for Harvestarr on the same page to get one</small>
            </label>
          </>
        ) : (
          <label className="field">
            <span>URL</span>
            <input
              type="url"
              autoComplete="off"
              required={!kept}
              placeholder={kept ? `Unchanged (${kept.host})` : kind.placeholder}
              value={url}
              onChange={(event) => setUrl(event.target.value)}
            />
            <small>{kind.hint}</small>
          </label>
        )}
        {optionalToken && (
          <label className="field">
            <span>Token</span>
            <input
              type="password"
              autoComplete="off"
              disabled={dropToken}
              placeholder={kept?.hasToken ? 'Unchanged' : ''}
              value={token}
              onChange={(event) => setToken(event.target.value)}
            />
            <small>Only if the service asks for one</small>
          </label>
        )}
        {optionalToken && kept?.hasToken && (
          <label className="check">
            <input
              type="checkbox"
              checked={dropToken}
              onChange={(event) => setDropToken(event.target.checked)}
            />
            Remove the saved token
          </label>
        )}
        <h3>Send</h3>
        {EVENTS.map(({ key, label, hint }) => (
          <div key={key}>
            <label className="check">
              <input
                type="checkbox"
                checked={form[key]}
                onChange={(event) => set({ [key]: event.target.checked })}
              />
              {label}
            </label>
            <p className="muted">{hint}</p>
          </div>
        ))}
        <label className="check">
          <input
            type="checkbox"
            checked={form.enabled}
            onChange={(event) => set({ enabled: event.target.checked })}
          />
          Enabled
        </label>
      </form>
      {test.isSuccess && <Alert tone="success">Sent. Check that it arrived</Alert>}
      {problem && <Alert tone="danger">{problem.message}</Alert>}
    </Modal>
  );
}
